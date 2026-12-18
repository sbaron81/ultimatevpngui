#!/usr/bin/python3
"""Helper root do UltimateVPNGUI para túneis IPsec/IKEv2 via strongSwan (VICI).

Instalado em /usr/local/libexec/ultimatevpngui/ (root:root, 0755) por
install/install-helpers.sh e liberado no sudoers com NOPASSWD. Por
rodar como root, ele:

  * é autocontido (não importa nada do diretório do usuário);
  * só opera conexões e segredos com o prefixo "uvpn-<uid>-", onde <uid> é
    o usuário que chamou o sudo (um usuário não mexe nas VPNs de outro);
  * recusa algoritmos fracos e redes amplas demais (menos que /8), que
    permitiriam desviar todo o tráfego para outro gateway;
  * valida estritamente todo o pedido recebido;
  * recebe segredos (PSK, token SAML) apenas por stdin, nunca por argv.

Uso:
  ipsec-vici-helper.py up               (pedido JSON em stdin)
  ipsec-vici-helper.py down   <conexão>
  ipsec-vici-helper.py status <conexão>  (imprime JSON)

Baseado no controlador do pacote vpn-noc-linux.
"""
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
WHEEL = BASE / "vici.whl"
WHEEL_SHA256 = "734f52b57e329fbd58f3bffd1305d6546be174aeb35bc4a2ef45c257e95ad924"
SOCKETS = (Path("/run/charon.vici"), Path("/var/run/charon.vici"))
SERVICES = ("strongswan-starter.service", "strongswan.service")
LOCK_DIR = Path("/run")

NAME_RE = re.compile(r"uvpn-(\d{1,10})-[a-z0-9-]{1,40}")
MIN_PREFIX = 8
RESERVED = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/3")]
HOST_RE = re.compile(r"[A-Za-z0-9.-]{1,253}")
ID_RE = re.compile(r"[\w.@:-]{1,64}")
# Sem 3DES, MD5 e DH 1/2 (modp768/modp1024), considerados quebrados.
ALGOS = {
    "aes128", "aes192", "aes256", "aes128gcm16", "aes256gcm16",
    "sha1", "sha256", "sha384", "sha512",
    "prfsha1", "prfsha256", "prfsha384", "prfsha512",
    "modp1536", "modp2048", "modp3072", "modp4096",
    "modp6144", "modp8192", "ecp256", "ecp384", "ecp521",
}


class Invalid(ValueError):
    pass


def load_vici():
    try:
        import vici  # pacote do sistema (python3-vici), se existir
        return vici
    except ImportError:
        pass
    if not WHEEL.exists():
        raise RuntimeError("Biblioteca VICI ausente: rode install/install-ipsec-helper.sh")
    if hashlib.sha256(WHEEL.read_bytes()).hexdigest() != WHEEL_SHA256:
        raise RuntimeError("Biblioteca VICI não corresponde ao pacote verificado")
    sys.path.insert(0, str(WHEEL))
    import vici
    return vici


def socket_path(start: bool) -> Path:
    for p in SOCKETS:
        if p.is_socket():
            return p
    if start:
        for svc in SERVICES:
            if subprocess.run(["systemctl", "start", svc], capture_output=True).returncode == 0:
                break
        for _ in range(40):
            for p in SOCKETS:
                if p.is_socket():
                    return p
            time.sleep(0.25)
    raise RuntimeError("Socket VICI do strongSwan indisponível")


def open_session(vici, start: bool):
    sock = socket.socket(socket.AF_UNIX)
    sock.connect(str(socket_path(start)))
    return vici.Session(sock)


def check_name(name: str) -> str:
    m = NAME_RE.fullmatch(name) if isinstance(name, str) else None
    if not m:
        raise Invalid("Nome de conexão inválido")
    caller = os.environ.get("SUDO_UID")
    if caller is not None and m.group(1) != caller:
        raise Invalid("A conexão pertence a outro usuário")
    return name


def _int(req, key, lo, hi):
    v = req.get(key)
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise Invalid(f"Campo inválido: {key}")
    return v


def _proposals(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 8:
        raise Invalid("Propostas inválidas")
    for p in values:
        if not isinstance(p, str) or not p or any(t not in ALGOS for t in p.split("-")):
            raise Invalid("Algoritmo não permitido em proposta")
    return values


def validate(req) -> dict:
    if not isinstance(req, dict):
        raise Invalid("Pedido inválido")
    name = check_name(req.get("name"))
    gateways = req.get("gateways")
    if not isinstance(gateways, list) or not 1 <= len(gateways) <= 4 or not all(
        isinstance(g, str) and HOST_RE.fullmatch(g) for g in gateways
    ):
        raise Invalid("Gateway inválido")
    nets = req.get("remote_ts")
    if not isinstance(nets, list) or not 1 <= len(nets) <= 64:
        raise Invalid("Redes remotas inválidas")
    remote_ts = []
    for n in nets:
        net = ipaddress.ip_network(n, strict=False)
        if net.version != 4 or net.prefixlen < MIN_PREFIX:
            raise Invalid(f"Redes remotas devem ser IPv4 com prefixo /{MIN_PREFIX} ou maior")
        if any(net.overlaps(r) for r in RESERVED):
            raise Invalid("Rede remota sobrepõe loopback, link-local ou multicast")
        remote_ts.append(str(net))
    local_ip = req.get("local_ip") or ""
    if local_ip:
        local_ip = str(ipaddress.IPv4Address(local_ip))
    for key in ("local_id", "eap_id"):
        if not isinstance(req.get(key), str) or not ID_RE.fullmatch(req[key]):
            raise Invalid(f"Campo inválido: {key}")
    for key in ("psk", "eap_secret"):
        v = req.get(key)
        if not isinstance(v, str) or not 1 <= len(v) <= 512 or "\x00" in v:
            raise Invalid(f"Segredo inválido: {key}")
    if req.get("version") != "2":
        raise Invalid("Somente IKEv2 é suportado")
    for key in ("dpd", "force_encap", "replay"):
        if not isinstance(req.get(key), bool):
            raise Invalid(f"Campo inválido: {key}")
    return {
        "name": name,
        "gateways": gateways,
        "ike_port": _int(req, "ike_port", 1, 65535),
        "proposals": _proposals(req.get("proposals")),
        "esp_proposals": _proposals(req.get("esp_proposals")),
        "rekey_time": _int(req, "rekey_time", 120, 604800),
        "child_rekey_time": _int(req, "child_rekey_time", 0, 604800),
        "child_rekey_kbytes": _int(req, "child_rekey_kbytes", 0, 2**40),
        "dpd": req["dpd"],
        "force_encap": req["force_encap"],
        "replay": req["replay"],
        "remote_ts": remote_ts,
        "local_ip": local_ip,
        "local_id": req["local_id"],
        "eap_id": req["eap_id"],
        "psk": req["psk"],
        "eap_secret": req["eap_secret"],
    }


def connection_config(r):
    child = {
        "local_ts": [f"{r['local_ip']}/32"] if r["local_ip"] else ["dynamic"],
        "remote_ts": r["remote_ts"],
        "esp_proposals": r["esp_proposals"],
        "rekey_time": f"{r['child_rekey_time']}s",
        "dpd_action": "clear",
        "start_action": "none",
    }
    if r["child_rekey_kbytes"]:
        child["rekey_bytes"] = str(r["child_rekey_kbytes"] * 1024)
    if not r["replay"]:
        child["replay_window"] = "0"
    conn = {
        "version": "2",
        "remote_addrs": r["gateways"],
        "remote_port": str(r["ike_port"]),
        "proposals": r["proposals"],
        "mobike": "no",
        "fragmentation": "yes",
        "encap": "yes" if r["force_encap"] else "no",
        "rekey_time": f"{r['rekey_time']}s",
        "dpd_delay": "30s" if r["dpd"] else "0s",
        "local": {"auth": "eap", "id": r["local_id"], "eap_id": r["eap_id"]},
        "remote": {"auth": "psk"},
        "children": {r["name"]: child},
    }
    if not r["local_ip"]:
        conn["vips"] = ["0.0.0.0"]
    return {r["name"]: conn}


def _text(v):
    return v.decode("ascii", "replace") if isinstance(v, bytes) else str(v)


def sa_info(session, name):
    """Estado da IKE_SA/CHILD_SA desta conexão."""
    info = {"state": "down", "vips": [], "remote_ts": [], "gateway": ""}
    for event in session.list_sas({"ike": name}):
        ike = event.get(name)
        if not ike:
            continue
        info["gateway"] = _text(ike.get("remote-host", b""))
        info["vips"] = [_text(v) for v in ike.get("local-vips", [])]
        established = _text(ike.get("state", b"")) == "ESTABLISHED"
        for child in ike.get("child-sas", {}).values():
            if _text(child.get("state", b"")) == "INSTALLED":
                info["remote_ts"] += [_text(v) for v in child.get("remote-ts", [])]
                if established:
                    info["state"] = "up"
        if info["state"] != "up":
            info["state"] = "connecting"
    return info


def missing_selectors(info, requested):
    negotiated = []
    for text in info["remote_ts"]:
        try:
            negotiated.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            pass
    return [n for n in requested if not any(n.subnet_of(x) for x in negotiated if x.version == 4)]


def missing_routes(info, requested):
    vips = set()
    for text in info["vips"]:
        try:
            vips.add(str(ipaddress.ip_interface(text).ip))
        except ValueError:
            pass
    if not vips:
        return []  # endereço manual: sem VIP para conferir
    missing = []
    for network in requested:
        for addr in {network.network_address, network.broadcast_address}:
            try:
                out = subprocess.run(["ip", "-j", "-4", "route", "get", str(addr)],
                                     check=True, capture_output=True, text=True).stdout
                entry = json.loads(out)[0]
                if entry.get("prefsrc", entry.get("src")) not in vips:
                    missing.append(network)
                    break
            except (OSError, ValueError, IndexError, subprocess.CalledProcessError):
                missing.append(network)
                break
    return missing


def cleanup(session, name):
    errors = []
    try:
        names = {n for event in session.list_conns() for n in event}
        if name in names:
            session.unload_conn({"name": name})
    except Exception as exc:
        errors.append(type(exc).__name__)
    try:
        keys = {_text(k) for k in session.get_shared().get("keys", [])}
        for key in (f"{name}-eap", f"{name}-ike"):
            if key in keys:
                session.unload_shared({"id": key})
    except Exception as exc:
        errors.append(type(exc).__name__)
    return errors


def terminate(session, name):
    try:
        for _ in session.terminate({"ike": name, "timeout": "5000"}):
            pass
    except Exception:
        pass


def lock(name, blocking):
    f = open(LOCK_DIR / f"ultimatevpngui-{name}.lock", "w")
    if blocking:
        for _ in range(80):  # até 40s (o initiate tem timeout de 30s)
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except BlockingIOError:
                time.sleep(0.5)
        raise RuntimeError("Outra operação nesta conexão ainda está em andamento")
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def do_up(vici):
    r = validate(json.loads(sys.stdin.read(65536)))
    name = r["name"]
    session = open_session(vici, start=True)
    with lock(name, blocking=False):
        if sa_info(session, name)["state"] == "up":
            print("Já conectada.")
            return
        terminate(session, name)
        cleanup(session, name)
        connected = False
        try:
            session.load_shared({"id": f"{name}-ike", "type": "IKE", "data": r["psk"], "owners": [r["local_id"]]})
            session.load_shared({"id": f"{name}-eap", "type": "EAP", "data": r["eap_secret"], "owners": [r["eap_id"]]})
            session.load_conn(connection_config(r))
            for _ in session.initiate({"child": name, "ike": name, "timeout": "30000"}):
                pass
            info = sa_info(session, name)
            if info["state"] != "up":
                raise RuntimeError("IKE ou CHILD_SA não confirmada")
            requested = [ipaddress.ip_network(n) for n in r["remote_ts"]]
            missing = missing_selectors(info, requested)
            if missing:
                print(f"Seletores incompletos: {len(missing)} de {len(requested)} redes não foram "
                      "aceitas pelo gateway; conexão encerrada.", file=sys.stderr)
                raise RuntimeError("Seletores incompletos")
            missing = missing_routes(info, requested)
            if missing:
                print(f"Rotas incompletas: {len(missing)} de {len(requested)} redes não usam o IP "
                      "virtual da VPN; conexão encerrada.", file=sys.stderr)
                raise RuntimeError("Rotas incompletas")
            session.unload_shared({"id": f"{name}-eap"})  # token SAML é de uso único
            connected = True
            vip = ", ".join(info["vips"]) or r["local_ip"]
            print(f"IKE e CHILD_SA instaladas (IP virtual {vip}); {len(requested)} redes cobertas.")
        finally:
            if not connected:
                terminate(session, name)
                if cleanup(session, name):
                    print("Limpeza VICI incompleta; requer inspeção.", file=sys.stderr)


def do_down(vici, name):
    name = check_name(name)
    try:
        session = open_session(vici, start=False)
    except RuntimeError:
        print("Desconectada (strongSwan parado).")
        return
    with lock(name, blocking=True):
        terminate(session, name)
        if cleanup(session, name):
            raise RuntimeError("Limpeza VICI incompleta")
    print("Desconectada.")


def do_status(vici, name):
    name = check_name(name)
    try:
        session = open_session(vici, start=False)
    except RuntimeError:
        print(json.dumps({"state": "down", "vips": [], "remote_ts": [], "gateway": ""}))
        return
    print(json.dumps(sa_info(session, name)))


def main():
    args = sys.argv[1:]
    if not args or args[0] not in ("up", "down", "status"):
        raise Invalid("Uso: ipsec-vici-helper.py {up|down <conexão>|status <conexão>}")
    vici = load_vici()
    if args[0] == "up" and len(args) == 1:
        do_up(vici)
    elif args[0] in ("down", "status") and len(args) == 2:
        (do_down if args[0] == "down" else do_status)(vici, args[1])
    else:
        raise Invalid("Argumentos inválidos")


if __name__ == "__main__":
    try:
        main()
    except (Invalid, ValueError) as exc:
        print(f"Pedido inválido: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        # Não imprime detalhes que possam conter segredos.
        print(f"Falha IPsec: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        sys.exit(1)
