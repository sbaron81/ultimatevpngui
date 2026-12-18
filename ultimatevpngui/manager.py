"""Coordena perfis, plugins e o cache de status; roda o polling em background."""
from __future__ import annotations

import re
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import kinds, sysinfo
from .kinds import Summary, VpnKind
from .plugins import Plugin, StatusResult, VpnState, discover_plugins
from .profiles import (
    Profile,
    create_profile as _create_profile,
    delete_profile as _delete_profile,
    list_profiles,
    new_profile_path,
    parse_test_ips,
    read_profile_body,
    write_profile_body,
    write_profile_file,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
CONF_TEMPLATES_DIR = REPO_ROOT / "conf"

POLL_INTERVAL_SECONDS = 5.0
PING_TIMEOUT_SECONDS = 2


@dataclass(frozen=True)
class PingResult:
    ip: str
    ok: bool
    detail: str


# IP ou nome de host; nunca começa com "-" (seria lido como opção do ping).
_HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.:-]{0,252})")


def _ping_once(ip: str, timeout: int = PING_TIMEOUT_SECONDS) -> PingResult:
    if not _HOST_RE.fullmatch(ip):
        return PingResult(ip, False, "Endereço inválido.")
    try:
        r = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), ip],
            capture_output=True,
            text=True,
            timeout=timeout + 2,
        )
    except subprocess.TimeoutExpired:
        return PingResult(ip, False, "Tempo esgotado.")
    except Exception as e:
        return PingResult(ip, False, str(e))
    if r.returncode == 0:
        m = re.search(r"time=([\d.]+\s*ms)", r.stdout)
        return PingResult(ip, True, f"OK ({m.group(1)})" if m else "OK")
    return PingResult(ip, False, "Sem resposta")


@dataclass(frozen=True)
class ConnectionInfo:
    pid: Optional[int]
    started_at: Optional[datetime]
    interface: Optional[str]
    rx_bytes: Optional[int]
    tx_bytes: Optional[int]


_PID_RE = re.compile(r"CONNECTED\s+(\d+)")


class VpnManager:
    def __init__(self):
        self._lock = threading.Lock()
        self.plugins: dict[str, Plugin] = {}
        self.profiles: list[Profile] = []
        self.status: dict[str, StatusResult] = {}
        self._on_update: list[Callable[[], None]] = []
        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self.reload()

    # -- observadores ---------------------------------------------------
    def subscribe(self, callback: Callable[[], None]) -> None:
        self._on_update.append(callback)

    def _notify(self) -> None:
        for cb in list(self._on_update):
            try:
                cb()
            except Exception:
                pass

    # -- descoberta -------------------------------------------------------
    def reload(self) -> None:
        with self._lock:
            self.plugins = discover_plugins(SCRIPTS_DIR)
            self.profiles = list_profiles()
            known = {p.name for p in self.profiles}
            self.status = {k: v for k, v in self.status.items() if k in known}
        self._notify()

    def plugin_for(self, profile: Profile) -> Optional[Plugin]:
        return self.plugins.get(profile.type)

    # -- ações --------------------------------------------------------------
    def connect(self, profile: Profile) -> tuple[bool, str]:
        plugin = self.plugin_for(profile)
        if plugin is None:
            return False, f"Nenhum plugin encontrado para o tipo '{profile.type}'."
        ok, msg = plugin.connect(profile.path)
        self.refresh_status(profile)
        return ok, msg

    def disconnect(self, profile: Profile) -> tuple[bool, str]:
        plugin = self.plugin_for(profile)
        if plugin is None:
            return False, f"Nenhum plugin encontrado para o tipo '{profile.type}'."
        ok, msg = plugin.disconnect(profile.path)
        self.refresh_status(profile)
        return ok, msg

    def refresh_status(self, profile: Profile) -> StatusResult:
        plugin = self.plugin_for(profile)
        if plugin is None:
            result = StatusResult(VpnState.ERROR, f"Plugin '{profile.type}' não encontrado")
        else:
            result = plugin.status(profile.path)
        with self._lock:
            self.status[profile.name] = result
        self._notify()
        return result

    def refresh_all_status(self) -> None:
        for profile in list(self.profiles):
            self.refresh_status(profile)

    def get_status(self, profile: Profile) -> StatusResult:
        return self.status.get(profile.name, StatusResult(VpnState.DISCONNECTED, ""))

    def any_connected(self) -> bool:
        return any(s.state == VpnState.CONNECTED for s in self.status.values())

    def routes(self, profile: Profile) -> tuple[bool, str]:
        plugin = self.plugin_for(profile)
        if plugin is None:
            return False, f"Nenhum plugin encontrado para o tipo '{profile.type}'."
        return plugin.routes(profile.path)

    def test_ips(self, profile: Profile) -> list[str]:
        return parse_test_ips(profile.path)

    def test_connectivity(self, profile: Profile) -> list[PingResult]:
        return [_ping_once(ip) for ip in self.test_ips(profile)]

    def connection_info(self, profile: Profile) -> ConnectionInfo:
        result = self.get_status(profile)
        if result.state != VpnState.CONNECTED:
            return ConnectionInfo(None, None, None, None, None)

        m = _PID_RE.search(result.detail or "")
        pid = int(m.group(1)) if m else None
        started_at = sysinfo.process_start_time(pid) if pid else None

        iface = None
        rx = tx = None
        ok, routes_text = self.routes(profile)
        if ok:
            iface = sysinfo.extract_interface(routes_text)
            if iface:
                stats = sysinfo.read_iface_stats(iface)
                if stats:
                    rx, tx = stats

        return ConnectionInfo(pid, started_at, iface, rx, tx)

    def log_path(self, profile: Profile) -> Optional[Path]:
        plugin = self.plugin_for(profile)
        if plugin is None:
            return None
        return plugin.log_path(profile.name)

    def read_log_tail(self, profile: Profile, lines: int = 400) -> str:
        path = self.log_path(profile)
        if path is None:
            return f"(nenhum plugin encontrado para o tipo '{profile.type}')"
        if not path.exists():
            return "(sem log ainda)"
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            return f"(erro ao ler log: {e})"
        tail = text.splitlines()[-lines:]
        return "\n".join(tail) if tail else "(log vazio)"

    # -- criação/remoção de perfis -------------------------------------
    def create_profile(self, name: str, vpn_type: str, body: str) -> Path:
        path = _create_profile(name, vpn_type, body)
        self.reload()
        return path

    def delete_profile(self, profile: Profile) -> None:
        _delete_profile(profile)
        self.reload()

    def read_profile(self, profile: Profile) -> str:
        return read_profile_body(profile)

    def update_profile(self, profile: Profile, body: str, vpn_type: str) -> None:
        write_profile_body(profile, body, vpn_type)
        self.reload()

    # -- formulários por tipo de VPN (ver kinds.py) ----------------------
    def summary(self, profile: Profile) -> Summary:
        return kinds.summarize(profile.type, profile.path)

    def load_form(self, profile: Profile, kind: VpnKind) -> tuple[dict[str, str], str]:
        return kinds.parse_form(kind, read_profile_body(profile), profile.path)

    def save_form(
        self,
        kind: VpnKind,
        name: str,
        values: dict[str, str],
        extras: str,
        profile: Optional[Profile] = None,
    ) -> Path:
        """Cria (profile=None) ou atualiza um perfil a partir do formulário."""
        if kind.plugin and kind.plugin not in self.plugins:
            raise ValueError(f"Plugin '{kind.plugin}' não encontrado em scripts/.")
        path = profile.path if profile is not None else new_profile_path(name)
        text, auth = kinds.build_profile(kind, values, extras, path)
        write_profile_file(path, text, auth)
        self.reload()
        return path

    def template_for(self, vpn_type: str) -> str:
        tpl = CONF_TEMPLATES_DIR / f"template-{vpn_type}.conf"
        if tpl.exists():
            return tpl.read_text(encoding="utf-8")
        return f"type = {vpn_type}\n"

    # -- polling em background -------------------------------------------
    def start_polling(self) -> None:
        if self._poll_thread is not None:
            return
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

    def stop_polling(self) -> None:
        self._stop_event.set()

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            self.refresh_all_status()
            self._stop_event.wait(POLL_INTERVAL_SECONDS)
