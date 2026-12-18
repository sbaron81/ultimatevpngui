"""Janela principal em GTK3: menu, barra de ferramentas, lista de VPNs
agrupada por tipo e painel inferior com detalhes, logs, rotas e
conectividade."""
from __future__ import annotations

import math
import threading
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Notify", "0.7")
import cairo
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Notify

from . import kinds, sysinfo
from .dialogs import ProfileDialog, RawProfileDialog, kind_icon, pick_icon
from .dialogs_ipsec import RESPONSE_SWITCH_SSL, IpsecProfileDialog
from .kinds import Summary, VpnKind
from .manager import ConnectionInfo, VpnManager
from .plugins import VpnState
from .profiles import Profile

APP_NAME = "UltimateVPNGUI"
APP_VERSION = "2.0"

STATE_LABELS = {
    VpnState.CONNECTED: "Conectada",
    VpnState.CONNECTING: "Conectando…",
    VpnState.DISCONNECTED: "Desconectada",
    VpnState.ERROR: "Erro",
}

STATE_COLORS = {
    VpnState.CONNECTED: "#2e7d32",
    VpnState.CONNECTING: "#ef8f00",
    VpnState.DISCONNECTED: "#c62828",
    VpnState.ERROR: "#8e24aa",
}

STATE_CSS = {
    VpnState.CONNECTED: "status-connected",
    VpnState.CONNECTING: "status-connecting",
    VpnState.DISCONNECTED: "status-disconnected",
    VpnState.ERROR: "status-error",
}

# Colunas do Gtk.TreeStore da lista de VPNs
(COL_ICON, COL_STATUS, COL_NAME, COL_TYPE, COL_GATEWAY, COL_USER,
 COL_PROFILE, COL_KIND) = range(8)

# Colunas do Gtk.ListStore da aba de conectividade
CONN_COL_IP, CONN_COL_RESULT, CONN_COL_COLOR = range(3)

TICK_SECONDS = 2

TAB_LOGS, TAB_ROUTES, TAB_CONNECTIVITY = range(3)

CSS = b"""
.vpn-toolbar { border-bottom: 1px solid alpha(currentColor, 0.15); }
.vpn-toolbar toolbutton > button { padding: 4px 8px; }
.vpn-list { font-size: 10.5pt; }
.detail-title { font-size: 14pt; font-weight: bold; }
.status-pill { border-radius: 10px; padding: 2px 10px; color: #ffffff; font-weight: bold; font-size: 9pt; }
.status-connected { background-color: #2e7d32; }
.status-connecting { background-color: #ef8f00; }
.status-disconnected { background-color: #9e9e9e; }
.status-error { background-color: #8e24aa; }
.info-key { opacity: 0.65; }
.dialog-header { padding: 14px 16px; }
.form-section { margin-top: 6px; }
.fc-label { font-weight: bold; }
.form-note { padding: 8px 10px; border-radius: 6px; background-color: alpha(#1e88e5, 0.10); }
.vpn-statusbar { padding: 3px 10px; border-top: 1px solid alpha(currentColor, 0.15); }
"""


def notify(title: str, message: str) -> None:
    try:
        Notify.Notification.new(title, message).show()
    except Exception:
        pass


def _install_css() -> None:
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


_STATUS_PIXBUFS: dict[VpnState, GdkPixbuf.Pixbuf] = {}


def status_pixbuf(state: VpnState, size: int = 16) -> GdkPixbuf.Pixbuf:
    """Bolinha colorida com o estado (independe do tema de ícones)."""
    if state in _STATUS_PIXBUFS:
        return _STATUS_PIXBUFS[state]
    color = Gdk.RGBA()
    color.parse(STATE_COLORS.get(state, "#757575"))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    c = size / 2
    cr.arc(c, c, c - 2, 0, 2 * math.pi)
    cr.set_source_rgba(color.red, color.green, color.blue, 1)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.9)
    cr.set_line_width(1.5)
    cr.stroke()
    if state == VpnState.CONNECTED:  # "check" branco
        cr.set_source_rgba(1, 1, 1, 1)
        cr.set_line_width(1.8)
        cr.move_to(c - 3.5, c + 0.2)
        cr.line_to(c - 1, c + 2.8)
        cr.line_to(c + 3.8, c - 2.6)
        cr.stroke()
    pixbuf = Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)
    _STATUS_PIXBUFS[state] = pixbuf
    return pixbuf


def _theme_pixbuf(icon_name: str, size: int = 16) -> Optional[GdkPixbuf.Pixbuf]:
    try:
        return Gtk.IconTheme.get_default().load_icon(icon_name, size, Gtk.IconLookupFlags.FORCE_SIZE)
    except Exception:
        return None


def _esc(text: str) -> str:
    return GLib.markup_escape_text(text or "")


class MainWindow(Gtk.Window):
    def __init__(self, manager: VpnManager, on_quit: Optional[Callable[[], None]] = None):
        super().__init__(title=APP_NAME)
        self.manager = manager
        self.on_quit = on_quit
        self._info_inflight = False
        self._summaries: dict[str, Summary] = {}
        self._collapsed: set[str] = set()
        self._filter = ""
        self._selection_actions: list[Gtk.Widget] = []

        _install_css()
        self.set_default_size(1000, 660)
        self.set_icon_name(pick_icon("network-vpn", "network-wired"))

        self.accel = Gtk.AccelGroup()
        self.add_accel_group(self.accel)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)
        root.pack_start(self._build_menubar(), False, False, 0)
        root.pack_start(self._build_toolbar(), False, False, 0)
        root.pack_start(self._build_searchbar(), False, False, 0)

        self.paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        root.pack_start(self.paned, True, True, 0)
        self.paned.pack1(self._build_list(), resize=True, shrink=False)
        self.detail = self._build_detail()
        self.paned.pack2(self.detail, resize=False, shrink=False)
        self.paned.set_position(330)

        self.lbl_statusbar = Gtk.Label(xalign=0)
        self.lbl_statusbar.get_style_context().add_class("vpn-statusbar")
        self.lbl_statusbar.get_style_context().add_class("dim-label")
        root.pack_start(self.lbl_statusbar, False, False, 0)

        self.connect("delete-event", self.on_delete_event)
        self.connect("key-press-event", self.on_key_press)
        self.manager.subscribe(lambda: GLib.idle_add(self._on_manager_update))
        GLib.timeout_add_seconds(TICK_SECONDS, self._on_tick)
        self._known_names = self._profile_names()
        self.populate()

    # ======================================================================
    # Construção
    # ======================================================================
    def _menu_item(self, menu: Gtk.Menu, label: str, callback, accel: str = "",
                   needs_selection: bool = False) -> Gtk.MenuItem:
        item = Gtk.MenuItem.new_with_mnemonic(label)
        item.connect("activate", lambda *_a: callback(None))
        if accel:
            key, mods = Gtk.accelerator_parse(accel)
            item.add_accelerator("activate", self.accel, key, mods, Gtk.AccelFlags.VISIBLE)
        if needs_selection:
            self._selection_actions.append(item)
        menu.append(item)
        return item

    def _new_vpn_menu(self) -> Gtk.Menu:
        menu = Gtk.Menu()
        for kind in kinds.KINDS:
            item = Gtk.MenuItem()
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.pack_start(Gtk.Image.new_from_icon_name(kind_icon(kind), Gtk.IconSize.MENU), False, False, 0)
            box.pack_start(Gtk.Label(label=kind.label, xalign=0), True, True, 0)
            item.add(box)
            item.set_tooltip_text(kind.description)
            item.connect("activate", lambda _i, k=kind: self.on_new_profile(k))
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        raw = Gtk.MenuItem(label="Outro plugin (editor de texto)…")
        raw.connect("activate", lambda _i: self.on_new_raw_profile())
        menu.append(raw)
        menu.show_all()
        return menu

    def _build_menubar(self) -> Gtk.MenuBar:
        bar = Gtk.MenuBar()

        file_menu = Gtk.Menu()
        new_item = Gtk.MenuItem.new_with_mnemonic("_Nova VPN")
        new_item.set_submenu(self._new_vpn_menu())
        file_menu.append(new_item)
        self._menu_item(file_menu, "_Recarregar perfis", lambda _b: self.reload(), "F5")
        file_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(file_menu, "_Fechar janela", lambda _b: self.hide(), "<Control>w")
        self._menu_item(file_menu, "_Sair", self.on_quit_clicked, "<Control>q")
        top = Gtk.MenuItem.new_with_mnemonic("_Arquivo")
        top.set_submenu(file_menu)
        bar.append(top)

        vpn_menu = Gtk.Menu()
        self._menu_item(vpn_menu, "_Conectar", self.on_connect, needs_selection=True)
        self._menu_item(vpn_menu, "_Desconectar", self.on_disconnect, needs_selection=True)
        vpn_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(vpn_menu, "_Editar…", self.on_edit, "<Control>e", needs_selection=True)
        self._menu_item(vpn_menu, "C_opiar…", self.on_copy, "<Control>d", needs_selection=True)
        self._menu_item(vpn_menu, "E_xcluir", self.on_delete, needs_selection=True)
        vpn_menu.append(Gtk.SeparatorMenuItem())
        self._menu_item(vpn_menu, "Desconectar _todas", self.on_disconnect_all)
        top = Gtk.MenuItem.new_with_mnemonic("_VPN")
        top.set_submenu(vpn_menu)
        bar.append(top)

        help_menu = Gtk.Menu()
        self._menu_item(help_menu, "_Sobre", self.on_about)
        top = Gtk.MenuItem.new_with_mnemonic("Aj_uda")
        top.set_submenu(help_menu)
        bar.append(top)
        return bar

    def _tool_button(self, toolbar, label, icons, tooltip, callback, needs_selection=False):
        img = Gtk.Image.new_from_icon_name(pick_icon(*icons), Gtk.IconSize.LARGE_TOOLBAR)
        btn = Gtk.ToolButton(icon_widget=img, label=label)
        btn.set_tooltip_text(tooltip)
        btn.set_is_important(True)
        btn.connect("clicked", callback)
        toolbar.insert(btn, -1)
        if needs_selection:
            self._selection_actions.append(btn)
        return btn

    def _build_toolbar(self) -> Gtk.Toolbar:
        tb = Gtk.Toolbar()
        tb.set_style(Gtk.ToolbarStyle.BOTH)
        tb.set_icon_size(Gtk.IconSize.LARGE_TOOLBAR)
        tb.get_style_context().add_class("vpn-toolbar")

        self.tb_connect = self._tool_button(
            tb, "Conectar", ("network-connect", "network-vpn", "media-playback-start"),
            "Conectar a VPN selecionada", self.on_connect, True)
        self.tb_disconnect = self._tool_button(
            tb, "Desconectar", ("network-disconnect", "network-offline", "media-playback-stop"),
            "Desconectar a VPN selecionada", self.on_disconnect, True)
        tb.insert(Gtk.SeparatorToolItem(), -1)

        self.tb_add = self._tool_button(
            tb, "Adicionar ▾", ("list-add",), "Cadastrar uma nova VPN", self._on_add_clicked)
        self._add_menu = self._new_vpn_menu()
        self._tool_button(tb, "Editar", ("document-edit", "document-properties", "accessories-text-editor"),
                          "Editar a VPN selecionada", self.on_edit, True)
        self._tool_button(tb, "Copiar", ("edit-copy",), "Duplicar a VPN selecionada", self.on_copy, True)
        self._tool_button(tb, "Buscar", ("edit-find", "system-search"), "Filtrar a lista (Ctrl+F)",
                          lambda _b: self.toggle_search())
        tb.insert(Gtk.SeparatorToolItem(), -1)

        self._tool_button(tb, "Excluir", ("edit-delete", "user-trash"), "Excluir a VPN selecionada",
                          self.on_delete, True)
        img = Gtk.Image.new_from_icon_name(
            pick_icon("utilities-log-viewer", "text-x-log", "text-x-generic"), Gtk.IconSize.LARGE_TOOLBAR)
        self.tb_logs = Gtk.ToggleToolButton(icon_widget=img, label="Logs")
        self.tb_logs.set_is_important(True)
        self.tb_logs.set_active(True)
        self.tb_logs.set_tooltip_text("Mostrar/ocultar o painel de detalhes e logs")
        self.tb_logs.connect("toggled", self._on_logs_toggled)
        tb.insert(self.tb_logs, -1)
        tb.insert(Gtk.SeparatorToolItem(), -1)

        self._tool_button(tb, "Sobre", ("help-about",), "Sobre o UltimateVPNGUI", self.on_about)
        return tb

    def _build_searchbar(self) -> Gtk.SearchBar:
        self.search_bar = Gtk.SearchBar()
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Buscar por nome, gateway, usuário ou tipo…")
        self.search_entry.set_width_chars(45)
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_bar.add(self.search_entry)
        self.search_bar.connect_entry(self.search_entry)
        self.search_bar.set_show_close_button(True)
        return self.search_bar

    def _build_list(self) -> Gtk.Widget:
        # ícone, status (markup), nome, tipo, gateway, usuário, perfil, kind id
        self.store = Gtk.TreeStore(GdkPixbuf.Pixbuf, str, str, str, str, str,
                                   GObject.TYPE_PYOBJECT, str)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.get_style_context().add_class("vpn-list")
        self.tree.set_enable_search(False)
        self.tree.set_enable_tree_lines(False)
        self.tree.set_tooltip_column(-1)

        col = Gtk.TreeViewColumn("Status")
        pix = Gtk.CellRendererPixbuf()
        pix.set_padding(2, 3)
        col.pack_start(pix, False)
        col.add_attribute(pix, "pixbuf", COL_ICON)
        txt = Gtk.CellRendererText()
        col.pack_start(txt, True)
        col.add_attribute(txt, "markup", COL_STATUS)
        col.set_min_width(190)
        col.set_resizable(True)
        self.tree.append_column(col)

        for title, idx, expand, width in (
            ("Nome", COL_NAME, True, 180),
            ("Tipo", COL_TYPE, False, 150),
            ("Gateway", COL_GATEWAY, True, 170),
            ("Usuário", COL_USER, False, 120),
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
            c = Gtk.TreeViewColumn(title, renderer, text=idx)
            c.set_resizable(True)
            c.set_expand(expand)
            c.set_min_width(width)
            self.tree.append_column(c)

        self.selection = self.tree.get_selection()
        self.selection.connect("changed", self.on_selection_changed)
        self.tree.connect("row-activated", self.on_row_activated)
        self.tree.connect("button-press-event", self.on_tree_button_press)
        self.tree.connect("row-collapsed", self._on_row_collapsed)
        self.tree.connect("row-expanded", self._on_row_expanded)

        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.tree)

        # Estado vazio
        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        empty.set_valign(Gtk.Align.CENTER)
        empty.pack_start(Gtk.Image.new_from_icon_name(
            pick_icon("network-vpn", "network-wired"), Gtk.IconSize.DIALOG), False, False, 0)
        lbl = Gtk.Label()
        lbl.set_markup("<span size='large'><b>Nenhuma VPN cadastrada</b></span>\n"
                       "Use <b>Adicionar</b> para cadastrar OpenVPN ou FortiClient.")
        lbl.set_justify(Gtk.Justification.CENTER)
        empty.pack_start(lbl, False, False, 0)
        btn = Gtk.Button(label="Adicionar VPN…")
        btn.set_halign(Gtk.Align.CENTER)
        btn.get_style_context().add_class("suggested-action")
        btn.connect("clicked", lambda b: self._add_menu.popup_at_widget(
            b, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None))
        empty.pack_start(btn, False, False, 0)

        self.list_stack = Gtk.Stack()
        self.list_stack.add_named(scroller, "list")
        self.list_stack.add_named(empty, "empty")
        frame = Gtk.Box()
        frame.set_border_width(6)
        frame.pack_start(self.list_stack, True, True, 0)
        return frame

    def _build_detail(self) -> Gtk.Widget:
        detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        detail.set_border_width(8)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.img_kind = Gtk.Image.new_from_icon_name(pick_icon("network-vpn", "network-wired"),
                                                     Gtk.IconSize.DND)
        head.pack_start(self.img_kind, False, False, 0)
        self.lbl_title = Gtk.Label(label="Selecione uma VPN", xalign=0)
        self.lbl_title.get_style_context().add_class("detail-title")
        head.pack_start(self.lbl_title, False, False, 0)
        self.lbl_status = Gtk.Label()
        self.lbl_status.get_style_context().add_class("status-pill")
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.lbl_status.set_no_show_all(True)
        head.pack_start(self.lbl_status, False, False, 0)
        self.lbl_kind = Gtk.Label(xalign=1)
        self.lbl_kind.get_style_context().add_class("dim-label")
        head.pack_end(self.lbl_kind, False, False, 0)
        detail.pack_start(head, False, False, 0)

        grid = Gtk.Grid(column_spacing=14, row_spacing=4)
        self.info_labels: dict[str, Gtk.Label] = {}
        fields = (("gateway", "Gateway"), ("user", "Usuário"), ("started", "Iniciada em"),
                  ("uptime", "Tempo ativo"), ("iface", "Interface"), ("traffic", "Tráfego ↓/↑"))
        for i, (key, label) in enumerate(fields):
            k = Gtk.Label(label=label, xalign=1)
            k.get_style_context().add_class("info-key")
            v = Gtk.Label(label="-", xalign=0)
            v.set_selectable(True)
            v.set_hexpand(True)
            row, col = divmod(i, 3)
            grid.attach(k, col * 2, row, 1, 1)
            grid.attach(v, col * 2 + 1, row, 1, 1)
            self.info_labels[key] = v
        detail.pack_start(grid, False, False, 0)

        self.notebook = Gtk.Notebook()
        self.notebook.connect("switch-page", self.on_tab_switched)
        detail.pack_start(self.notebook, True, True, 0)
        self.text_logs = self._build_log_tab()
        self.text_routes, self.btn_refresh_routes = self._build_routes_tab()
        self.store_connectivity, self.btn_test_connectivity = self._build_connectivity_tab()
        self._selection_actions += [self.btn_refresh_routes, self.btn_test_connectivity]
        detail.set_size_request(-1, 240)
        return detail

    @staticmethod
    def _tab_label(text: str, icon: str) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
        box.pack_start(Gtk.Label(label=text), False, False, 0)
        box.show_all()
        return box

    @staticmethod
    def _readonly_text() -> tuple[Gtk.TextView, Gtk.ScrolledWindow]:
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_left_margin(6)
        view.set_top_margin(4)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(view)
        return view, scroller

    @staticmethod
    def _small_button(label: str, icon: str) -> Gtk.Button:
        btn = Gtk.Button(label=label)
        btn.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        btn.set_always_show_image(True)
        return btn

    def _build_log_tab(self) -> Gtk.TextView:
        view, scroller = self._readonly_text()
        self.notebook.append_page(scroller, self._tab_label("Logs", pick_icon("text-x-generic", "document")))
        return view

    def _build_routes_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(6)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label="Rotas relacionadas a esta VPN, reportadas pelo plugin", xalign=0)
        lbl.get_style_context().add_class("dim-label")
        hdr.pack_start(lbl, True, True, 0)
        btn = self._small_button("Atualizar", "view-refresh-symbolic")
        btn.connect("clicked", self.on_refresh_routes)
        hdr.pack_start(btn, False, False, 0)
        box.pack_start(hdr, False, False, 0)
        view, scroller = self._readonly_text()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        box.pack_start(scroller, True, True, 0)
        self.notebook.append_page(box, self._tab_label("Rotas", pick_icon("network-workgroup", "network-wired")))
        return view, btn

    def _build_connectivity_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(6)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label="Ping nos IPs de teste definidos no perfil", xalign=0)
        lbl.get_style_context().add_class("dim-label")
        hdr.pack_start(lbl, True, True, 0)
        btn = self._small_button("Testar agora", "network-transmit-receive-symbolic")
        btn.connect("clicked", self.on_test_connectivity)
        hdr.pack_start(btn, False, False, 0)
        box.pack_start(hdr, False, False, 0)

        store = Gtk.ListStore(str, str, str)  # ip, resultado, cor
        tree = Gtk.TreeView(model=store)
        tree.append_column(Gtk.TreeViewColumn("IP", Gtk.CellRendererText(), text=CONN_COL_IP))
        tree.append_column(Gtk.TreeViewColumn(
            "Resultado", Gtk.CellRendererText(), text=CONN_COL_RESULT, foreground=CONN_COL_COLOR))
        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(tree)
        box.pack_start(scroller, True, True, 0)
        self.notebook.append_page(box, self._tab_label(
            "Conectividade", pick_icon("network-transmit-receive", "network-wired")))
        return store, btn

    # ======================================================================
    # Lista
    # ======================================================================
    def selected_profile(self) -> Optional[Profile]:
        model, it = self.selection.get_selected()
        if it is None:
            return None
        return model[it][COL_PROFILE]

    def _profile_names(self) -> tuple[str, ...]:
        return tuple(sorted(p.name for p in self.manager.profiles))

    def _matches(self, profile: Profile, summary: Summary) -> bool:
        if not self._filter:
            return True
        hay = " ".join((profile.name, summary.gateway, summary.user, summary.kind.label, profile.type)).lower()
        return all(tok in hay for tok in self._filter.lower().split())

    def _status_markup(self, state: VpnState) -> str:
        color = STATE_COLORS.get(state, "#757575")
        return f"<span foreground='{color}'>{STATE_LABELS.get(state, '?')}</span>"

    def _group_markup(self, kind: VpnKind, profiles: list[Profile]) -> str:
        connected = sum(1 for p in profiles if self.manager.get_status(p).state == VpnState.CONNECTED)
        extra = f" · {connected} conectada{'s' if connected != 1 else ''}" if connected else ""
        return f"<b>{_esc(kind.label)}</b> <small>({len(profiles)}{extra})</small>"

    def populate(self):
        current = self.selected_profile()
        selected_name = current.name if current else None

        self._summaries = {p.name: self.manager.summary(p) for p in self.manager.profiles}
        groups: dict[str, list[Profile]] = {k.id: [] for k in kinds.ALL_KINDS}
        for p in self.manager.profiles:
            s = self._summaries[p.name]
            if self._matches(p, s):
                groups[s.kind.id].append(p)

        self.selection.handler_block_by_func(self.on_selection_changed)
        self.store.clear()
        select_iter = None
        for kind in kinds.ALL_KINDS:
            items = sorted(groups[kind.id], key=lambda p: p.name.lower())
            if not items:
                continue
            parent = self.store.append(None, [
                _theme_pixbuf(kind_icon(kind)), self._group_markup(kind, items),
                "", "", "", "", None, kind.id,
            ])
            for p in items:
                s = self._summaries[p.name]
                state = self.manager.get_status(p).state
                it = self.store.append(parent, [
                    status_pixbuf(state), self._status_markup(state), p.name,
                    s.kind.label if s.kind is not kinds.GENERIC else p.type,
                    s.gateway, s.user, p, kind.id,
                ])
                if p.name == selected_name or (select_iter is None and selected_name is None):
                    select_iter = it
            path = self.store.get_path(parent)
            if kind.id not in self._collapsed or self._filter:
                self.tree.expand_row(path, False)
        self.selection.handler_unblock_by_func(self.on_selection_changed)

        has_profiles = bool(self.manager.profiles)
        self.list_stack.set_visible_child_name("list" if has_profiles else "empty")
        if select_iter is not None:
            self.selection.select_iter(select_iter)
            self.tree.scroll_to_cell(self.store.get_path(select_iter), None, False, 0, 0)
        self.on_selection_changed(self.selection)
        self._update_statusbar()

    def _iter_profile_rows(self):
        it = self.store.get_iter_first()
        while it is not None:
            child = self.store.iter_children(it)
            children = []
            while child is not None:
                children.append(child)
                child = self.store.iter_next(child)
            yield it, children
            it = self.store.iter_next(it)

    def refresh_rows(self):
        for parent, children in self._iter_profile_rows():
            profiles = []
            for child in children:
                p: Profile = self.store[child][COL_PROFILE]
                profiles.append(p)
                state = self.manager.get_status(p).state
                self.store[child][COL_ICON] = status_pixbuf(state)
                self.store[child][COL_STATUS] = self._status_markup(state)
            kind = kinds.KINDS_BY_ID[self.store[parent][COL_KIND]]
            self.store[parent][COL_STATUS] = self._group_markup(kind, profiles)
        selected = self.selected_profile()
        if selected is not None:
            self.update_status_panel(selected)
        self._update_statusbar()
        return False

    def _on_manager_update(self):
        # reload() troca a lista de perfis; o polling só muda status.
        names = self._profile_names()
        if names != self._known_names:
            self._known_names = names
            self.populate()
        else:
            self.refresh_rows()
        return False

    def _update_statusbar(self):
        total = len(self.manager.profiles)
        connected = sum(1 for p in self.manager.profiles
                        if self.manager.get_status(p).state == VpnState.CONNECTED)
        connecting = sum(1 for p in self.manager.profiles
                         if self.manager.get_status(p).state == VpnState.CONNECTING)
        parts = [f"{total} VPN{'s' if total != 1 else ''}", f"{connected} conectada{'s' if connected != 1 else ''}"]
        if connecting:
            parts.append(f"{connecting} conectando")
        if self._filter:
            parts.append(f"filtro: “{self._filter}”")
        self.lbl_statusbar.set_text("   ·   ".join(parts))

    def reload(self):
        self.manager.reload()
        self._known_names = self._profile_names()
        self.populate()

    def _on_row_collapsed(self, _tree, it, _path):
        if not self._filter:
            self._collapsed.add(self.store[it][COL_KIND])

    def _on_row_expanded(self, _tree, it, _path):
        self._collapsed.discard(self.store[it][COL_KIND])

    # -- busca --------------------------------------------------------------
    def toggle_search(self):
        active = not self.search_bar.get_search_mode()
        self.search_bar.set_search_mode(active)
        if active:
            self.search_entry.grab_focus()

    def _on_search_changed(self, entry):
        self._filter = entry.get_text().strip()
        self.populate()

    def on_key_press(self, _widget, event):
        if event.state & Gdk.ModifierType.CONTROL_MASK and event.keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.toggle_search()
            return True
        if event.keyval == Gdk.KEY_Delete and self.tree.has_focus():
            self.on_delete(None)
            return True
        return False

    # ======================================================================
    # Painel de detalhes
    # ======================================================================
    def set_actions_sensitive(self, enabled: bool) -> None:
        for w in self._selection_actions:
            w.set_sensitive(enabled)

    def update_status_panel(self, profile: Profile) -> None:
        result = self.manager.get_status(profile)
        summary = self._summaries.get(profile.name) or self.manager.summary(profile)
        self.lbl_title.set_text(profile.name)
        self.lbl_kind.set_text(f"{summary.kind.label}  ·  plugin {profile.type}")
        self.img_kind.set_from_icon_name(kind_icon(summary.kind), Gtk.IconSize.DND)
        ctx = self.lbl_status.get_style_context()
        for cls in STATE_CSS.values():
            ctx.remove_class(cls)
        ctx.add_class(STATE_CSS.get(result.state, "status-disconnected"))
        self.lbl_status.set_text(STATE_LABELS.get(result.state, "?"))
        self.lbl_status.show()
        self.info_labels["gateway"].set_text(summary.gateway or "-")
        self.info_labels["user"].set_text(summary.user or "-")

        connected = result.state == VpnState.CONNECTED
        self.tb_connect.set_sensitive(not connected and result.state != VpnState.CONNECTING)
        self.tb_disconnect.set_sensitive(connected or result.state == VpnState.CONNECTING)

    def clear_detail_panel(self) -> None:
        self.lbl_title.set_text("Selecione uma VPN")
        self.lbl_kind.set_text("")
        self.lbl_status.hide()
        for lbl in self.info_labels.values():
            lbl.set_text("-")
        self.text_logs.get_buffer().set_text("")
        self.text_routes.get_buffer().set_text("")
        self.store_connectivity.clear()
        self.set_actions_sensitive(False)

    def on_selection_changed(self, _selection):
        profile = self.selected_profile()
        if profile is None:
            self.clear_detail_panel()
            return
        self.set_actions_sensitive(True)
        self.update_status_panel(profile)
        self.refresh_logs_tab(profile)
        if self.notebook.get_current_page() == TAB_ROUTES:
            self.refresh_routes_tab(profile)
        else:
            self.text_routes.get_buffer().set_text("")
        self.update_connection_info(profile)
        self.store_connectivity.clear()

    def on_row_activated(self, tree, path, _column):
        profile = self.store[path][COL_PROFILE]
        if profile is None:
            if tree.row_expanded(path):
                tree.collapse_row(path)
            else:
                tree.expand_row(path, False)
            return
        state = self.manager.get_status(profile).state
        if state in (VpnState.CONNECTED, VpnState.CONNECTING):
            self.on_disconnect(None)
        else:
            self.on_connect(None)

    def on_tree_button_press(self, tree, event):
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 3:
            return False
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if hit is None:
            return False
        path = hit[0]
        self.selection.select_path(path)
        profile = self.store[path][COL_PROFILE]
        if profile is None:
            return True
        state = self.manager.get_status(profile).state
        menu = Gtk.Menu()
        for label, cb, sensitive in (
            ("Conectar", self.on_connect, state not in (VpnState.CONNECTED, VpnState.CONNECTING)),
            ("Desconectar", self.on_disconnect, state in (VpnState.CONNECTED, VpnState.CONNECTING)),
            (None, None, True),
            ("Editar…", self.on_edit, True),
            ("Copiar…", self.on_copy, True),
            ("Excluir", self.on_delete, True),
        ):
            if label is None:
                menu.append(Gtk.SeparatorMenuItem())
                continue
            item = Gtk.MenuItem(label=label)
            item.set_sensitive(sensitive)
            item.connect("activate", lambda _i, f=cb: f(None))
            menu.append(item)
        menu.show_all()
        menu.attach_to_widget(tree, None)
        menu.popup_at_pointer(event)
        return True

    def on_tab_switched(self, _notebook, _page, page_num):
        profile = self.selected_profile()
        if profile is not None and page_num == TAB_ROUTES:
            self.refresh_routes_tab(profile)

    def _on_logs_toggled(self, btn):
        if btn.get_active():
            self.detail.show()
            self.notebook.set_current_page(TAB_LOGS)
        else:
            self.detail.hide()

    # -- tick periódico (log + info da conexão) --------------------------
    def _on_tick(self) -> bool:
        if self.get_visible() and self.detail.get_visible():
            profile = self.selected_profile()
            if profile is not None:
                self.refresh_logs_tab(profile)
                self.update_connection_info(profile)
        return True

    # -- aba de logs --------------------------------------------------------
    def refresh_logs_tab(self, profile: Profile) -> None:
        text = self.manager.read_log_tail(profile, lines=500)
        buf = self.text_logs.get_buffer()
        current = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        if current == text:
            return
        was_at_end = self._is_scrolled_to_end(self.text_logs)
        buf.set_text(text)
        if was_at_end:
            GLib.idle_add(self._scroll_to_end, self.text_logs)

    @staticmethod
    def _is_scrolled_to_end(text_view: Gtk.TextView) -> bool:
        adj = text_view.get_vadjustment()
        if adj is None:
            return True
        return adj.get_value() >= adj.get_upper() - adj.get_page_size() - 4

    @staticmethod
    def _scroll_to_end(text_view: Gtk.TextView):
        buf = text_view.get_buffer()
        text_view.scroll_to_iter(buf.get_end_iter(), 0.0, False, 0, 0)
        return False

    # -- aba de rotas -------------------------------------------------------
    def refresh_routes_tab(self, profile: Profile) -> None:
        self.text_routes.get_buffer().set_text("Consultando rotas…")

        def worker():
            _ok, text = self.manager.routes(profile)
            GLib.idle_add(self._apply_routes_text, profile, text)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_routes_text(self, profile: Profile, text: str) -> None:
        if self.selected_profile() is profile:
            self.text_routes.get_buffer().set_text(text)

    def on_refresh_routes(self, _btn):
        profile = self.selected_profile()
        if profile is not None:
            self.refresh_routes_tab(profile)

    # -- aba de conectividade -----------------------------------------------
    def on_test_connectivity(self, _btn):
        profile = self.selected_profile()
        if profile is None:
            return
        self.store_connectivity.clear()
        ips = self.manager.test_ips(profile)
        if not ips:
            self.store_connectivity.append([
                "-", "Nenhum IP configurado (preencha 'IPs de teste' no cadastro da VPN)",
                STATE_COLORS[VpnState.ERROR],
            ])
            return
        for ip in ips:
            self.store_connectivity.append([ip, "Testando…", STATE_COLORS[VpnState.CONNECTING]])

        def worker():
            results = self.manager.test_connectivity(profile)
            GLib.idle_add(self._apply_connectivity_results, profile, results)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connectivity_results(self, profile: Profile, results) -> None:
        if self.selected_profile() is not profile:
            return
        for row, result in zip(self.store_connectivity, results):
            row[CONN_COL_RESULT] = result.detail
            row[CONN_COL_COLOR] = STATE_COLORS[VpnState.CONNECTED] if result.ok else STATE_COLORS[VpnState.DISCONNECTED]

    # -- informações da conexão (início, interface, tráfego) --------------
    def update_connection_info(self, profile: Profile) -> None:
        if self._info_inflight:
            return
        self._info_inflight = True

        def worker():
            info = self.manager.connection_info(profile)
            GLib.idle_add(self._apply_connection_info, profile, info)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_info(self, profile: Profile, info: ConnectionInfo) -> None:
        self._info_inflight = False
        if self.selected_profile() is not profile:
            return
        if info.started_at is not None:
            when, uptime = sysinfo.format_started(info.started_at)
        else:
            when, uptime = "-", "-"
        self.info_labels["started"].set_text(when)
        self.info_labels["uptime"].set_text(uptime)
        self.info_labels["iface"].set_text(info.interface or "-")
        if info.rx_bytes is not None or info.tx_bytes is not None:
            traffic = f"↓ {sysinfo.format_bytes(info.rx_bytes)}  /  ↑ {sysinfo.format_bytes(info.tx_bytes)}"
        else:
            traffic = "-"
        self.info_labels["traffic"].set_text(traffic)

    # ======================================================================
    # Ações
    # ======================================================================
    def _run_in_background(self, fn, profile: Profile):
        def worker():
            _ok, msg = fn(profile)
            GLib.idle_add(self.refresh_rows)
            notify(f"{APP_NAME} — {profile.name}", msg)

        threading.Thread(target=worker, daemon=True).start()

    def on_connect(self, _btn):
        profile = self.selected_profile()
        if profile is not None:
            self._run_in_background(self.manager.connect, profile)

    def on_disconnect(self, _btn):
        profile = self.selected_profile()
        if profile is not None:
            self._run_in_background(self.manager.disconnect, profile)

    def on_disconnect_all(self, _btn):
        active = [p for p in self.manager.profiles
                  if self.manager.get_status(p).state in (VpnState.CONNECTED, VpnState.CONNECTING)]
        for p in active:
            self._run_in_background(self.manager.disconnect, p)

    def _on_add_clicked(self, btn):
        self._add_menu.popup_at_widget(btn, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

    def _form_dialog(self, kind: VpnKind, **kwargs):
        cls = IpsecProfileDialog if kind is kinds.FORTI_IPSEC_SAML else ProfileDialog
        return cls(self, self.manager, kind, **kwargs)

    def _run_form(self, dlg, profile: Optional[Profile] = None) -> None:
        while True:
            resp = dlg.run()
            if resp == RESPONSE_SWITCH_SSL:
                # Botão "SSL-VPN" da tela IPsec: troca para o formulário SSL.
                name = dlg.get_name()
                dlg.destroy()
                self._run_form(self._form_dialog(kinds.FORTI_SSL_SAML, mode="new", name=name))
                return
            if resp != Gtk.ResponseType.OK:
                break
            error = dlg.validate()
            if error:
                dlg.show_error(error)
                continue
            try:
                self.manager.save_form(dlg.kind, dlg.get_name(), dlg.get_values(), dlg.get_extras(), profile)
            except Exception as e:
                dlg.show_error(f"Não foi possível salvar o perfil: {e}")
                continue
            name = dlg.get_name()
            dlg.destroy()
            self._known_names = self._profile_names()
            self.populate()
            self.select_profile(name)
            return
        dlg.destroy()

    def select_profile(self, name: str) -> None:
        for _parent, children in self._iter_profile_rows():
            for child in children:
                if self.store[child][COL_NAME] == name:
                    self.selection.select_iter(child)
                    self.tree.scroll_to_cell(self.store.get_path(child), None, False, 0, 0)
                    return

    def on_new_profile(self, kind: VpnKind):
        if kind.plugin not in self.manager.plugins:
            self.show_error(f"O plugin '{kind.plugin}' não foi encontrado em scripts/.")
            return
        self._run_form(self._form_dialog(kind, mode="new"))

    def on_new_raw_profile(self):
        if not self.manager.plugins:
            self.show_error("Nenhum plugin encontrado em scripts/.")
            return
        dlg = RawProfileDialog(self, self.manager)
        while dlg.run() == Gtk.ResponseType.OK:
            name, vpn_type, body = dlg.get_values()
            try:
                self.manager.create_profile(name, vpn_type, body)
            except Exception as e:
                self.show_error(f"Não foi possível criar o perfil: {e}")
                continue
            break
        dlg.destroy()
        self.reload()

    def on_edit(self, _btn):
        profile = self.selected_profile()
        if profile is None:
            return
        kind = self.manager.summary(profile).kind
        if kind is kinds.GENERIC:
            dlg = RawProfileDialog(self, self.manager, profile)
            if dlg.run() == Gtk.ResponseType.OK:
                _name, vpn_type, body = dlg.get_values()
                try:
                    self.manager.update_profile(profile, body, vpn_type)
                except Exception as e:
                    self.show_error(f"Não foi possível salvar o perfil: {e}")
            dlg.destroy()
            self.reload()
            return
        values, extras = self.manager.load_form(profile, kind)
        self._run_form(self._form_dialog(kind, mode="edit", name=profile.name,
                                         values=values, extras=extras), profile)

    def on_copy(self, _btn):
        profile = self.selected_profile()
        if profile is None:
            return
        kind = self.manager.summary(profile).kind
        names = {p.name for p in self.manager.profiles}
        new_name, n = f"{profile.name} (cópia)", 2
        while new_name in names:
            new_name, n = f"{profile.name} (cópia {n})", n + 1
        if kind is kinds.GENERIC:
            try:
                self.manager.create_profile(new_name, profile.type, self.manager.read_profile(profile))
            except Exception as e:
                self.show_error(f"Não foi possível copiar o perfil: {e}")
            self.reload()
            self.select_profile(new_name)
            return
        values, extras = self.manager.load_form(profile, kind)
        self._run_form(self._form_dialog(kind, mode="copy", name=new_name,
                                         values=values, extras=extras))

    def on_delete(self, _btn):
        profile = self.selected_profile()
        if profile is None:
            return
        dlg = Gtk.MessageDialog(
            transient_for=self, modal=True,
            message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
            text=f"Excluir a VPN “{profile.name}”?",
        )
        dlg.format_secondary_text(f"O arquivo {profile.path} será apagado.")
        dlg.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        btn = dlg.add_button("Excluir", Gtk.ResponseType.YES)
        btn.get_style_context().add_class("destructive-action")
        resp = dlg.run()
        dlg.destroy()
        if resp == Gtk.ResponseType.YES:
            if self.manager.get_status(profile).state in (VpnState.CONNECTED, VpnState.CONNECTING):
                self.manager.disconnect(profile)
            self.manager.delete_profile(profile)
            self.reload()

    def on_about(self, _btn):
        about = Gtk.AboutDialog(transient_for=self, modal=True)
        about.set_program_name(APP_NAME)
        about.set_version(APP_VERSION)
        about.set_logo_icon_name(pick_icon("network-vpn", "network-wired"))
        about.set_comments(
            "Gerenciador de várias VPNs simultâneas — OpenVPN, FortiClient SSL, "
            "SSL + SAML e IPsec + SAML — através de plugins."
        )
        about.set_website("https://github.com/sbaron81/ultimatevpngui")
        about.set_website_label("github.com/sbaron81/ultimatevpngui")
        about.run()
        about.destroy()

    def on_quit_clicked(self, _btn):
        if self.on_quit is not None:
            self.on_quit()
        else:
            Gtk.main_quit()

    def show_error(self, text: str) -> None:
        err = Gtk.MessageDialog(
            transient_for=self, modal=True,
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text=text,
        )
        err.run()
        err.destroy()

    def on_delete_event(self, widget, event):
        # Fechar a janela só esconde; o app continua rodando na tray.
        self.hide()
        return True
