"""Diálogos de cadastro/edição de perfis, um formulário por tipo de VPN."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango

from . import kinds
from .kinds import VpnKind
from .manager import VpnManager
from .profiles import Profile

KIND_ICONS = {
    kinds.OPENVPN.id: ("network-vpn", "network-wired"),
    kinds.FORTI_SSL.id: ("network-vpn", "security-medium", "network-wired"),
    kinds.FORTI_SSL_SAML.id: ("network-vpn", "security-high", "network-wired"),
    kinds.FORTI_IPSEC_SAML.id: ("network-vpn", "security-high", "network-wired"),
    kinds.GENERIC.id: ("network-workgroup", "network-wired"),
}

BROWSERS = (
    "xdg-open", "firefox", "google-chrome", "chromium", "chromium-browser",
    "brave-browser", "microsoft-edge", "opera", "vivaldi",
)


def pick_icon(*names: str) -> str:
    """Primeiro ícone existente no tema atual (temas variam muito)."""
    theme = Gtk.IconTheme.get_default()
    for name in names:
        if theme.has_icon(name):
            return name
    return names[-1]


def kind_icon(kind: VpnKind) -> str:
    return pick_icon(*KIND_ICONS.get(kind.id, ("network-wired",)))


def validate_profile_name(manager: VpnManager, mode: str, name: str) -> Optional[str]:
    if not name:
        return "Informe o nome do perfil."
    if "/" in name or name.startswith("."):
        return "O nome não pode conter '/' nem começar com '.'."
    if mode != "edit" and any(p.name == name for p in manager.profiles):
        return f"Já existe um perfil chamado '{name}'."
    return None


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    widget: str = "entry"  # entry | password | port | browser | switch | ovpn
    required: bool = False
    placeholder: str = ""
    tooltip: str = ""


_HOST = Field("host", "Gateway", required=True, placeholder="vpn.empresa.com.br ou IP")
_PORT = Field("port", "Porta", "port", required=True)
_CERT = Field(
    "trusted-cert", "Certificado confiável", placeholder="hash SHA256 (opcional)",
    tooltip="Hash SHA256 do certificado do gateway (trusted-cert). Separe vários "
            "por vírgula. O openfortivpn mostra o hash no log quando o certificado "
            "não é reconhecido.",
)
_ROUTES = Field("set-routes", "Configurar rotas", "switch",
                tooltip="Instala as rotas enviadas pelo gateway (set-routes).")
_DNS = Field("set-dns", "Configurar DNS", "switch",
             tooltip="Aplica os servidores DNS enviados pelo gateway (set-dns).")
_TEST = Field(
    "test_ip", "IPs de teste", placeholder="10.0.0.1, 10.0.0.2",
    tooltip="IPs do outro lado do túnel usados pela aba Conectividade (ping).",
)
_BROWSER = Field("browser", "Navegador", "browser",
                 tooltip="Programa usado para abrir a página de login SAML.")

FORMS: dict[str, list[tuple[str, list[Field]]]] = {
    kinds.FORTI_SSL.id: [
        ("Servidor", [_HOST, _PORT, _CERT]),
        ("Autenticação", [
            Field("username", "Usuário", required=True),
            Field("password", "Senha", "password", required=True,
                  tooltip="O app roda sem terminal: o openfortivpn não tem como "
                          "pedir a senha, por isso ela fica no perfil (arquivo 0600)."),
            Field("realm", "Realm", placeholder="opcional"),
        ]),
        ("Rede", [_ROUTES, _DNS, _TEST]),
    ],
    kinds.FORTI_SSL_SAML.id: [
        ("Servidor", [_HOST, _PORT, _CERT]),
        ("Autenticação SAML", [
            _BROWSER,
            Field("username", "Usuário", placeholder="opcional"),
        ]),
        ("Rede", [_ROUTES, _DNS, _TEST]),
    ],
    kinds.OPENVPN.id: [
        ("Configuração", [Field("config", "Arquivo .ovpn", "ovpn", required=True)]),
        ("Autenticação (opcional)", [
            Field("username", "Usuário", placeholder="se o servidor pedir auth-user-pass"),
            Field("password", "Senha", "password"),
        ]),
        ("Rede", [_TEST]),
    ],
}

KIND_NOTES = {
    kinds.OPENVPN.id: (
        "Ao importar um .ovpn, caminhos relativos (ca, cert, key...) são convertidos "
        "em absolutos. Usuário/senha ficam em <perfil>.auth (permissão 0600)."
    ),
}


def _section_label(text: str) -> Gtk.Label:
    lbl = Gtk.Label(xalign=0)
    lbl.set_markup(f"<b>{text}</b>")
    lbl.get_style_context().add_class("form-section")
    return lbl


class ProfileDialog(Gtk.Dialog):
    """Formulário de um tipo de VPN.

    mode: "new" (perfil novo), "edit" (nome fixo) ou "copy" (novo, pré-preenchido).
    """

    def __init__(
        self,
        parent: Gtk.Window,
        manager: VpnManager,
        kind: VpnKind,
        mode: str = "new",
        name: str = "",
        values: Optional[dict[str, str]] = None,
        extras: str = "",
    ):
        titles = {"new": "Nova VPN", "edit": "Editar VPN", "copy": "Copiar VPN"}
        super().__init__(
            title=f"{titles[mode]} — {kind.label}", transient_for=parent, modal=True,
        )
        self.manager = manager
        self.kind = kind
        self.mode = mode
        self.widgets: dict[str, Gtk.Widget] = {}
        self.fields: list[Field] = [f for _s, fs in FORMS[kind.id] for f in fs]
        values = dict(kinds.DEFAULTS.get(kind.id, {}), **(values or {}))

        self.set_default_size(580, -1)
        self.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        ok = self.add_button("Salvar" if mode == "edit" else "Criar", Gtk.ResponseType.OK)
        ok.get_style_context().add_class("suggested-action")
        self.set_default_response(Gtk.ResponseType.OK)

        content = self.get_content_area()
        content.set_spacing(0)

        # Cabeçalho: ícone + tipo + descrição
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.get_style_context().add_class("dialog-header")
        header.pack_start(Gtk.Image.new_from_icon_name(kind_icon(kind), Gtk.IconSize.DIALOG), False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = Gtk.Label(xalign=0)
        title.set_markup(f"<span size='large'><b>{kind.label}</b></span>")
        desc = Gtk.Label(label=kind.description, xalign=0)
        desc.set_line_wrap(True)
        desc.get_style_context().add_class("dim-label")
        texts.pack_start(title, False, False, 0)
        texts.pack_start(desc, False, False, 0)
        header.pack_start(texts, True, True, 0)
        content.pack_start(header, False, False, 0)
        content.pack_start(Gtk.Separator(), False, False, 0)

        # Barra de erro (aparece só na validação)
        self.error_bar = Gtk.InfoBar(message_type=Gtk.MessageType.ERROR)
        self.error_label = Gtk.Label(xalign=0)
        self.error_label.set_line_wrap(True)
        self.error_bar.get_content_area().add(self.error_label)
        self.error_bar.set_no_show_all(True)
        content.pack_start(self.error_bar, False, False, 0)

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        grid.set_border_width(16)
        row = 0

        note = KIND_NOTES.get(kind.id)
        if note:
            info = Gtk.Label(label=note, xalign=0)
            info.set_line_wrap(True)
            info.set_max_width_chars(60)
            info.get_style_context().add_class("form-note")
            grid.attach(info, 0, row, 2, 1)
            row += 1

        grid.attach(_section_label("Perfil"), 0, row, 2, 1)
        row += 1
        self.entry_name = Gtk.Entry(text=name, hexpand=True, activates_default=True)
        self.entry_name.set_placeholder_text("Ex.: Cliente X - Matriz")
        if mode == "edit":
            self.entry_name.set_sensitive(False)
            self.entry_name.set_tooltip_text("O nome é o nome do arquivo e não pode ser alterado. Use Copiar.")
        row = self._attach_row(grid, row, "Nome", self.entry_name, required=True)

        for section, fields in FORMS[kind.id]:
            grid.attach(_section_label(section), 0, row, 2, 1)
            row += 1
            for field in fields:
                widget = self._make_widget(field, values.get(field.key, ""))
                self.widgets[field.key] = widget
                row = self._attach_row(grid, row, field.label, widget, field.required, field.tooltip)

        # Linhas extras do arquivo (chaves que o formulário não conhece)
        self.text_extras: Optional[Gtk.TextView] = None
        if kind is not kinds.OPENVPN:
            expander = Gtk.Expander(label="Opções avançadas")
            expander.set_expanded(bool(extras.strip()))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.set_margin_top(6)
            hint = Gtk.Label(
                label="Linhas adicionais do arquivo de configuração (chave = valor), gravadas como estão.",
                xalign=0,
            )
            hint.set_line_wrap(True)
            hint.get_style_context().add_class("dim-label")
            box.pack_start(hint, False, False, 0)
            self.text_extras, scroller = self._text_view(extras, height=90)
            box.pack_start(scroller, True, True, 0)
            expander.add(box)
            grid.attach(expander, 0, row, 2, 1)
            row += 1

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(660)
        scroller.add(grid)
        content.pack_start(scroller, True, True, 0)

        self.show_all()
        if mode != "edit":
            self.entry_name.grab_focus()

    # -- construção ---------------------------------------------------------
    @staticmethod
    def _attach_row(grid, row, label, widget, required=False, tooltip=""):
        lbl = Gtk.Label(label=f"{label}{' *' if required else ''}", xalign=1)
        lbl.set_valign(Gtk.Align.START if isinstance(widget, Gtk.Box) else Gtk.Align.CENTER)
        lbl.set_margin_start(12)
        if tooltip:
            lbl.set_tooltip_text(tooltip)
            widget.set_tooltip_text(tooltip)
        grid.attach(lbl, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
        return row + 1

    @staticmethod
    def _text_view(text: str, height: int) -> tuple[Gtk.TextView, Gtk.ScrolledWindow]:
        view = Gtk.TextView()
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.NONE)
        view.get_buffer().set_text(text)
        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(height)
        scroller.set_hexpand(True)
        scroller.add(view)
        return view, scroller

    def _make_widget(self, field: Field, value: str) -> Gtk.Widget:
        if field.widget == "port":
            spin = Gtk.SpinButton.new_with_range(1, 65535, 1)
            spin.set_numeric(True)
            spin.set_value(int(value) if value.isdigit() else 443)
            spin.set_halign(Gtk.Align.START)
            return spin
        if field.widget == "switch":
            sw = Gtk.Switch(active=value.strip().lower() not in kinds.FALSE_WORDS and value != "")
            sw.set_halign(Gtk.Align.START)
            return sw
        if field.widget == "browser":
            combo = Gtk.ComboBoxText.new_with_entry()
            options = [b for b in BROWSERS if b == "xdg-open" or shutil.which(b)]
            if value and value not in options:
                options.append(value)
            for b in options:
                combo.append_text(b)
            combo.get_child().set_text(value)
            combo.get_child().set_placeholder_text("xdg-open (navegador padrão)")
            combo.set_hexpand(True)
            return combo
        if field.widget == "ovpn":
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn = Gtk.Button(label="Importar arquivo .ovpn…")
            btn.set_image(Gtk.Image.new_from_icon_name("document-open", Gtk.IconSize.BUTTON))
            btn.set_always_show_image(True)
            btn.connect("clicked", self._on_import_ovpn)
            top.pack_start(btn, False, False, 0)
            self.lbl_imported = Gtk.Label(xalign=0)
            self.lbl_imported.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            self.lbl_imported.get_style_context().add_class("dim-label")
            top.pack_start(self.lbl_imported, True, True, 0)
            box.pack_start(top, False, False, 0)
            self.text_config, scroller = self._text_view(value, height=220)
            box.pack_start(scroller, True, True, 0)
            return box
        entry = Gtk.Entry(text=value, hexpand=True, activates_default=True)
        if field.placeholder:
            entry.set_placeholder_text(field.placeholder)
        if field.widget == "password":
            entry.set_visibility(False)
            entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic")
            entry.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, "Mostrar/ocultar senha")
            entry.connect("icon-press", lambda e, *_a: e.set_visibility(not e.get_visibility()))
        return entry

    def _on_import_ovpn(self, _btn):
        chooser = Gtk.FileChooserNative.new(
            "Importar configuração OpenVPN", self, Gtk.FileChooserAction.OPEN, "Importar", "Cancelar",
        )
        flt = Gtk.FileFilter()
        flt.set_name("Configuração OpenVPN (*.ovpn, *.conf)")
        flt.add_pattern("*.ovpn")
        flt.add_pattern("*.conf")
        chooser.add_filter(flt)
        if chooser.run() == Gtk.ResponseType.ACCEPT:
            path = Path(chooser.get_filename())
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except Exception as e:
                self.show_error(f"Não foi possível ler {path}: {e}")
            else:
                text = kinds.absolutize_ovpn_paths(text, path.parent)
                self.text_config.get_buffer().set_text(text)
                self.lbl_imported.set_text(str(path))
                if not self.entry_name.get_text().strip() and self.mode != "edit":
                    self.entry_name.set_text(path.stem)
        chooser.destroy()

    # -- valores ------------------------------------------------------------
    @staticmethod
    def _buffer_text(view: Gtk.TextView) -> str:
        buf = view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)

    def get_name(self) -> str:
        return self.entry_name.get_text().strip()

    def get_values(self) -> dict[str, str]:
        values: dict[str, str] = {}
        for field in self.fields:
            w = self.widgets[field.key]
            if field.widget == "port":
                values[field.key] = str(w.get_value_as_int())
            elif field.widget == "switch":
                values[field.key] = "1" if w.get_active() else "0"
            elif field.widget == "browser":
                values[field.key] = w.get_child().get_text().strip()
            elif field.widget == "ovpn":
                values[field.key] = self._buffer_text(self.text_config)
            elif field.widget == "password":
                values[field.key] = w.get_text()
            else:
                values[field.key] = w.get_text().strip()
        return values

    def get_extras(self) -> str:
        return self._buffer_text(self.text_extras) if self.text_extras else ""

    def validate(self) -> Optional[str]:
        error = validate_profile_name(self.manager, self.mode, self.get_name())
        if error:
            return error
        values = self.get_values()
        missing = [f.label for f in self.fields if f.required and not values.get(f.key, "").strip()]
        if missing:
            return "Preencha os campos obrigatórios: " + ", ".join(missing) + "."
        if self.kind is kinds.OPENVPN:
            if values.get("password") and not values.get("username"):
                return "Informe o usuário junto com a senha."
            if not kinds.REMOTE_RE.search(values.get("config", "")):
                return "A configuração OpenVPN precisa de ao menos uma linha 'remote <servidor> <porta>'."
        return None

    def show_error(self, text: str) -> None:
        self.error_label.set_text(text)
        self.error_label.show()
        self.error_bar.show()


class RawProfileDialog(Gtk.Dialog):
    """Editor em texto puro, para perfis de plugins sem formulário próprio."""

    def __init__(self, parent, manager: VpnManager, profile: Optional[Profile] = None):
        title = f"Editar perfil: {profile.name}" if profile else "Novo perfil (texto)"
        super().__init__(title=title, transient_for=parent, modal=True)
        self.manager = manager
        self.profile = profile
        self.set_default_size(560, 480)
        self.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        ok = self.add_button("Salvar" if profile else "Criar", Gtk.ResponseType.OK)
        ok.get_style_context().add_class("suggested-action")

        box = self.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        form = Gtk.Grid(column_spacing=8, row_spacing=8)
        form.attach(Gtk.Label(label="Nome:", xalign=1), 0, 0, 1, 1)
        self.entry_name = Gtk.Entry(text=profile.name if profile else "", hexpand=True)
        self.entry_name.set_sensitive(profile is None)
        form.attach(self.entry_name, 1, 0, 1, 1)

        form.attach(Gtk.Label(label="Plugin:", xalign=1), 0, 1, 1, 1)
        self.combo_type = Gtk.ComboBoxText()
        names = sorted(manager.plugins)
        for plugin_name in names:
            self.combo_type.append_text(plugin_name)
        if profile and profile.type in names:
            self.combo_type.set_active(names.index(profile.type))
        elif names:
            self.combo_type.set_active(0)
        self.combo_type.connect("changed", self._on_type_changed)
        form.attach(self.combo_type, 1, 1, 1, 1)
        box.pack_start(form, False, False, 0)

        self.text_body = Gtk.TextView()
        self.text_body.set_monospace(True)
        scroller = Gtk.ScrolledWindow()
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.add(self.text_body)
        box.pack_start(scroller, True, True, 0)

        if profile:
            self.text_body.get_buffer().set_text(manager.read_profile(profile))
        else:
            self._on_type_changed(self.combo_type)
        self.show_all()

    def _on_type_changed(self, combo):
        if self.profile is None and combo.get_active_text():
            self.text_body.get_buffer().set_text(self.manager.template_for(combo.get_active_text()))

    def get_values(self) -> tuple[str, str, str]:
        buf = self.text_body.get_buffer()
        body = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        return self.entry_name.get_text().strip(), self.combo_type.get_active_text() or "", body
