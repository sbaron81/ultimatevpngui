#!/usr/bin/env python3
"""Plugin ultimatevpngui: forti-ipsec (FortiClient IPsec/IKEv2 + SAML).

Contrato:
  forti-ipsec.py connect    <arquivo.conf>
  forti-ipsec.py disconnect <arquivo.conf>
  forti-ipsec.py status     <arquivo.conf>
  forti-ipsec.py routes     <arquivo.conf>

status: "CONNECTED" (0) | "DISCONNECTED" (1) | "CONNECTING" (2) | erro (3)

Divisão de privilégios:
  * a autenticação SAML (POST no gateway, callback em 127.0.0.1, navegador)
    roda como o usuário, num processo em background ("worker");
  * só a carga do túnel no strongSwan roda como root, pelo helper
    /usr/local/libexec/ultimatevpngui/ipsec-vici-helper.py (sudo NOPASSWD,
    instalado por install/install-helpers.sh). PSK e token SAML vão
    para o helper por stdin.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from ultimatevpngui import ipsec  # noqa: E402
from ultimatevpngui.browsers import BROWSERS  # noqa: E402

PLUGIN_NAME = Path(__file__).stem
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
STRONGSWAN_TABLE = os.environ.get("STRONGSWAN_ROUTE_TABLE", "220")
# Mensagens do sudo (e do sudo-rs) quando a regra NOPASSWD não cobre o comando.
SUDO_NEEDS_AUTH = re.compile(r"password|authentication is required|terminal is required", re.I)


class Ctx:
    def __init__(self, conf_path: Path):
        self.conf_path = conf_path
        self.profile = conf_path.stem
        state_dir = STATE_HOME / "ultimatevpngui" / PLUGIN_NAME
        data_dir = DATA_HOME / "ultimatevpngui" / PLUGIN_NAME
        state_dir.mkdir(parents=True, exist_ok=True)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = data_dir / f"{self.profile}.log"
        self.worker_file = state_dir / f"{self.profile}.connecting"
        self.up_marker = state_dir / f"{self.profile}.up"
        self.url_file = state_dir / f"{self.profile}.saml-url"
        self.values = ipsec.parse_profile(conf_path.read_text(encoding="utf-8", errors="ignore"))
        self.conn = ipsec.connection_name(self.profile)
        # Caminho fixo: o perfil não escolhe qual programa roda via sudo.
        self.helper = ipsec.DEFAULT_HELPER

    def log(self, msg: str) -> None:
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")

    def worker_pid(self) -> int | None:
        try:
            pid = int(self.worker_file.read_text().strip())
            os.kill(pid, 0)
            return pid
        except (OSError, ValueError):
            self.worker_file.unlink(missing_ok=True)
            return None

    def helper_run(self, args: list[str], stdin: str | None = None, interactive: bool = False,
                   timeout: float = 60) -> subprocess.CompletedProcess:
        """Roda o helper como root: sudo -n; se houver SUDO_ASKPASS e for uma
        ação do usuário (connect/disconnect), sudo -A."""
        if not Path(self.helper).exists():
            raise FileNotFoundError(
                f"Helper IPsec não instalado em {self.helper}. "
                "Rode: sudo ./install/install-helpers.sh")
        cmd = ["sudo", "-n", self.helper, *args]
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0 and SUDO_NEEDS_AUTH.search(r.stderr) and interactive and os.environ.get("SUDO_ASKPASS"):
            cmd[1] = "-A"
            r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0 and SUDO_NEEDS_AUTH.search(r.stderr):
            raise PermissionError(
                f"sudo pede senha para o helper. Libere-o no sudoers: "
                f"{os.environ.get('USER', 'usuario')} ALL=(root) NOPASSWD: {self.helper}")
        return r

    def real_state(self) -> dict | None:
        try:
            r = self.helper_run(["status", self.conn], timeout=15)
            if r.returncode == 0:
                return json.loads(r.stdout)
        except Exception:
            pass
        return None


def open_url(ctx: Ctx, url: str) -> None:
    browser = ctx.values.get("browser") or "xdg-open"
    if browser not in BROWSERS:
        ctx.log(f"Navegador '{browser}' não está na lista permitida; usando xdg-open.")
        browser = "xdg-open"
    if shutil.which(browser):
        subprocess.Popen([browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        ctx.log("Página de login SAML aberta no navegador. Conclua o login/MFA.")
    else:
        fd = os.open(ctx.url_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(url + "\n")
        ctx.log(f"Navegador '{browser}' não encontrado; URL SAML salva em {ctx.url_file} (0600).")


# -- worker (background) ------------------------------------------------------
def worker(ctx: Ctx) -> int:
    v = ctx.values
    try:
        errors = ipsec.validate(v)
        if errors:
            for e in errors:
                ctx.log(f"Configuração inválida: {e}")
            return 1
        gateway = ipsec.split_list(v["gateway"])[0]
        if ipsec.is_true(v.get("sso", "1")):
            ctx.log(f"Iniciando login SAML em {gateway}:{v['saml_port']}...")
            eap_id, eap_secret = ipsec.saml_authenticate(
                gateway, int(v["saml_port"]), int(v["callback_port"]),
                lambda url: open_url(ctx, url), v.get("ca_file") or ipsec.DEFAULT_CA_FILE,
            )
            ctx.url_file.unlink(missing_ok=True)
            ctx.log("Login SAML concluído. Negociando IKEv2...")
        else:
            eap_id, eap_secret = v["username"], v["password"]
            ctx.log(f"Negociando IKEv2 com {gateway} (EAP, usuário {eap_id})...")
        request = ipsec.build_request(v, ctx.profile, eap_id, eap_secret)
        r = ctx.helper_run(["up"], stdin=json.dumps(request), interactive=True, timeout=90)
        for line in (r.stdout + r.stderr).splitlines():
            if line.strip():
                ctx.log(line.strip())
        if r.returncode == 0:
            ctx.up_marker.touch()
            ctx.log("Túnel IPsec estabelecido.")
            return 0
        ctx.log(f"Falha ao conectar (código {r.returncode}).")
        return 1
    except Exception as exc:
        ctx.log(f"Falha ao conectar: {type(exc).__name__}: {exc}")
        return 1
    finally:
        ctx.url_file.unlink(missing_ok=True)
        ctx.worker_file.unlink(missing_ok=True)


# -- ações ------------------------------------------------------------------------
def do_connect(ctx: Ctx) -> int:
    if ctx.worker_pid():
        print("Conexão já em andamento: conclua o login SAML no navegador.")
        return 0
    state = ctx.real_state()
    if state and state.get("state") == "up":
        ctx.up_marker.touch()
        print("Já conectada.")
        return 0
    errors = ipsec.validate(ctx.values)
    if errors:
        print("Configuração inválida: " + " ".join(errors), file=sys.stderr)
        return 1
    if not Path(ctx.helper).exists():
        print(f"Helper IPsec não instalado ({ctx.helper}). Rode: sudo ./install/install-helpers.sh",
              file=sys.stderr)
        return 1
    ctx.up_marker.unlink(missing_ok=True)
    ctx.log("Iniciando conexão IPsec...")
    log = open(ctx.log_file, "a")
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "_worker", str(ctx.conf_path)],
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
    )
    ctx.worker_file.write_text(str(proc.pid))
    time.sleep(1.5)
    if proc.poll() is not None and proc.returncode != 0:
        print(f"Falha ao iniciar a conexão. Veja o log: {ctx.log_file}", file=sys.stderr)
        return 1
    sso = ipsec.is_true(ctx.values.get("sso", "1"))
    print("Conectando: conclua o login SAML/MFA no navegador." if sso else "Conectando...")
    return 0


def do_disconnect(ctx: Ctx) -> int:
    pid = ctx.worker_pid()
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass
        ctx.worker_file.unlink(missing_ok=True)
        ctx.url_file.unlink(missing_ok=True)
        ctx.log("Tentativa de conexão cancelada.")
    try:
        r = ctx.helper_run(["down", ctx.conn], interactive=True, timeout=60)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if r.returncode != 0:
        print(f"Falha ao encerrar o túnel: {r.stderr.strip()}", file=sys.stderr)
        ctx.log(f"Falha ao desconectar: {r.stderr.strip()}")
        return 1
    ctx.up_marker.unlink(missing_ok=True)
    ctx.log("Desconectada.")
    print("Desconectada")
    return 0


def do_status(ctx: Ctx) -> int:
    if ctx.worker_pid():
        print("CONNECTING")
        return 2
    state = ctx.real_state()
    if state is not None:
        if state.get("state") == "up":
            ctx.up_marker.touch()
            print("CONNECTED")
            return 0
        if state.get("state") == "connecting":
            print("CONNECTING")
            return 2
        ctx.up_marker.unlink(missing_ok=True)
        print("DISCONNECTED")
        return 1
    # Helper indisponível sem senha: usa o último estado conhecido.
    if ctx.up_marker.exists():
        print("CONNECTED")
        return 0
    print("DISCONNECTED")
    return 1


def do_routes(ctx: Ctx) -> int:
    state = ctx.real_state()
    if state and state.get("state") == "up":
        print(f"# Conexão strongSwan: {ctx.conn}  (gateway {state.get('gateway') or '-'})")
        print(f"# IP virtual: {', '.join(state.get('vips') or []) or '-'}")
        print(f"# Redes negociadas: {', '.join(state.get('remote_ts') or []) or '-'}")
    try:
        out = subprocess.run(["ip", "-4", "route", "show", "table", STRONGSWAN_TABLE],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        out = ""
    if not out:
        print(f"(nenhuma rota IPsec na tabela {STRONGSWAN_TABLE} do strongSwan)")
        return 0
    print(f"# Rotas instaladas pelo strongSwan (tabela {STRONGSWAN_TABLE}).")
    print("# IPsec por política não cria interface própria: 'dev' é a interface física.")
    print(out)
    return 0


def main() -> int:
    if len(sys.argv) != 3:
        print(f"Uso: {sys.argv[0]} {{connect|disconnect|status|routes}} <arquivo.conf>", file=sys.stderr)
        return 3
    action, conf = sys.argv[1], Path(sys.argv[2])
    if not conf.is_file():
        print(f"ERRO: conf não encontrado: {conf}", file=sys.stderr)
        return 3
    ctx = Ctx(conf)
    actions = {"connect": do_connect, "disconnect": do_disconnect, "status": do_status,
               "routes": do_routes, "_worker": worker}
    if action not in actions:
        print(f"Ação inválida: {action}", file=sys.stderr)
        return 3
    return actions[action](ctx)


if __name__ == "__main__":
    sys.exit(main())
