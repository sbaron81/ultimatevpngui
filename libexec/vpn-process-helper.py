#!/usr/bin/python3
"""Helper root do UltimateVPNGUI para os clientes openvpn e openfortivpn.

Instalado em /usr/local/libexec/ultimatevpngui/ (root:root, 0755) por
install/install-helpers.sh e liberado no sudoers com NOPASSWD. Substitui a
antiga regra que liberava openvpn/openfortivpn/kill/pkill com quaisquer
argumentos (o que equivalia a dar root a qualquer processo do usuário).

Por rodar como root, ele:

  * é autocontido (não importa nada do diretório do usuário);
  * aceita só os clientes conhecidos, em caminhos fixos do sistema;
  * filtra a configuração por lista de permissões: diretivas que executam
    programas, carregam bibliotecas ou gravam arquivos (up, plugin,
    script-security, pppd-plugin, log, ...) são recusadas;
  * lê os arquivos citados na configuração (ca, cert, key, auth-user-pass,
    ...) com as permissões do usuário e entrega ao cliente uma cópia em
    /run/ultimatevpngui/<uid>/, que só o root acessa;
  * abre o log também com as permissões do usuário (nunca segue um link
    simbólico como root);
  * só encerra o processo que ele mesmo iniciou: confere o executável e a
    linha de comando antes do kill.

Uso (o usuário vem de SUDO_UID):
  vpn-process-helper.py up   <openvpn|openfortivpn> <id> [--saml] [--log <arquivo>]
                             (configuração em stdin)
  vpn-process-helper.py down <openvpn|openfortivpn> <id>
"""
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

RUN_ROOT = Path("/run/ultimatevpngui")
MAX_CONF = 1 << 20      # 1 MiB
MAX_FILE = 1 << 20
ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
CTRL_RE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}

BINARIES = {
    "openvpn": ("/usr/local/sbin/openvpn", "/usr/sbin/openvpn"),
    "openfortivpn": ("/usr/local/bin/openfortivpn", "/usr/bin/openfortivpn"),
}

# -- OpenVPN -------------------------------------------------------------------
# Diretivas de cliente permitidas. Fica de fora tudo que executa programas
# (up, down, route-up, ipchange, tls-verify, iproute, script-security...),
# carrega código (plugin, engine, providers, pkcs11-providers), grava ou lê
# arquivos arbitrários (log, status, writepid, cd, chroot, config, tmp-dir,
# replay-persist, dev-node, tls-export-cert...) ou abre interfaces de
# controle (management*). Diretivas desconhecidas também são recusadas.
OVPN_ALLOWED = {
    "allow-compression", "allow-recursive-routing", "askpass", "auth", "auth-nocache",
    "auth-retry", "auth-token-user", "auth-user-pass", "bind", "block-ipv6", "ca",
    "cert", "cipher", "client", "comp-lzo", "compress", "connect-retry",
    "connect-retry-max", "connect-timeout", "crl-verify", "data-ciphers",
    "data-ciphers-fallback", "dev", "dev-type", "dh", "dhcp-option", "disable-dco",
    "dns", "explicit-exit-notify", "extra-certs", "float", "fragment", "group",
    "hand-window", "http-proxy", "http-proxy-option", "http-proxy-retry",
    "http-proxy-timeout", "ifconfig", "ifconfig-ipv6", "ifconfig-nowarn",
    "ignore-unknown-option", "inactive", "keepalive", "key", "key-direction",
    "key-method", "link-mtu", "local", "lport", "mark", "mlock", "mssfix", "mtu-disc",
    "mute", "mute-replay-warnings", "ncp-ciphers", "ncp-disable", "nice", "nobind",
    "ns-cert-type", "peer-fingerprint", "persist-key", "persist-local-ip",
    "persist-remote-ip", "persist-tun", "ping", "ping-exit", "ping-restart",
    "ping-timer-rem", "pkcs12", "port", "proto", "pull", "pull-filter",
    "push-peer-info", "rcvbuf", "redirect-gateway", "redirect-private", "remote",
    "remote-cert-eku", "remote-cert-ku", "remote-cert-tls", "remote-random",
    "remote-random-hostname", "reneg-bytes", "reneg-pkts", "reneg-sec",
    "resolv-retry", "route", "route-delay", "route-gateway", "route-ipv6",
    "route-ipv6-gateway", "route-metric", "route-nopull", "rport", "secret",
    "server-poll-timeout", "setenv", "single-session", "sndbuf", "socks-proxy",
    "socks-proxy-retry", "static-challenge", "tls-auth", "tls-cert-profile",
    "tls-cipher", "tls-ciphersuites", "tls-client", "tls-crypt", "tls-crypt-v2",
    "tls-exit", "tls-groups", "tls-timeout", "tls-version-max", "tls-version-min",
    "topology", "tran-window", "tun-ipv6", "tun-mtu", "tun-mtu-extra", "txqueuelen",
    "user", "verb", "verify-hash", "verify-x509-name",
}
# diretiva -> índice do argumento que é um arquivo
OVPN_FILE_ARG = {
    "ca": 0, "cert": 0, "key": 0, "pkcs12": 0, "tls-auth": 0, "tls-crypt": 0,
    "tls-crypt-v2": 0, "extra-certs": 0, "dh": 0, "secret": 0, "crl-verify": 0,
    "auth-user-pass": 0, "askpass": 0, "http-proxy": 2, "socks-proxy": 2,
}
OVPN_NOT_FILE = {"[inline]", "auto", "auto-nct", "stdin", "none"}
OVPN_INLINE = {
    "ca", "cert", "key", "pkcs12", "tls-auth", "tls-crypt", "tls-crypt-v2",
    "extra-certs", "dh", "secret", "crl-verify", "auth-user-pass", "http-proxy-user-pass",
}

# -- openfortivpn ----------------------------------------------------------------
# Fica de fora: pppd-plugin (carrega biblioteca como root), pppd-log (grava
# em qualquer arquivo), pppd-call e pppd-ipparam (influenciam scripts do pppd).
FORTI_ALLOWED = {
    "host", "port", "username", "password", "otp", "otp-prompt", "otp-delay",
    "no-ftm-push", "realm", "trusted-cert", "ca-file", "user-cert", "user-key",
    "set-routes", "set-dns", "half-internet-routes", "pppd-use-peerdns",
    "pppd-ifname", "use-resolvconf", "use-syslog", "insecure-ssl", "cipher-list",
    "min-tls", "seclevel-1", "persistent", "sni", "check-virtual-desktop", "user-agent",
}
FORTI_FILE_KEYS = {"ca-file", "user-cert", "user-key"}


class Invalid(ValueError):
    pass


# -- contexto ----------------------------------------------------------------------
class User:
    def __init__(self):
        uid = os.environ.get("SUDO_UID", "0")
        if not uid.isdigit():
            raise Invalid("SUDO_UID inválido")
        self.pw = pwd.getpwuid(int(uid))
        self.uid, self.gid = self.pw.pw_uid, self.pw.pw_gid

    def __enter__(self):
        """Assume temporariamente as permissões do usuário (euid/egid)."""
        if self.uid == 0:
            return self
        self._groups = os.getgroups()
        os.setgroups(os.getgrouplist(self.pw.pw_name, self.gid))
        os.setegid(self.gid)
        os.seteuid(self.uid)
        return self

    def __exit__(self, *exc):
        if self.uid == 0:
            return False
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(self._groups)
        return False


def binary_for(kind: str) -> str:
    for path in BINARIES[kind]:
        st = os.stat(path) if os.path.exists(path) else None
        # Só binários do root, que o usuário não consegue trocar.
        if st and st.st_uid == 0 and not st.st_mode & 0o022 and os.access(path, os.X_OK):
            return path
    raise RuntimeError(f"{kind} não encontrado em {', '.join(BINARIES[kind])}")


class Paths:
    def __init__(self, user: User, kind: str, ident: str):
        self.dir = RUN_ROOT / str(user.uid)
        base = f"{kind}-{ident}"
        self.conf = self.dir / f"{base}.conf"
        self.pid = self.dir / f"{base}.pid"
        self.files = self.dir / f"{base}.files"

    def prepare(self):
        for d in (RUN_ROOT, self.dir):
            d.mkdir(mode=0o755, exist_ok=True)
            st = os.lstat(d)
            if st.st_uid != 0 or not os.path.isdir(d) or os.path.islink(d):
                raise RuntimeError(f"{d} não pertence ao root")
            os.chmod(d, 0o755)

    def cleanup(self):
        for f in (self.conf, self.pid):
            try:
                f.unlink()
            except FileNotFoundError:
                pass
        shutil.rmtree(self.files, ignore_errors=True)


def write_root_file(path: Path, data: bytes, mode: int):
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


# -- leitura dos arquivos do usuário --------------------------------------------------
class FileCopier:
    """Lê arquivos citados na configuração com as permissões do usuário e
    guarda uma cópia que só o root lê; devolve o caminho da cópia."""

    def __init__(self, user: User, paths: Paths):
        self.user, self.paths, self.count = user, paths, 0

    def copy(self, src: str) -> str:
        if not src.startswith("/"):
            raise Invalid(f"Caminho de arquivo deve ser absoluto: {src}")
        with self.user:
            try:
                fd = os.open(src, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as exc:
                raise Invalid(f"Não foi possível ler {src} como {self.user.pw.pw_name}: {exc.strerror}")
            try:
                st = os.fstat(fd)
                if not (st.st_mode & 0o170000 == 0o100000):  # arquivo regular
                    raise Invalid(f"Não é um arquivo regular: {src}")
                data = os.read(fd, MAX_FILE + 1)
            finally:
                os.close(fd)
        if len(data) > MAX_FILE:
            raise Invalid(f"Arquivo grande demais: {src}")
        if self.count == 0:
            shutil.rmtree(self.paths.files, ignore_errors=True)
            os.mkdir(self.paths.files, 0o700)
        self.count += 1
        dest = self.paths.files / f"{self.count:02d}"
        write_root_file(dest, data, 0o600)
        return str(dest)


# -- filtros --------------------------------------------------------------------------
def ovpn_tokens(line: str) -> list[str]:
    tokens, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c.isspace():
            i += 1
            continue
        if c in "#;":
            break
        tok = []
        if c in "\"'":
            quote, i, closed = c, i + 1, False
            while i < n:
                if line[i] == "\\" and quote == '"' and i + 1 < n:
                    tok.append(line[i + 1])
                    i += 2
                    continue
                if line[i] == quote:
                    i, closed = i + 1, True
                    break
                tok.append(line[i])
                i += 1
            if not closed:
                raise Invalid("Aspas sem fechamento na configuração")
        else:
            while i < n and not line[i].isspace():
                if line[i] == "\\" and i + 1 < n:
                    tok.append(line[i + 1])
                    i += 2
                    continue
                tok.append(line[i])
                i += 1
        tokens.append("".join(tok))
    return tokens


def ovpn_quote(arg: str) -> str:
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'


def filter_openvpn(text: str, copier: FileCopier) -> str:
    out, inline, in_connection = [], None, False
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if CTRL_RE.search(line):
            raise Invalid("Caractere de controle na configuração")
        stripped = line.strip()
        if inline:
            if stripped == f"</{inline}>":
                out.append(stripped)
                inline = None
            elif stripped.startswith("<"):
                # O OpenVPN encerra o bloco em qualquer linha que comece com a
                # tag de fechamento; recusar "<" evita esconder diretivas aqui.
                raise Invalid(f"Linha inesperada dentro de <{inline}>")
            else:
                out.append(stripped)
            continue
        if not stripped or stripped[0] in "#;":
            continue
        m = re.fullmatch(r"<(/?)([a-z0-9-]+)>", stripped)
        if m:
            closing, tag = m.groups()
            if tag == "connection":
                if bool(closing) != in_connection:
                    raise Invalid("Bloco <connection> malformado")
                in_connection = not closing
                out.append(stripped)
                continue
            if closing or tag not in OVPN_INLINE:
                raise Invalid(f"Bloco não permitido: <{tag}>")
            inline = tag
            out.append(stripped)
            continue
        if stripped.startswith("-"):
            raise Invalid(f"Linha não permitida: {stripped[:40]}")
        tokens = ovpn_tokens(stripped)
        if not tokens:
            continue
        name, args = tokens[0].lower(), tokens[1:]
        if name not in OVPN_ALLOWED:
            raise Invalid(f"Diretiva do OpenVPN não permitida: {name}")
        if name == "setenv" and args and args[0].lower() == "opt":
            raise Invalid("Diretiva do OpenVPN não permitida: setenv opt")
        if name == "crl-verify" and len(args) > 1 and args[1].lower() == "dir":
            raise Invalid("crl-verify com diretório não é suportado")
        idx = OVPN_FILE_ARG.get(name)
        if idx is not None and len(args) > idx and args[idx].lower() not in OVPN_NOT_FILE:
            args[idx] = copier.copy(args[idx])
        out.append(" ".join([name] + [ovpn_quote(a) for a in args]))
    if inline or in_connection:
        raise Invalid("Bloco sem fechamento na configuração")
    return "\n".join(out) + "\n"


def filter_openfortivpn(text: str, copier: FileCopier) -> str:
    out = []
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if CTRL_RE.search(line):
            raise Invalid("Caractere de controle na configuração")
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        key, sep, value = s.partition("=")
        key, value = key.strip(), value.strip()
        if not sep:
            raise Invalid(f"Linha inválida: {s[:40]}")
        if key not in FORTI_ALLOWED:
            raise Invalid(f"Chave do openfortivpn não permitida: {key}")
        if key in FORTI_FILE_KEYS and not value.startswith("pkcs11:"):
            value = copier.copy(value)
        out.append(f"{key} = {value}")
    return "\n".join(out) + "\n"


# -- processo -------------------------------------------------------------------------
def running_pid(paths: Paths, binary: str) -> int | None:
    """PID do cliente iniciado por este helper, conferindo executável e
    linha de comando (um PID antigo pode ter sido reaproveitado)."""
    try:
        pid = int(paths.pid.read_text().strip())
        exe = os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)")
        args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except (OSError, ValueError):
        return None
    if os.path.realpath(exe) != os.path.realpath(binary) or str(paths.conf).encode() not in args:
        return None
    return pid


def open_log(user: User, path: str | None) -> int:
    if not path:
        return os.open(os.devnull, os.O_WRONLY)
    if not path.startswith("/"):
        raise Invalid("O log deve ser um caminho absoluto")
    with user:  # o usuário só consegue abrir o que ele mesmo pode gravar
        return os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)


def do_up(kind: str, ident: str, saml: bool, log: str | None):
    user = User()
    binary = binary_for(kind)
    paths = Paths(user, kind, ident)
    paths.prepare()
    pid = running_pid(paths, binary)
    if pid:
        print(f"Já em execução (PID {pid})")
        return
    data = sys.stdin.buffer.read(MAX_CONF + 1)
    if len(data) > MAX_CONF:
        raise Invalid("Configuração grande demais")
    text = data.decode("utf-8")
    paths.cleanup()
    copier = FileCopier(user, paths)
    try:
        conf = (filter_openvpn if kind == "openvpn" else filter_openfortivpn)(text, copier)
        write_root_file(paths.conf, conf.encode(), 0o600)
        if kind == "openvpn":
            cmd = [binary, "--config", str(paths.conf), "--script-security", "1"]
        else:
            cmd = [binary, "-c", str(paths.conf)] + (["--saml-login"] if saml else [])
        logfd = open_log(user, log)
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=logfd, stderr=logfd,
                                    cwd="/", env=ENV, start_new_session=True, close_fds=True)
        finally:
            os.close(logfd)
        write_root_file(paths.pid, f"{proc.pid}\n".encode(), 0o644)
        time.sleep(1.5)
        if proc.poll() is not None:
            raise RuntimeError(f"{kind} terminou logo ao iniciar (código {proc.returncode}); veja o log")
    except BaseException:
        paths.cleanup()
        raise
    print(f"Conectando (PID {proc.pid})")


def do_down(kind: str, ident: str):
    user = User()
    binary = binary_for(kind)
    paths = Paths(user, kind, ident)
    pid = running_pid(paths, binary)
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(40):  # até 10 s para o cliente desfazer rotas/DNS
            if running_pid(paths, binary) != pid:
                break
            time.sleep(0.25)
        else:
            os.kill(pid, signal.SIGKILL)
    paths.cleanup()
    print("Desconectada.")


def main():
    args = sys.argv[1:]
    if len(args) < 3 or args[0] not in ("up", "down") or args[1] not in BINARIES:
        raise Invalid("Uso: vpn-process-helper.py {up|down} {openvpn|openfortivpn} <id> [--saml] [--log <arquivo>]")
    action, kind, ident, rest = args[0], args[1], args[2], args[3:]
    if not ID_RE.fullmatch(ident):
        raise Invalid("Identificador inválido")
    if action == "down":
        if rest:
            raise Invalid("Argumentos inválidos")
        do_down(kind, ident)
        return
    saml, log = False, None
    while rest:
        opt = rest.pop(0)
        if opt == "--saml" and kind == "openfortivpn":
            saml = True
        elif opt == "--log" and rest:
            log = rest.pop(0)
        else:
            raise Invalid(f"Argumento inválido: {opt}")
    do_up(kind, ident, saml, log)


if __name__ == "__main__":
    try:
        main()
    except (Invalid, UnicodeDecodeError) as exc:
        print(f"Pedido inválido: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f"Falha: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
        sys.exit(1)
