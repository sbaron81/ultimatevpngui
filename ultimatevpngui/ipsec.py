"""FortiClient IPsec (IKEv2) + SAML: modelo do perfil e autenticação SAML.

Usado pela GUI (formulário) e pelo plugin scripts/forti-ipsec.py. Não
depende de GTK nem de privilégios: a parte que exige root (carregar o túnel
no strongSwan via VICI) fica em libexec/ipsec-vici-helper.py, que recebe um
pedido JSON já montado por build_request() e o valida de novo.

O protocolo SAML do FortiGate é baseado em fortigate-saml-vpn, de Frédéric
Martin (licença MIT): https://github.com/quincampoix/fortigate-saml-vpn
"""
from __future__ import annotations

import http.server
import ipaddress
import json
import os
import re
import secrets
import ssl
import threading
import urllib.parse
import urllib.request
from typing import Callable, Optional

PLUGIN = "forti-ipsec"
DEFAULT_HELPER = "/usr/local/libexec/ultimatevpngui/ipsec-vici-helper.py"
DEFAULT_CA_FILE = "/etc/ssl/certs/ca-certificates.crt"
DEFAULT_LOCAL_ID = "ultimatevpngui"

# Rótulo do FortiClient -> nome no strongSwan
ENCRYPTIONS = {
    "AES128": "aes128",
    "AES192": "aes192",
    "AES256": "aes256",
    "AES128GCM": "aes128gcm16",
    "AES256GCM": "aes256gcm16",
}
AUTHS = {
    "SHA1": "sha1",
    "SHA256": "sha256",
    "SHA384": "sha384",
    "SHA512": "sha512",
}
# Sem 3DES, MD5 e DH 1/2: o helper root também os recusa.
DH_GROUPS = {
    "5": "modp1536", "14": "modp2048",
    "15": "modp3072", "16": "modp4096", "17": "modp6144", "18": "modp8192",
    "19": "ecp256", "20": "ecp384", "21": "ecp521",
}

# Chaves do perfil (formato chave = valor) e valores padrão. Os padrões são
# os parâmetros do manual da VPN do NOC (IKEv2, DH 21, AES/SHA256, SAML 9443).
DEFAULTS: dict[str, str] = {
    "description": "",
    "gateway": "",
    "auth_method": "psk",
    "psk": "",
    "sso": "1",
    "saml_port": "9443",
    "callback_port": "8020",
    "browser": "xdg-open",
    "username": "",
    "password": "",
    "remote_networks": "",
    "ike_version": "2",
    "address_assignment": "modecfg",
    "local_ip": "",
    "ike_port": "500",
    "p1_proposals": "AES128-SHA256, AES256-SHA256",
    "p1_dh": "21",
    "p1_lifetime": "86400",
    "local_id": "",
    "dpd": "1",
    "nat_traversal": "0",
    "p2_proposals": "AES128-SHA256, AES256-SHA256",
    "p2_lifetime": "43200",
    "p2_lifetime_enabled": "1",
    "p2_lifebytes": "5120",
    "p2_lifebytes_enabled": "0",
    "replay": "1",
    "pfs": "1",
    "p2_dh": "21",
    "ca_file": "",
    "test_ip": "",
}
KEYS = tuple(DEFAULTS)

FALSE_WORDS = {"0", "no", "false", "off", "nao", "não", ""}


def is_true(value: str) -> bool:
    return value.strip().lower() not in FALSE_WORDS


def split_list(value: str) -> list[str]:
    out: list[str] = []
    for token in value.replace(",", " ").split():
        if token not in out:
            out.append(token)
    return out


def parse_proposals(value: str) -> list[tuple[str, str]]:
    """'AES128-SHA256, AES256GCM' -> [('AES128','SHA256'), ('AES256GCM','')]"""
    out = []
    for token in split_list(value):
        enc, _, auth = token.upper().partition("-")
        out.append((enc, auth))
    return out


def format_proposals(pairs: list[tuple[str, str]]) -> str:
    return ", ".join(f"{e}-{a}" if a else e for e, a in pairs if e)


# -- perfil ------------------------------------------------------------------
def parse_profile(text: str) -> dict[str, str]:
    """Lê um perfil forti-ipsec; chaves ausentes recebem o padrão."""
    values = dict(DEFAULTS)
    ips: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        key, _, value = s.partition("=")
        key, value = key.strip(), value.strip()
        if key in ("test_ip", "test_ips"):
            ips.extend(ip for ip in split_list(value) if ip not in ips)
        elif key in values:
            values[key] = value
    values["test_ip"] = ", ".join(ips)
    return values


MIN_PREFIX = 8
RESERVED_NETS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/3")]


def connection_name(profile_name: str) -> str:
    """Nome da conexão no strongSwan: o helper só aceita 'uvpn-<uid>-...',
    com o uid de quem chamou o sudo."""
    slug = re.sub(r"[^a-z0-9]+", "-", profile_name.lower()).strip("-")[:32] or "perfil"
    return f"uvpn-{os.getuid()}-{slug}"


def _ike_proposal(enc: str, auth: str, dhs: list[str]) -> str:
    e = ENCRYPTIONS[enc]
    parts = [e]
    if "gcm" in e:
        parts.append(f"prf{AUTHS.get(auth, 'sha256')}")  # AEAD: integridade = PRF
    else:
        parts.append(AUTHS[auth])
    parts += [DH_GROUPS[g] for g in dhs]
    return "-".join(parts)


def _esp_proposal(enc: str, auth: str, pfs_dh: Optional[str]) -> str:
    e = ENCRYPTIONS[enc]
    parts = [e] if "gcm" in e else [e, AUTHS[auth]]
    if pfs_dh:
        parts.append(DH_GROUPS[pfs_dh])
    return "-".join(parts)


def validate(values: dict[str, str]) -> list[str]:
    """Erros de configuração legíveis (vazio = ok)."""
    errors: list[str] = []
    gateways = split_list(values.get("gateway", ""))
    if not gateways:
        errors.append("Informe o gateway remoto.")
    for gw in gateways:
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", gw):
            errors.append(f"Gateway inválido: {gw}")
    if not values.get("psk"):
        errors.append("Informe a chave pré-compartilhada (PSK).")
    sso = is_true(values.get("sso", "1"))
    if not sso and not values.get("username"):
        errors.append("Sem SSO, informe usuário e senha.")
    nets = split_list(values.get("remote_networks", ""))
    if not nets:
        errors.append("Informe ao menos uma rede remota (ex.: 10.0.0.0/16).")
    for n in nets:
        try:
            net = ipaddress.ip_network(n, strict=False)
            if net.version != 4 or net.prefixlen < MIN_PREFIX:
                errors.append(f"Rede remota deve ser IPv4 com prefixo /{MIN_PREFIX} ou maior: {n}")
            elif any(net.overlaps(r) for r in RESERVED_NETS):
                errors.append(f"Rede remota sobrepõe loopback, link-local ou multicast: {n}")
        except ValueError:
            errors.append(f"Rede remota inválida: {n}")
    for key, label, lo, hi in (
        ("ike_port", "Porta IKE", 1, 65535),
        ("saml_port", "Porta SAML", 1, 65535),
        ("callback_port", "Porta de callback", 1024, 65535),
        ("p1_lifetime", "Tempo da chave (fase 1)", 120, 604800),
    ):
        v = values.get(key, "")
        if not v.isdigit() or not lo <= int(v) <= hi:
            errors.append(f"{label} deve estar entre {lo} e {hi}.")
    if is_true(values.get("p2_lifetime_enabled", "1")):
        v = values.get("p2_lifetime", "")
        if not v.isdigit() or not 120 <= int(v) <= 604800:
            errors.append("Tempo da chave (fase 2) deve estar entre 120 e 604800 s.")
    if is_true(values.get("p2_lifebytes_enabled", "0")):
        v = values.get("p2_lifebytes", "")
        if not v.isdigit() or int(v) < 1:
            errors.append("Limite em KBytes (fase 2) inválido.")
    for phase in ("p1", "p2"):
        pairs = parse_proposals(values.get(f"{phase}_proposals", ""))
        if not pairs:
            errors.append(f"Fase {phase[1]}: informe ao menos uma proposta.")
        for enc, auth in pairs:
            if enc not in ENCRYPTIONS or (auth and auth not in AUTHS) or (not auth and "GCM" not in enc):
                errors.append(f"Fase {phase[1]}: proposta inválida {enc}-{auth}.")
    dhs = split_list(values.get("p1_dh", ""))
    if not dhs or any(g not in DH_GROUPS for g in dhs):
        errors.append("Fase 1: selecione ao menos um grupo DH.")
    if is_true(values.get("pfs", "1")) and values.get("p2_dh") not in DH_GROUPS:
        errors.append("Fase 2: grupo DH do PFS inválido.")
    if values.get("address_assignment") == "manual":
        try:
            ipaddress.IPv4Address(values.get("local_ip", ""))
        except ValueError:
            errors.append("Configuração manual: informe o IP local (IPv4).")
    if values.get("local_id") and not re.fullmatch(r"[\w.@:-]{1,64}", values["local_id"]):
        errors.append("ID local inválido (use letras, números, . @ : - _).")
    return errors


def build_request(values: dict[str, str], profile_name: str,
                  eap_id: str, eap_secret: str) -> dict:
    """Pedido JSON para o helper root (vai por stdin, nunca por argv)."""
    dhs = split_list(values["p1_dh"])
    pfs = values["p2_dh"] if is_true(values.get("pfs", "1")) else None
    req = {
        "name": connection_name(profile_name),
        "gateways": split_list(values["gateway"]),
        "ike_port": int(values["ike_port"]),
        "version": "2",
        "proposals": [_ike_proposal(e, a, dhs) for e, a in parse_proposals(values["p1_proposals"])],
        "esp_proposals": [_esp_proposal(e, a, pfs) for e, a in parse_proposals(values["p2_proposals"])],
        "rekey_time": int(values["p1_lifetime"]),
        "child_rekey_time": int(values["p2_lifetime"]) if is_true(values.get("p2_lifetime_enabled", "1")) else 0,
        "child_rekey_kbytes": int(values["p2_lifebytes"]) if is_true(values.get("p2_lifebytes_enabled", "0")) else 0,
        "dpd": is_true(values.get("dpd", "1")),
        "force_encap": is_true(values.get("nat_traversal", "0")),
        "replay": is_true(values.get("replay", "1")),
        "remote_ts": [str(ipaddress.ip_network(n, strict=False)) for n in split_list(values["remote_networks"])],
        "local_ip": values.get("local_ip", "") if values.get("address_assignment") == "manual" else "",
        "local_id": values.get("local_id") or DEFAULT_LOCAL_ID,
        "psk": values["psk"],
        "eap_id": eap_id,
        "eap_secret": eap_secret,
    }
    return req


# -- SAML (sem privilégios) ----------------------------------------------------
class _Callback(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        values = query.get("tokenid", [])
        if len(values) != 1 or not re.fullmatch(r"[0-9a-fA-F]{32}", values[0]):
            self.send_response(400)
            self.end_headers()
            return
        self.server.token = values[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(
            '<html><script>history.replaceState(null,"","/")</script>'
            "<body style='font-family:sans-serif;padding:2em'>"
            "<h2>UltimateVPNGUI</h2>Autenticação recebida. Pode fechar esta aba.</body></html>".encode()
        )
        self.server.done.set()

    def log_message(self, format, *args):  # noqa: A002
        pass


def saml_authenticate(
    gateway: str,
    saml_port: int,
    callback_port: int,
    open_url: Callable[[str], None],
    ca_file: str = DEFAULT_CA_FILE,
    timeout: int = 180,
) -> tuple[str, str]:
    """Pré-autenticação SAML do FortiGate. Devolve (uid, token) para o EAP.

    A URL de login contém material temporário de autenticação: é entregue
    só a open_url() e nunca deve ser registrada em log.
    """
    # A porta é ocupada ANTES de abrir o navegador: se outro processo já a
    # estiver usando, a conexão falha aqui e o token nunca é enviado a ele.
    try:
        server = http.server.HTTPServer(("127.0.0.1", callback_port), _Callback)
    except OSError as exc:
        raise RuntimeError(
            f"Porta de callback {callback_port} indisponível ({exc.strerror}): outro "
            "programa está usando essa porta. Feche-o ou troque a porta em "
            "Configurações avançadas.") from None
    server.done = threading.Event()
    server.token = None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        uid = secrets.token_hex(16).upper()
        body = json.dumps({"type": "rawData", "bytes": f"UID={uid}&REDIRECT_PORT={callback_port}"}).encode()
        request = urllib.request.Request(
            f"https://{gateway}:{saml_port}/saml_login?", data=body, method="POST",
            headers={
                "Content-Type": "application/json",
                "User-Agent": "FortiSSLVPN (Linux; SV1 [SV{v=02.01; f=05;}])",
            },
        )
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=ca_file or DEFAULT_CA_FILE)
        with urllib.request.urlopen(request, context=context, timeout=15) as response:
            html = response.read(1048577)
        if len(html) > 1048576:
            raise ValueError("Resposta SAML excede o limite")
        match = re.search(
            r"""(?:window\.)?location(?:\.href)?\s*=\s*["']([^"']+)["']""",
            html.decode("utf-8", "replace"), re.I,
        )
        if not match:
            raise ValueError("Resposta SAML sem redirecionamento reconhecido")
        url = urllib.parse.urljoin(f"https://{gateway}:{saml_port}/", match.group(1))
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname != gateway or parsed.username or parsed.password:
            raise ValueError("Redirecionamento SAML fora do gateway configurado")
        open_url(url)
        if not server.done.wait(timeout):
            raise TimeoutError("Tempo esgotado aguardando o login SAML")
        return uid, server.token
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
