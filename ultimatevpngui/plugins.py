"""Descoberta e execução de plugins de VPN.

Um plugin é qualquer executável em scripts/ que implemente o contrato:

    <script> connect    <arquivo.conf>
    <script> disconnect <arquivo.conf>
    <script> status     <arquivo.conf>
    <script> routes     <arquivo.conf>   (opcional)

`status` deve imprimir uma linha em stdout ("CONNECTED <pid>", "CONNECTING"
ou "DISCONNECTED") e sair com o código correspondente:
    0 = conectada, 1 = desconectada, 2 = conectando, 3 = erro

`routes` é opcional: imprime em stdout as rotas relacionadas à VPN (texto
livre) e sai com 0 em caso de sucesso; plugins que não a implementam devem
sair com 3, igual a qualquer ação desconhecida.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


def xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", f"{Path.home()}/.local/share"))


class VpnState(Enum):
    CONNECTED = "CONNECTED"
    CONNECTING = "CONNECTING"
    DISCONNECTED = "DISCONNECTED"
    ERROR = "ERROR"


_EXIT_TO_STATE = {
    0: VpnState.CONNECTED,
    1: VpnState.DISCONNECTED,
    2: VpnState.CONNECTING,
}


@dataclass(frozen=True)
class StatusResult:
    state: VpnState
    detail: str


class Plugin:
    def __init__(self, path: Path):
        self.path = path
        self.name = path.stem

    def log_path(self, profile_name: str) -> Path:
        # Mesma convenção usada pelos scripts em scripts/: um log por
        # plugin+perfil em $XDG_DATA_HOME/ultimatevpngui/<plugin>/<perfil>.log
        return xdg_data_home() / "ultimatevpngui" / self.name / f"{profile_name}.log"

    def _run(self, action: str, conf_path: Path, timeout: float) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(self.path), action, str(conf_path)],
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def connect(self, conf_path: Path) -> tuple[bool, str]:
        try:
            r = self._run("connect", conf_path, timeout=30)
        except subprocess.TimeoutExpired:
            return False, "Tempo esgotado ao iniciar a conexão."
        except Exception as e:
            return False, f"Falha ao executar plugin '{self.name}': {e}"
        ok = r.returncode == 0
        detail = (r.stdout or r.stderr or "").strip()
        return ok, detail or ("Conectando..." if ok else "Falha ao conectar.")

    def disconnect(self, conf_path: Path) -> tuple[bool, str]:
        try:
            r = self._run("disconnect", conf_path, timeout=30)
        except subprocess.TimeoutExpired:
            return False, "Tempo esgotado ao desconectar."
        except Exception as e:
            return False, f"Falha ao executar plugin '{self.name}': {e}"
        ok = r.returncode == 0
        detail = (r.stdout or r.stderr or "").strip()
        return ok, detail or ("Desconectada." if ok else "Falha ao desconectar.")

    def status(self, conf_path: Path) -> StatusResult:
        try:
            r = self._run("status", conf_path, timeout=10)
        except Exception as e:
            return StatusResult(VpnState.ERROR, str(e))
        state = _EXIT_TO_STATE.get(r.returncode, VpnState.ERROR)
        detail = (r.stdout or r.stderr or "").strip()
        return StatusResult(state, detail)

    def routes(self, conf_path: Path) -> tuple[bool, str]:
        """Ação opcional: pede ao plugin as rotas relacionadas a esta VPN.

        Plugins que não implementam 'routes' devem sair com código 3 (mesmo
        código usado para "ação inválida" no restante do contrato).
        """
        try:
            r = self._run("routes", conf_path, timeout=10)
        except subprocess.TimeoutExpired:
            return False, "Tempo esgotado ao consultar rotas."
        except Exception as e:
            return False, f"Falha ao executar plugin '{self.name}': {e}"
        if r.returncode == 3:
            return False, f"O plugin '{self.name}' não implementa a ação 'routes'."
        ok = r.returncode == 0
        detail = (r.stdout or r.stderr or "").strip()
        return ok, detail or ("(sem rotas)" if ok else "Falha ao consultar rotas.")


def discover_plugins(scripts_dir: Path) -> dict[str, Plugin]:
    plugins: dict[str, Plugin] = {}
    if not scripts_dir.is_dir():
        return plugins
    for f in sorted(scripts_dir.iterdir()):
        if f.is_file() and (f.stat().st_mode & 0o111):
            plugins[f.stem] = Plugin(f)
    return plugins
