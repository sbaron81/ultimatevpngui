"""Ponto de entrada da aplicação."""
from __future__ import annotations

import signal

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
from gi.repository import Gtk, Notify

from .gui import APP_NAME
from .manager import VpnManager
from .tray import TrayApp


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        Notify.init(APP_NAME)
    except Exception:
        pass

    manager = VpnManager()
    tray = TrayApp(manager)  # mantém referência viva enquanto o loop roda
    Gtk.main()


if __name__ == "__main__":
    main()
