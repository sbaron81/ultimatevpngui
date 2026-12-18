"""Ícone da bandeja e menu de acesso rápido.

Dois modos, escolhidos conforme o ambiente gráfico:

* XApp.StatusIcon (Cinnamon, MATE, Xfce e outros com bandeja X11): clique
  esquerdo abre o gerenciador; clique direito abre o menu.
* AppIndicator / Ayatana (GNOME com a extensão AppIndicator, KDE, Unity...):
  o protocolo não avisa o app sobre cliques no ícone, então qualquer clique
  abre o menu. "Abrir gerenciador" é o primeiro item e também a ação do
  clique do meio.

Para forçar um modo: ULTIMATEVPNGUI_TRAY=xapp ou ULTIMATEVPNGUI_TRAY=appindicator.
"""
from __future__ import annotations

import importlib
import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk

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
ACTIVE_STATES = (VpnState.CONNECTED, VpnState.CONNECTING)


def _load_xapp():
    try:
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp
        return XApp
    except (ValueError, ImportError):
        return None


def _load_appindicator():
    for name in ("AppIndicator3", "AyatanaAppIndicator3"):
        try:
            gi.require_version(name, "0.1")
            return importlib.import_module(f"gi.repository.{name}")
        except (ValueError, ImportError):
            continue
    return None


def _sni_watcher_running() -> bool:
    """Há um host StatusNotifier (GNOME com AppIndicator, KDE...)?"""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        reply = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "NameHasOwner", GLib.Variant("(s)", ("org.kde.StatusNotifierWatcher",)),
            GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 1000, None)
        return reply.unpack()[0]
    except GLib.Error:
        return False


class _XAppIcon:
    """Clique esquerdo/meio: on_activate. Clique direito: menu."""

    def __init__(self, xapp, on_activate):
        self.icon = xapp.StatusIcon()
        self.icon.set_name(APP_ID)
        self.icon.connect("activate", lambda _icon, button, _time: on_activate()
                          if button in (1, 2) else None)

    def set_menu(self, menu: Gtk.Menu, _open_item: Gtk.MenuItem):
        self.icon.set_secondary_menu(menu)

    def set_icon(self, name: str, description: str):
        # A XApp aceita caminho de arquivo no lugar do nome do ícone.
        self.icon.set_icon_name(str(ICONS_DIR / f"{name}.svg"))
        self.icon.set_tooltip_text(description)


class _IndicatorIcon:
    """Qualquer clique abre o menu; clique do meio: "Abrir gerenciador"."""

    def __init__(self, appindicator):
        self.indicator = appindicator.Indicator.new(
            APP_ID, ICON_DISCONNECTED, appindicator.IndicatorCategory.APPLICATION_STATUS)
        self.indicator.set_icon_theme_path(str(ICONS_DIR))
        self.indicator.set_status(appindicator.IndicatorStatus.ACTIVE)

    def set_menu(self, menu: Gtk.Menu, open_item: Gtk.MenuItem):
        self.indicator.set_menu(menu)
        self.indicator.set_secondary_activate_target(open_item)

    def set_icon(self, name: str, description: str):
        self.indicator.set_icon_full(name, description)


def _make_icon(on_activate):
    xapp, indicator = _load_xapp(), None
    choice = os.environ.get("ULTIMATEVPNGUI_TRAY", "").lower()
    if choice != "appindicator" and xapp is not None:
        x11_tray = os.environ.get("XDG_SESSION_TYPE", "x11") == "x11" and not _sni_watcher_running()
        if choice == "xapp" or xapp.StatusIcon.any_monitors() or x11_tray:
            return _XAppIcon(xapp, on_activate)
    indicator = _load_appindicator()
    if indicator is not None:
        return _IndicatorIcon(indicator)
    if xapp is not None:
        return _XAppIcon(xapp, on_activate)
    raise RuntimeError("Instale gir1.2-xapp-1.0 ou gir1.2-ayatanaappindicator3-0.1 "
                       "para o ícone na bandeja.")


class TrayApp:
    def __init__(self, manager: VpnManager, on_quit=None):
        self.manager = manager
        self.window: MainWindow | None = None
        self._quit = on_quit or Gtk.main_quit
        self._quitting = False

        self.icon = _make_icon(self.on_open)
        self.icon.set_icon(ICON_DISCONNECTED, "Nenhuma VPN conectada")
        self.menu = Gtk.Menu()

        self.manager.subscribe(lambda: GLib.idle_add(self.rebuild_menu))
        self.rebuild_menu()
        self.manager.start_polling()

    def rebuild_menu(self):
        for child in self.menu.get_children():
            self.menu.remove(child)

        mi_open = Gtk.MenuItem(label="Abrir gerenciador")
        mi_open.get_child().set_markup("<b>Abrir gerenciador</b>")
        mi_open.connect("activate", self.on_open)
        self.menu.append(mi_open)
        self.menu.append(Gtk.SeparatorMenuItem())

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

        mi_reload = Gtk.MenuItem(label="Recarregar perfis")
        mi_reload.connect("activate", self.on_reload)
        self.menu.append(mi_reload)

        self.menu.append(Gtk.SeparatorMenuItem())

        mi_quit = Gtk.MenuItem(label="Sair")
        mi_quit.connect("activate", self.on_quit)
        self.menu.append(mi_quit)

        self.menu.show_all()
        self.icon.set_menu(self.menu, mi_open)
        self.update_icon()

    def update_icon(self):
        if self.manager.any_connected():
            self.icon.set_icon(ICON_CONNECTED, f"{APP_NAME}: VPN conectada")
        else:
            self.icon.set_icon(ICON_DISCONNECTED, f"{APP_NAME}: nenhuma VPN conectada")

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

    # -- sair --------------------------------------------------------------------
    def on_quit(self, *_args):
        if self._quitting:
            return
        active = [p for p in self.manager.profiles if self.manager.get_status(p).state in ACTIVE_STATES]
        if not active:
            self._finish_quit()
            return
        choice = self._ask_quit(active)
        if choice == "disconnect":
            self._disconnect_then_quit(active)
        elif choice == "keep":
            self._finish_quit()

    def _ask_quit(self, active) -> str:
        parent = self.window if self.window is not None and self.window.get_visible() else None
        names = "\n".join(f"• {p.name}" for p in active)
        dlg = Gtk.MessageDialog(
            transient_for=parent, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Há VPNs conectadas" if len(active) > 1 else "Há uma VPN conectada",
        )
        dlg.format_secondary_text(
            f"{names}\n\nDeseja desconectar antes de sair, ou deixar conectado em "
            "segundo plano? Ao abrir o app de novo, ele mostra as VPNs que "
            "continuaram conectadas.")
        dlg.set_title(APP_NAME)
        dlg.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dlg.add_button("Manter conectadas e sair", 1)
        btn = dlg.add_button("Desconectar e sair", 2)
        btn.get_style_context().add_class("destructive-action")
        dlg.set_default_response(1)
        dlg.set_keep_above(True)
        resp = dlg.run()
        dlg.destroy()
        return {1: "keep", 2: "disconnect"}.get(resp, "cancel")

    def _disconnect_then_quit(self, active):
        self._quitting = True
        if self.window is not None:
            self.window.hide()
        self.icon.set_icon(ICON_CONNECTED, f"{APP_NAME}: desconectando…")

        def worker():
            failures = []
            for profile in active:
                ok, msg = self.manager.disconnect(profile)
                if not ok:
                    failures.append(f"{profile.name}: {msg}")
            if failures:
                notify(APP_NAME, "Não foi possível desconectar:\n" + "\n".join(failures))
            GLib.idle_add(self._finish_quit)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_quit(self):
        self._quitting = True
        self.manager.stop_polling()
        self._quit()
        return False
