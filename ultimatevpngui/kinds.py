"""Tipos de VPN com formulário próprio de cadastro.

Um "tipo" (kind) é um conceito só da interface: vários tipos podem usar o
mesmo plugin de scripts/. Por exemplo, "FortiClient SSL" e "FortiClient SSL
+ SAML" usam o plugin `openfortivpn`, diferenciados pela chave `saml` do
perfil.

Este módulo não depende de GTK: converte o texto de um `.conf` em valores
de formulário (parse_form) e de volta em texto (build_profile).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import ipsec


@dataclass(frozen=True)
class VpnKind:
    id: str
    label: str
    plugin: str
    description: str


OPENVPN = VpnKind(
    "openvpn", "OpenVPN", "openvpn",
    "Cliente OpenVPN a partir de um arquivo de configuração .ovpn.",
)
FORTI_SSL = VpnKind(
    "forti-ssl", "FortiClient SSL", "openfortivpn",
    "SSL VPN da Fortinet com usuário e senha (openfortivpn).",
)
FORTI_SSL_SAML = VpnKind(
    "forti-ssl-saml", "FortiClient SSL + SAML", "openfortivpn",
    "SSL VPN da Fortinet com login SAML/SSO no navegador (openfortivpn --saml-login).",
)
FORTI_IPSEC_SAML = VpnKind(
    "forti-ipsec-saml", "FortiClient IPsec + SAML", ipsec.PLUGIN,
    "IPsec/IKEv2 com PSK e login SAML/SSO no navegador (strongSwan).",
)
GENERIC = VpnKind(
    "generic", "Outros", "",
    "Perfil de um plugin sem formulário próprio, editado como texto.",
)

KINDS: tuple[VpnKind, ...] = (OPENVPN, FORTI_SSL, FORTI_SSL_SAML, FORTI_IPSEC_SAML)
ALL_KINDS: tuple[VpnKind, ...] = KINDS + (GENERIC,)
KINDS_BY_ID = {k.id: k for k in ALL_KINDS}

FALSE_WORDS = {"0", "no", "false", "off", "nao", "não"}

# Valores iniciais de um perfil novo, por tipo.
DEFAULTS: dict[str, dict[str, str]] = {
    OPENVPN.id: {"config": "client\ndev tun\nproto udp\nremote vpn.exemplo.com 1194\n"
                           "resolv-retry infinite\nnobind\npersist-key\npersist-tun\nverb 3\n"},
    FORTI_SSL.id: {"port": "443", "set-dns": "0", "set-routes": "1"},
    FORTI_SSL_SAML.id: {"port": "443", "set-dns": "0", "set-routes": "1", "browser": "xdg-open"},
    FORTI_IPSEC_SAML.id: dict(ipsec.DEFAULTS),
}


@dataclass(frozen=True)
class Summary:
    kind: VpnKind
    gateway: str
    user: str


# -- helpers de parsing ------------------------------------------------------
def _split_kv(line: str) -> Optional[tuple[str, str]]:
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        return None
    key, _, value = s.partition("=")
    return key.strip(), value.strip()


def _commented_kv(line: str) -> Optional[tuple[str, str]]:
    s = line.strip()
    if not s.startswith("#"):
        return None
    return _split_kv(s.lstrip("#"))


def split_list(value: str) -> list[str]:
    out: list[str] = []
    for token in value.replace(",", " ").split():
        if token not in out:
            out.append(token)
    return out


def _trim_blank(lines: list[str]) -> str:
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def auth_path_for(conf_path: Path) -> Path:
    """Arquivo de credenciais do OpenVPN (auth-user-pass) de um perfil."""
    return conf_path.with_suffix(".auth")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


# -- descoberta do tipo --------------------------------------------------------
def kind_for(plugin_type: str, text: str) -> VpnKind:
    if plugin_type == "openvpn":
        return OPENVPN
    if plugin_type == ipsec.PLUGIN:
        return FORTI_IPSEC_SAML
    if plugin_type == "openfortivpn":
        for line in text.splitlines():
            kv = _split_kv(line)
            if kv and kv[0] == "saml":
                return FORTI_SSL if kv[1].lower() in FALSE_WORDS else FORTI_SSL_SAML
        # Perfis antigos (sem a chave) sempre conectaram com --saml-login.
        return FORTI_SSL_SAML
    return GENERIC


# -- FortiClient SSL / SSL+SAML (openfortivpn, formato chave = valor) -----------
_FORTI_KEYS = {
    "type", "saml", "browser", "host", "port", "username", "password", "realm",
    "trusted-cert", "set-dns", "set-routes", "test_ip", "test_ips",
}


def _parse_forti(text: str) -> tuple[dict[str, str], str]:
    values: dict[str, str] = {}
    certs: list[str] = []
    ips: list[str] = []
    extras: list[str] = []
    for line in text.splitlines():
        kv = _split_kv(line)
        if kv is None:
            ckv = _commented_kv(line)
            # Perfis antigos guardam `#browser = ...` e `#type = ...`
            # comentados (o openfortivpn não aceitava chaves estranhas).
            if ckv and ckv[0] == "browser" and "browser" not in values:
                values["browser"] = ckv[1]
                continue
            if ckv and ckv[0] == "type":
                continue
            extras.append(line)
            continue
        key, value = kv
        if key == "trusted-cert":
            if value not in certs:
                certs.append(value)
        elif key in ("test_ip", "test_ips"):
            ips.extend(ip for ip in split_list(value) if ip not in ips)
        elif key in _FORTI_KEYS:
            values[key] = value
        else:
            extras.append(line)
    values["trusted-cert"] = ", ".join(certs)
    values["test_ip"] = ", ".join(ips)
    return values, _trim_blank(extras)


def _build_forti(values: dict[str, str], extras: str, saml: bool) -> str:
    lines = ["type = openfortivpn", f"saml = {1 if saml else 0}"]

    def add(key: str) -> None:
        value = values.get(key, "").strip()
        if value:
            lines.append(f"{key} = {value}")

    if saml:
        add("browser")
    add("host")
    add("port")
    add("username")
    if not saml:
        add("password")
        add("realm")
    for cert in split_list(values.get("trusted-cert", "")):
        lines.append(f"trusted-cert = {cert}")
    lines.append(f"set-dns = {values.get('set-dns', '0') or '0'}")
    lines.append(f"set-routes = {values.get('set-routes', '1') or '1'}")
    ips = split_list(values.get("test_ip", ""))
    if ips:
        lines.append("test_ip = " + ", ".join(ips))
    if extras.strip():
        lines.append("")
        lines.append(extras.strip())
    return "\n".join(lines) + "\n"


# -- FortiClient IPsec + SAML (forti-ipsec, chave = valor) --------------------
def _parse_ipsec(text: str) -> tuple[dict[str, str], str]:
    values = ipsec.parse_profile(text)
    extras = []
    for line in text.splitlines():
        kv = _split_kv(line)
        if kv and (kv[0] in ipsec.KEYS or kv[0] in ("type", "test_ips")):
            continue
        extras.append(line)
    return values, _trim_blank(extras)


def _build_ipsec(values: dict[str, str], extras: str) -> str:
    lines = [f"type = {ipsec.PLUGIN}"]
    for key in ipsec.KEYS:
        value = values.get(key, ipsec.DEFAULTS[key])
        value = value.strip() if key not in ("psk", "password") else value
        if key == "test_ip":
            value = ", ".join(split_list(value))
        if value or key in ("psk",):
            lines.append(f"{key} = {value}")
    if extras.strip():
        lines.append("")
        lines.append(extras.strip())
    return "\n".join(lines) + "\n"


# -- OpenVPN (arquivo .ovpn + linhas do ultimatevpngui) -------------------------
_AUTH_RE = re.compile(r"^\s*auth-user-pass(?:\s+(\S+))?\s*$")
REMOTE_RE = re.compile(r"^\s*remote\s+(\S+)(?:\s+(\d+))?", re.MULTILINE)

# Diretivas do OpenVPN cujo 1º argumento é um caminho de arquivo.
_PATH_DIRECTIVES = {
    "ca", "cert", "key", "tls-auth", "tls-crypt", "tls-crypt-v2", "pkcs12",
    "crl-verify", "dh", "secret", "auth-user-pass", "askpass", "extra-certs",
}


def _parse_openvpn(text: str, conf_path: Optional[Path]) -> tuple[dict[str, str], str]:
    auth_file = auth_path_for(conf_path) if conf_path else None
    ips: list[str] = []
    body: list[str] = []
    for line in text.splitlines():
        kv = _split_kv(line)
        if kv and kv[0] == "type":
            continue
        if kv and kv[0] in ("test_ip", "test_ips"):
            ips.extend(ip for ip in split_list(kv[1]) if ip not in ips)
            continue
        m = _AUTH_RE.match(line)
        if m and auth_file is not None and m.group(1) == str(auth_file):
            continue  # gerenciado pelos campos Usuário/Senha
        body.append(line)

    values = {"config": _trim_blank(body) + "\n", "test_ip": ", ".join(ips),
              "username": "", "password": ""}
    if auth_file is not None and auth_file.exists():
        creds = _read_text(auth_file).splitlines()
        values["username"] = creds[0] if creds else ""
        values["password"] = creds[1] if len(creds) > 1 else ""
    return values, ""


def _build_openvpn(values: dict[str, str], conf_path: Path) -> tuple[str, Optional[tuple[str, str]]]:
    username = values.get("username", "").strip()
    password = values.get("password", "")
    lines = ["type = openvpn"]
    ips = split_list(values.get("test_ip", ""))
    if ips:
        lines.append("test_ip = " + ", ".join(ips))
    for line in values.get("config", "").strip().splitlines():
        if username and _AUTH_RE.match(line):
            continue  # substituído pelo arquivo de credenciais do perfil
        lines.append(line)
    auth = None
    if username:
        lines.append(f"auth-user-pass {auth_path_for(conf_path)}")
        auth = (username, password)
    return "\n".join(lines) + "\n", auth


def absolutize_ovpn_paths(text: str, base_dir: Path) -> str:
    """Converte caminhos relativos (ca, cert, key...) de um .ovpn importado
    em absolutos: o plugin roda o openvpn a partir de outro diretório."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if (
            len(parts) >= 2
            and parts[0] in _PATH_DIRECTIVES
            and not parts[1].startswith(("/", "[", "~"))
        ):
            candidate = (base_dir / parts[1]).resolve()
            if candidate.exists():
                indent = line[: len(line) - len(line.lstrip())]
                line = indent + " ".join([parts[0], str(candidate)] + parts[2:])
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


# -- API pública -----------------------------------------------------------------
def parse_form(kind: VpnKind, text: str, conf_path: Optional[Path] = None) -> tuple[dict[str, str], str]:
    """Texto do .conf -> (valores do formulário, linhas extras)."""
    if kind in (FORTI_SSL, FORTI_SSL_SAML):
        return _parse_forti(text)
    if kind is FORTI_IPSEC_SAML:
        return _parse_ipsec(text)
    if kind is OPENVPN:
        return _parse_openvpn(text, conf_path)
    return {"raw": text}, ""


def build_profile(
    kind: VpnKind, values: dict[str, str], extras: str, conf_path: Path
) -> tuple[str, Optional[tuple[str, str]]]:
    """Valores do formulário -> (texto do .conf, credenciais auth-user-pass ou None)."""
    if kind is FORTI_SSL:
        return _build_forti(values, extras, saml=False), None
    if kind is FORTI_SSL_SAML:
        return _build_forti(values, extras, saml=True), None
    if kind is FORTI_IPSEC_SAML:
        return _build_ipsec(values, extras), None
    if kind is OPENVPN:
        return _build_openvpn(values, conf_path)
    return values.get("raw", ""), None


def summarize(plugin_type: str, conf_path: Path) -> Summary:
    text = _read_text(conf_path)
    kind = kind_for(plugin_type, text)
    gateway = user = ""
    if kind in (FORTI_SSL, FORTI_SSL_SAML):
        values, _ = _parse_forti(text)
        gateway = values.get("host", "")
        port = values.get("port", "")
        if gateway and port and port != "443":
            gateway = f"{gateway}:{port}"
        user = values.get("username", "")
    elif kind is OPENVPN:
        m = REMOTE_RE.search(text)
        if m:
            gateway = m.group(1) + (f":{m.group(2)}" if m.group(2) else "")
        auth = auth_path_for(conf_path)
        if auth.exists():
            creds = _read_text(auth).splitlines()
            user = creds[0] if creds else ""
    elif kind is FORTI_IPSEC_SAML:
        values = ipsec.parse_profile(text)
        gateway = ", ".join(split_list(values["gateway"]))
        user = values["username"] if not ipsec.is_true(values["sso"]) else "(SSO)"
    else:
        for line in text.splitlines():
            kv = _split_kv(line)
            if kv and kv[0] in ("host", "gateway", "server") and not gateway:
                gateway = kv[1]
            if kv and kv[0] in ("username", "user") and not user:
                user = kv[1]
    return Summary(kind, gateway, user)
