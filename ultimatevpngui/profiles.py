"""Descoberta, leitura e criação de perfis de VPN.

Cada perfil é um arquivo `<nome>.conf`. A primeira linha `type = <plugin>`
define qual plugin (em scripts/) sabe conectar/desconectar/checar o status
desse perfil. Perfis antigos sem essa linha são tratados como
`openfortivpn`, para manter compatibilidade com configurações já existentes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TYPE = "openfortivpn"

def xdg_config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", f"{Path.home()}/.config"))


def primary_profiles_dir() -> Path:
    d = xdg_config_home() / "ultimatevpngui" / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def extra_profile_dirs() -> list[Path]:
    """Diretórios adicionais de perfis (ex.: uma pasta sincronizada), um por
    linha em ~/.config/ultimatevpngui/profile_dirs. Linhas vazias e
    iniciadas por '#' são ignoradas; '~' é expandido."""
    cfg = xdg_config_home() / "ultimatevpngui" / "profile_dirs"
    dirs: list[Path] = []
    try:
        for line in cfg.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                dirs.append(Path(line).expanduser())
    except OSError:
        pass
    return dirs


def profile_dirs() -> list[Path]:
    dirs = [primary_profiles_dir()]
    for p in extra_profile_dirs():
        if p.is_dir() and p not in dirs:
            dirs.append(p)
    return dirs


@dataclass
class Profile:
    name: str
    path: Path
    type: str


def parse_type(conf_path: Path) -> str:
    try:
        for line in conf_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if sep and key.strip() == "type":
                return value.strip()
    except Exception:
        pass
    return DEFAULT_TYPE


def parse_test_ips(conf_path: Path) -> list[str]:
    """Lê os IPs de teste de conectividade de um perfil.

    Aceita uma ou mais linhas `test_ip = <ip>` / `test_ips = <ip1>, <ip2>`;
    listas separadas por vírgula ou espaço são aceitas em qualquer uma das
    duas chaves.
    """
    ips: list[str] = []
    try:
        for line in conf_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if sep and key.strip() in ("test_ip", "test_ips"):
                for token in value.replace(",", " ").split():
                    if token not in ips:
                        ips.append(token)
    except Exception:
        pass
    return ips


def list_profiles() -> list[Profile]:
    seen: set[str] = set()
    profiles: list[Profile] = []
    for d in profile_dirs():
        for conf in sorted(d.glob("*.conf")):
            if conf.stem in seen:
                continue
            seen.add(conf.stem)
            profiles.append(Profile(name=conf.stem, path=conf, type=parse_type(conf)))
    return profiles


def _ensure_type_line(body: str, vpn_type: str) -> str:
    body = body.strip()
    lines = body.splitlines()
    has_type_line = any(
        line.strip().partition("=")[0].strip() == "type" for line in lines if line.strip()
    )
    content = body if has_type_line else f"type = {vpn_type}\n{body}"
    return content.rstrip() + "\n"


def validate_name(name: str) -> str:
    name = name.strip()
    if not name or "/" in name or name.startswith("."):
        raise ValueError("Nome de perfil inválido (não pode ser vazio, conter '/' ou começar com '.').")
    return name


def new_profile_path(name: str) -> Path:
    """Caminho de um perfil novo; falha se já existir um perfil com esse nome."""
    name = validate_name(name)
    if any(p.name == name for p in list_profiles()):
        raise FileExistsError(f"Já existe um perfil '{name}'.")
    return primary_profiles_dir() / f"{name}.conf"


def _write_private(path: Path, text: str) -> None:
    """Grava o arquivo legível só pelo dono: perfis podem conter senhas."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)


def write_profile_file(path: Path, text: str, auth: tuple[str, str] | None = None) -> None:
    """Grava o .conf e, para OpenVPN, o arquivo de credenciais `<perfil>.auth`
    (removido quando `auth` é None)."""
    _write_private(path, text.rstrip() + "\n")
    auth_path = path.with_suffix(".auth")
    if auth is not None:
        _write_private(auth_path, f"{auth[0]}\n{auth[1]}\n")
    else:
        auth_path.unlink(missing_ok=True)


def create_profile(name: str, vpn_type: str, body: str) -> Path:
    if not vpn_type:
        raise ValueError("Selecione um tipo de VPN (plugin).")
    path = new_profile_path(name)
    _write_private(path, _ensure_type_line(body, vpn_type))
    return path


def read_profile_body(profile: Profile) -> str:
    return profile.path.read_text(encoding="utf-8", errors="ignore")


def write_profile_body(profile: Profile, body: str, vpn_type: str | None = None) -> None:
    path = profile.path
    if not path.exists():
        raise FileNotFoundError(f"Perfil '{profile.name}' não existe mais em disco.")
    _write_private(path, _ensure_type_line(body, vpn_type or profile.type))


def delete_profile(profile: Profile) -> None:
    profile.path.unlink(missing_ok=True)
    profile.path.with_suffix(".auth").unlink(missing_ok=True)
