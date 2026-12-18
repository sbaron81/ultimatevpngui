"""Ícone da bandeja (AppIndicator3) e menu de acesso rápido."""
from __future__ import annotations

import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

# AppIndicator3 (Ubuntu) ou Ayatana (Debian 12+, Fedora, Mint...): mesma API.
try:
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3
except (ValueError, ImportError):
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3

from .gui import APP_NAME, MainWindow, notify
from .kinds import GENERIC
from .manager import VpnManager
from .plugins import VpnState

APP_ID = "ultimatevpngui"
# Ícones próprios (icons/*.svg): escudo verde com cadeado fechado quando há
# ao menos uma VPN conectada; escudo cinza com cadeado aberto quando não há.
ICONS_DIR = Path(__file__).resolve().parent.parent / "icons"
ICON_CONNECTED = "ultimatevpngui-connected"
ICON_DISCONNECTED = "ultimatevpngui-disconnected"


class TrayApp:
    def __init__(self, manager: VpnManager):
        self.manager = manager
        self.window: MainWindow | None = None

        self.indicator = AppIndicator3.Indicator.new(
            APP_ID, ICON_DISCONNECTED, AppIndicator3.IndicatorCategory.APPLICATION_STATUS
        )
        self.indicator.set_icon_theme_path(str(ICONS_DIR))
        self.indicator.set_icon_full(ICON_DISCONNECTED, "Nenhuma VPN conectada")
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)

        self.menu = Gtk.Menu()
        self.indicator.set_menu(self.menu)

        self.manager.subscribe(lambda: GLib.idle_add(self.rebuild_menu))
        self.rebuild_menu()
        self.manager.start_polling()

    def rebuild_menu(self):
        for child in self.menu.get_children():
            self.menu.remove(child)

        if not self.manager.profiles:
            item = Gtk.MenuItem(label="Nenhum perfil configurado")
            item.set_sensitive(False)
            self.menu.append(item)
        else:
            for profile in self.manager.profiles:
                result = self.manager.get_status(profile)
                connected = result.state == VpnState.CONNECTED
                mark = "✓" if connected else "✗"
                kind = self.manager.summary(profile).kind
                kind_label = profile.type if kind is GENERIC else kind.label
                label = f"{mark} {profile.name} ({kind_label})"
                item = Gtk.MenuItem(label=label)
                item.connect("activate", self.on_toggle_profile, profile)
                self.menu.append(item)

        self.menu.append(Gtk.SeparatorMenuItem())

        mi_open = Gtk.MenuItem(label="Abrir gerenciador")
        mi_open.connect("activate", self.on_open)
        self.menu.append(mi_open)

        mi_reload = Gtk.MenuItem(label="Recarregar perfis")
        mi_reload.connect("activate", self.on_reload)
        self.menu.append(mi_reload)

        self.menu.append(Gtk.SeparatorMenuItem())

        mi_quit = Gtk.MenuItem(label="Sair")
        mi_quit.connect("activate", self.on_quit)
        self.menu.append(mi_quit)

        self.menu.show_all()
        self.update_icon()

    def update_icon(self):
        if self.manager.any_connected():
            self.indicator.set_icon_full(ICON_CONNECTED, f"{APP_NAME}: VPN conectada")
        else:
            self.indicator.set_icon_full(ICON_DISCONNECTED, f"{APP_NAME}: nenhuma VPN conectada")

    def on_toggle_profile(self, _item, profile):
        def worker():
            result = self.manager.get_status(profile)
            if result.state == VpnState.CONNECTED:
                ok, msg = self.manager.disconnect(profile)
            else:
                ok, msg = self.manager.connect(profile)
            notify(APP_NAME, msg)

        threading.Thread(target=worker, daemon=True).start()

    def on_open(self, *_args):
        if self.window is None:
            self.window = MainWindow(self.manager, on_quit=self.on_quit)
            self.window.show_all()
        self.window.present()

    def on_reload(self, *_args):
        self.manager.reload()

    def on_quit(self, *_args):
        self.manager.stop_polling()
        Gtk.main_quit()
