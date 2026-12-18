"""Ponto de entrada da aplicação.

Roda como uma Gtk.Application de instância única: abrir o app de novo (pelo
menu de aplicativos, por exemplo) não cria outro ícone na bandeja, só traz a
janela do gerenciador da instância que já está rodando.

  ultimatevpngui.py           abre o gerenciador (e o ícone na bandeja)
  ultimatevpngui.py --tray    só o ícone na bandeja (usado no autostart)
"""
from __future__ import annotations

import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
from gi.repository import Gio, GLib, Gtk, Notify

from .gui import APP_NAME
from .manager import VpnManager
from .tray import TrayApp

APPLICATION_ID = "io.github.sbaron81.UltimateVPNGUI"


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APPLICATION_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.tray: TrayApp | None = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        try:
            Notify.init(APP_NAME)
        except Exception:
            pass
        # Sem janela aberta o app continua vivo, só com o ícone na bandeja.
        self.hold()
        self.tray = TrayApp(VpnManager(), on_quit=self.quit)

    def do_command_line(self, command_line):
        # Roda na instância principal, também quando o app é aberto de novo.
        if "--tray" not in command_line.get_arguments()[1:]:
            self.tray.on_open()
        return 0


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    # Nome usado pelo ambiente gráfico para ligar a janela ao atalho do menu
    # (StartupWMClass / app_id no Wayland).
    GLib.set_prgname(APPLICATION_ID)
    GLib.set_application_name(APP_NAME)
    sys.exit(Application().run(sys.argv))


if __name__ == "__main__":
    main()
