"""Formulário "FortiClient IPsec + SAML", no estilo da tela "Editar a
Conexão de VPN" do FortiClient oficial."""
from __future__ import annotations

import shutil
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from . import ipsec
from .dialogs import BROWSERS, validate_profile_name
from .kinds import VpnKind
from .manager import VpnManager

# Resposta do diálogo: trocar para o formulário SSL-VPN (botão "SSL-VPN").
RESPONSE_SWITCH_SSL = 1001

NONE_LABEL = "(nenhuma)"


def _label(text: str, bold: bool = True, xalign: float = 0) -> Gtk.Label:
    lbl = Gtk.Label(xalign=xalign)
    lbl.set_markup(f"<b>{text}</b>" if bold else text)
    if bold:
        lbl.get_style_context().add_class("fc-label")
    return lbl


def _hbox(*widgets, spacing=8) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
    for w in widgets:
        box.pack_start(w, False, False, 0)
    return box


def _vbox(*widgets, spacing=6) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for w in widgets:
        box.pack_start(w, False, False, 0)
    return box


def _spin(value: str, lo: int, hi: int, default: int, width: int = 8) -> Gtk.SpinButton:
    spin = Gtk.SpinButton.new_with_range(lo, hi, 1)
    spin.set_numeric(True)
    spin.set_width_chars(width)
    spin.set_value(int(value) if value.isdigit() else default)
    spin.set_halign(Gtk.Align.START)
    return spin


def _combo(options, active: str) -> Gtk.ComboBoxText:
    combo = Gtk.ComboBoxText()
    for opt in options:
        combo.append(opt, opt)
    if not combo.set_active_id(active):
        combo.set_active(0)
    return combo


def _check(label: str, active: bool, tooltip: str = "") -> Gtk.CheckButton:
    chk = Gtk.CheckButton(label=label)
    chk.set_active(active)
    if tooltip:
        chk.set_tooltip_text(tooltip)
    return chk


def _unsupported(widget: Gtk.Widget, why: str) -> Gtk.Widget:
    widget.set_sensitive(False)
    widget.set_tooltip_text(why)
    return widget


class FormGrid(Gtk.Grid):
    """Grade rótulo (negrito, à esquerda) + campo, como no FortiClient."""

    def __init__(self, indent: int = 0):
        super().__init__(column_spacing=16, row_spacing=8)
        self.set_margin_start(indent)
        self._row = 0

    def add_row(self, label: Optional[str], widget: Gtk.Widget, top: bool = False) -> Optional[Gtk.Label]:
        lbl = None
        if label:
            lbl = _label(label)
            lbl.set_valign(Gtk.Align.START if top else Gtk.Align.CENTER)
            if top:
                lbl.set_margin_top(4)
            self.attach(lbl, 0, self._row, 1, 1)
        widget.set_hexpand(True)
        self.attach(widget, 1, self._row, 1, 1)
        self._row += 1
        return lbl

    def add_full(self, widget: Gtk.Widget) -> None:
        self.attach(widget, 0, self._row, 2, 1)
        self._row += 1


class ProposalRows(Gtk.Grid):
    """Duas linhas Criptografia/Autenticação (IKE Proposal)."""

    def __init__(self, value: str):
        super().__init__(column_spacing=24, row_spacing=2)
        pairs = ipsec.parse_proposals(value)[:2]
        self.combos: list[tuple[Gtk.ComboBoxText, Gtk.ComboBoxText]] = []
        for i in range(2):
            enc, auth = pairs[i] if i < len(pairs) else (NONE_LABEL if i else "AES128", "SHA256")
            encs = list(ipsec.ENCRYPTIONS) + ([NONE_LABEL] if i else [])
            c_enc = _combo(encs, enc)
            c_auth = _combo(list(ipsec.AUTHS), auth or "SHA256")
            c_enc.connect("changed", self._on_changed)
            self.attach(Gtk.Label(label="Criptografia", xalign=0), 0, i * 2, 1, 1)
            self.attach(Gtk.Label(label="Autenticação", xalign=0), 1, i * 2, 1, 1)
            self.attach(c_enc, 0, i * 2 + 1, 1, 1)
            self.attach(c_auth, 1, i * 2 + 1, 1, 1)
            self.combos.append((c_enc, c_auth))
            self._on_changed(c_enc)

    def _on_changed(self, _combo):
        for c_enc, c_auth in getattr(self, "combos", []):
            c_auth.set_sensitive(c_enc.get_active_id() != NONE_LABEL)

    def value(self) -> str:
        pairs = []
        for c_enc, c_auth in self.combos:
            enc = c_enc.get_active_id()
            if enc and enc != NONE_LABEL:
                pairs.append((enc, c_auth.get_active_id() or "SHA256"))
        return ipsec.format_proposals(pairs)


class IpsecProfileDialog(Gtk.Dialog):
    """Mesma interface pública de dialogs.ProfileDialog (kind, mode,
    get_name, get_values, get_extras, validate, show_error)."""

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
        titles = {"new": "Nova Conexão de VPN", "edit": "Editar a Conexão de VPN",
                  "copy": "Copiar a Conexão de VPN"}
        super().__init__(title=titles[mode], transient_for=parent, modal=True)
        self.manager = manager
        self.kind = kind
        self.mode = mode
        self._extras = extras
        v = dict(ipsec.DEFAULTS, **(values or {}))
        self._hidden = {"helper": v.get("helper", ""), "ike_version": "2"}

        self.set_default_size(720, 760)
        self.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        ok = self.add_button("Salvar" if mode == "edit" else "Criar", Gtk.ResponseType.OK)
        ok.get_style_context().add_class("suggested-action")
        self.set_default_response(Gtk.ResponseType.OK)

        content = self.get_content_area()
        content.set_spacing(0)

        self.error_bar = Gtk.InfoBar(message_type=Gtk.MessageType.ERROR)
        self.error_label = Gtk.Label(xalign=0)
        self.error_label.set_line_wrap(True)
        self.error_bar.get_content_area().add(self.error_label)
        self.error_bar.set_no_show_all(True)
        content.pack_start(self.error_bar, False, False, 0)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        page.set_border_width(20)

        title = Gtk.Label()
        title.set_markup(f"<span size='x-large' weight='bold'>{titles[mode]}</span>")
        page.pack_start(title, False, False, 0)

        main = FormGrid()
        page.pack_start(main, False, False, 0)

        # VPN: [SSL-VPN | VPN IPsec]
        seg = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        seg.get_style_context().add_class("linked")
        btn_ssl = Gtk.ToggleButton(label="SSL-VPN")
        btn_ipsec = Gtk.ToggleButton(label="VPN IPsec")
        btn_ipsec.set_active(True)
        for b in (btn_ssl, btn_ipsec):
            b.set_size_request(130, -1)
            seg.pack_start(b, False, False, 0)
        btn_ipsec.connect("toggled", lambda b: b.set_active(True))
        if mode == "new":
            btn_ssl.set_tooltip_text("Cadastrar uma VPN SSL (FortiClient SSL + SAML)")
            btn_ssl.connect("toggled", lambda b: b.get_active() and self.response(RESPONSE_SWITCH_SSL))
        else:
            btn_ssl.set_sensitive(False)
        seg.set_halign(Gtk.Align.START)
        main.add_row("VPN", seg)

        self.entry_name = Gtk.Entry(text=name, activates_default=True)
        if mode == "edit":
            self.entry_name.set_sensitive(False)
            self.entry_name.set_tooltip_text("O nome é o nome do arquivo e não pode ser alterado. Use Copiar.")
        main.add_row("Nome da Conexão", self.entry_name)
        self.entry_desc = Gtk.Entry(text=v["description"], activates_default=True)
        main.add_row("Descrição", self.entry_desc)

        # Gateways remotos (lista com remover/adicionar)
        self.gw_box = _vbox(spacing=4)
        self.gw_entries: list[Gtk.Entry] = []
        for gw in ipsec.split_list(v["gateway"]) or [""]:
            self._add_gateway(gw)
        btn_add_gw = Gtk.Button(label="Adicionar Gateway remoto")
        btn_add_gw.set_image(Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON))
        btn_add_gw.set_always_show_image(True)
        btn_add_gw.set_relief(Gtk.ReliefStyle.NONE)
        btn_add_gw.set_halign(Gtk.Align.START)
        btn_add_gw.connect("clicked", lambda _b: (self._add_gateway(""), self.gw_box.show_all()))
        main.add_row("Gateway Remoto", _vbox(self.gw_box, btn_add_gw, spacing=2), top=True)

        # Método de autenticação + PSK
        self.combo_auth = Gtk.ComboBoxText()
        self.combo_auth.append("psk", "Chave Pré-Compartilhada")
        self.combo_auth.set_active_id("psk")
        self.combo_auth.set_tooltip_text("Certificado não é suportado por este cliente.")
        main.add_row("Método de Autenticação", self.combo_auth)
        self.entry_psk = self._password(v["psk"], "Chave pré-compartilhada (PSK)")
        main.add_row(None, self.entry_psk)

        # SSO
        self.chk_sso = _check("Ativar logon único Single Sign On (SSO) para túnel VPN", ipsec.is_true(v["sso"]))
        self.chk_sso.connect("toggled", self._on_sso_toggled)
        self.spin_saml = _spin(v["saml_port"], 1, 65535, 9443)
        chk_ext = _unsupported(
            _check("Use o navegador externo como agente de usuário para autenticação de usuário saml", True),
            "No Linux o login SAML é sempre feito no navegador externo.")
        self.combo_browser = Gtk.ComboBoxText.new_with_entry()
        options = [b for b in BROWSERS if b == "xdg-open" or shutil.which(b)]
        if v["browser"] and v["browser"] not in options:
            options.append(v["browser"])
        for b in options:
            self.combo_browser.append_text(b)
        self.combo_browser.get_child().set_text(v["browser"])
        self.combo_browser.get_child().set_placeholder_text("xdg-open (navegador padrão)")
        sso_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        sso_grid.set_margin_start(26)
        sso_grid.attach(Gtk.Label(label="Porta customizada", xalign=0), 0, 0, 1, 1)
        sso_grid.attach(self.spin_saml, 1, 0, 1, 1)
        sso_grid.attach(chk_ext, 0, 1, 2, 1)
        sso_grid.attach(Gtk.Label(label="Navegador", xalign=0), 0, 2, 1, 1)
        sso_grid.attach(self.combo_browser, 1, 2, 1, 1)
        self.sso_grid = sso_grid
        main.add_row("Single Sign On Settings", _vbox(self.chk_sso, sso_grid), top=True)

        self.entry_user = Gtk.Entry(text=v["username"], activates_default=True)
        self.entry_pass = self._password(v["password"], "")
        self.lbl_user_hint = Gtk.Label(
            label="Sem SSO, usuário e senha são enviados via EAP (experimental).", xalign=0)
        self.lbl_user_hint.get_style_context().add_class("dim-label")
        self.user_widgets = [
            main.add_row("Usuário", self.entry_user), self.entry_user,
            main.add_row("Senha", self.entry_pass), self.entry_pass,
            self.lbl_user_hint,
        ]
        main.add_row(None, self.lbl_user_hint)

        # Redes remotas (seletores) — o FortiClient recebe do gateway; o
        # strongSwan precisa delas explicitamente.
        self.text_nets = Gtk.TextView()
        self.text_nets.set_monospace(True)
        self.text_nets.get_buffer().set_text("\n".join(ipsec.split_list(v["remote_networks"])))
        nets_scroll = Gtk.ScrolledWindow()
        nets_scroll.set_shadow_type(Gtk.ShadowType.IN)
        nets_scroll.set_min_content_height(80)
        nets_scroll.add(self.text_nets)
        nets_hint = Gtk.Label(label="Uma rede IPv4 por linha (CIDR), ex.: 10.20.0.0/16. "
                                    "Todas precisam ser aceitas pelo gateway.", xalign=0)
        nets_hint.set_line_wrap(True)
        nets_hint.get_style_context().add_class("dim-label")
        main.add_row("Redes remotas", _vbox(nets_scroll, nets_hint, spacing=4), top=True)

        self.entry_test = Gtk.Entry(text=v["test_ip"], activates_default=True)
        self.entry_test.set_placeholder_text("10.0.0.1, 10.0.0.2 (opcional, aba Conectividade)")
        main.add_row("IPs de teste", self.entry_test)

        # -- Configurações avançadas -------------------------------------
        adv = Gtk.Expander()
        adv.set_label_widget(_label("Configurações avançadas", bold=False))
        adv_box = _vbox(spacing=10)
        adv_box.set_margin_start(18)
        adv_box.set_margin_top(8)
        adv.add(adv_box)
        page.pack_start(adv, False, False, 0)

        adv_box.pack_start(self._vpn_settings(v), False, False, 0)
        adv_box.pack_start(self._phase1(v), False, False, 0)
        adv_box.pack_start(self._phase2(v), False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(page)
        content.pack_start(scroller, True, True, 0)

        self.show_all()
        self._on_sso_toggled(self.chk_sso)
        self._on_assignment_changed(None)
        self._on_p2_toggles(None)
        if mode != "edit":
            self.entry_name.grab_focus()

    # -- blocos ----------------------------------------------------------------
    @staticmethod
    def _password(value: str, placeholder: str) -> Gtk.Entry:
        entry = Gtk.Entry(text=value, activates_default=True)
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        if placeholder:
            entry.set_placeholder_text(placeholder)
        entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic")
        entry.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, "Mostrar/ocultar")
        entry.connect("icon-press", lambda e, *_a: e.set_visibility(not e.get_visibility()))
        return entry

    def _add_gateway(self, value: str) -> None:
        entry = Gtk.Entry(text=value, hexpand=True, activates_default=True)
        entry.set_placeholder_text("vpn.empresa.com.br")
        btn = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.BUTTON)
        btn.set_tooltip_text("Remover gateway")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.pack_start(entry, True, True, 0)
        row.pack_start(btn, False, False, 0)

        def remove(_b):
            if len(self.gw_entries) > 1:
                self.gw_entries.remove(entry)
                self.gw_box.remove(row)
            else:
                entry.set_text("")

        btn.connect("clicked", remove)
        self.gw_entries.append(entry)
        self.gw_box.pack_start(row, False, False, 0)

    @staticmethod
    def _section(title: str, body: Gtk.Widget, expanded: bool = False) -> Gtk.Expander:
        exp = Gtk.Expander()
        exp.set_label_widget(_label(title, bold=False))
        exp.set_expanded(expanded)
        body.set_margin_start(18)
        body.set_margin_top(8)
        body.set_margin_bottom(6)
        exp.add(body)
        return exp

    def _vpn_settings(self, v) -> Gtk.Widget:
        grid = FormGrid()
        r1 = _unsupported(Gtk.RadioButton.new_with_label(None, "Versão 1"),
                          "IKEv1 (XAuth) não é suportado: o SAML do FortiGate exige IKEv2.")
        r2 = Gtk.RadioButton.new_with_label_from_widget(r1, "Versão 2")
        r2.set_active(True)
        grid.add_row("IKE", _hbox(r1, r2, spacing=16))

        self.r_modecfg = Gtk.RadioButton.new_with_label(None, "Modo de Configuração")
        self.r_manual = Gtk.RadioButton.new_with_label_from_widget(self.r_modecfg, "Configuração Manual")
        r_dhcp = _unsupported(Gtk.RadioButton.new_with_label_from_widget(self.r_modecfg, "DHCP sobre IPsec"),
                              "DHCP sobre IPsec não é suportado pelo strongSwan como cliente.")
        (self.r_manual if v["address_assignment"] == "manual" else self.r_modecfg).set_active(True)
        self.r_modecfg.connect("toggled", self._on_assignment_changed)
        self.entry_local_ip = Gtk.Entry(text=v["local_ip"])
        self.entry_local_ip.set_placeholder_text("IP local fixo (ex.: 10.212.134.10)")
        self.entry_local_ip.set_width_chars(22)
        self.entry_local_ip.set_halign(Gtk.Align.START)
        grid.add_row("Address Assignment", _vbox(_hbox(self.r_modecfg, self.r_manual, r_dhcp, spacing=16),
                                             self.entry_local_ip), top=True)

        e1 = Gtk.RadioButton.new_with_label(None, "IKE UDP Port")
        e2 = _unsupported(Gtk.RadioButton.new_with_label_from_widget(e1, "IPSec over TCP"),
                          "Encapsulamento TCP não é suportado por este cliente.")
        e3 = _unsupported(Gtk.RadioButton.new_with_label_from_widget(e1, "Auto (UDP fallback TCP)"),
                          "Encapsulamento TCP não é suportado por este cliente.")
        e1.set_active(True)
        self.spin_ike_port = _spin(v["ike_port"], 1, 65535, 500)
        grid.add_row("Encapsulation", _vbox(_hbox(e1, e2, e3, spacing=16), self.spin_ike_port), top=True)

        self.spin_callback = _spin(v["callback_port"], 1024, 65535, 8020)
        self.spin_callback.set_tooltip_text(
            "Porta local (127.0.0.1) onde o navegador devolve o token SAML.")
        grid.add_row("Porta de callback SAML", self.spin_callback)
        self.entry_ca = Gtk.Entry(text=v["ca_file"])
        self.entry_ca.set_placeholder_text(f"padrão: {ipsec.DEFAULT_CA_FILE}")
        self.entry_ca.set_tooltip_text("Arquivo de CAs usado para validar o HTTPS do portal SAML.")
        grid.add_row("CA do portal SAML", self.entry_ca)
        return self._section("Configurações de VPN", grid, expanded=True)

    def _phase1(self, v) -> Gtk.Widget:
        grid = FormGrid()
        self.p1_props = ProposalRows(v["p1_proposals"])
        grid.add_row("IKE Proposal", self.p1_props, top=True)

        dh_grid = Gtk.Grid(column_spacing=28, row_spacing=4)
        selected = set(ipsec.split_list(v["p1_dh"]))
        self.dh_checks: dict[str, Gtk.CheckButton] = {}
        for i, group in enumerate(ipsec.DH_GROUPS):
            chk = _check(group, group in selected, ipsec.DH_GROUPS[group])
            dh_grid.attach(chk, i % 5, i // 5, 1, 1)
            self.dh_checks[group] = chk
        grid.add_row("Grupo DH", dh_grid, top=True)

        self.entry_p1_life = Gtk.Entry(text=v["p1_lifetime"], width_chars=10)
        grid.add_row("Tempo da Chave", _hbox(self.entry_p1_life, Gtk.Label(label="seg")))
        self.entry_local_id = Gtk.Entry(text=v["local_id"], width_chars=22)
        self.entry_local_id.set_placeholder_text("Opcional")
        self.entry_local_id.set_halign(Gtk.Align.START)
        grid.add_row("ID Local", self.entry_local_id)
        self.chk_dpd = _check("Detecção de morte do Peer", ipsec.is_true(v["dpd"]),
                              "Dead Peer Detection a cada 30 s.")
        self.chk_nat = _check("NAT Traversal (forçar encapsulamento UDP)", ipsec.is_true(v["nat_traversal"]),
                              "O strongSwan detecta NAT automaticamente; marque para forçar "
                              "o encapsulamento UDP/4500 mesmo sem NAT.")
        grid.add_row(None, _vbox(self.chk_dpd, self.chk_nat, spacing=4))
        return self._section("Fase 1", grid)

    def _phase2(self, v) -> Gtk.Widget:
        grid = FormGrid()
        self.p2_props = ProposalRows(v["p2_proposals"])
        grid.add_row("IKE Proposal", self.p2_props, top=True)

        self.chk_p2_time = _check("", ipsec.is_true(v["p2_lifetime_enabled"]))
        self.entry_p2_time = Gtk.Entry(text=v["p2_lifetime"], width_chars=10)
        self.chk_p2_bytes = _check("", ipsec.is_true(v["p2_lifebytes_enabled"]))
        self.entry_p2_bytes = Gtk.Entry(text=v["p2_lifebytes"], width_chars=10)
        for chk in (self.chk_p2_time, self.chk_p2_bytes):
            chk.connect("toggled", self._on_p2_toggles)
        grid.add_row("Tempo da Chave", _vbox(
            _hbox(self.chk_p2_time, self.entry_p2_time, Gtk.Label(label="Segundos")),
            _hbox(self.chk_p2_bytes, self.entry_p2_bytes, Gtk.Label(label="KBytes")),
            spacing=4), top=True)

        self.chk_replay = _check("Habilitar Replay Detection", ipsec.is_true(v["replay"]))
        self.chk_pfs = _check("Habilitar Perfect Forward Secrecy (PFS)", ipsec.is_true(v["pfs"]))
        self.chk_pfs.connect("toggled", self._on_p2_toggles)
        grid.add_row(None, _vbox(self.chk_replay, self.chk_pfs, spacing=4))
        self.combo_p2_dh = _combo(list(ipsec.DH_GROUPS), v["p2_dh"])
        self.combo_p2_dh.set_halign(Gtk.Align.START)
        self.combo_p2_dh.set_size_request(160, -1)
        grid.add_row("Grupo DH", self.combo_p2_dh)
        return self._section("Fase 2", grid)

    # -- reações -------------------------------------------------------------
    def _on_sso_toggled(self, chk):
        sso = chk.get_active()
        self.sso_grid.set_sensitive(sso)
        for w in self.user_widgets:
            w.set_visible(not sso)

    def _on_assignment_changed(self, _btn):
        self.entry_local_ip.set_visible(self.r_manual.get_active())

    def _on_p2_toggles(self, _btn):
        self.entry_p2_time.set_sensitive(self.chk_p2_time.get_active())
        self.entry_p2_bytes.set_sensitive(self.chk_p2_bytes.get_active())
        self.combo_p2_dh.set_sensitive(self.chk_pfs.get_active())

    # -- valores --------------------------------------------------------------
    def get_name(self) -> str:
        return self.entry_name.get_text().strip()

    def get_values(self) -> dict[str, str]:
        buf = self.text_nets.get_buffer()
        nets = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        b = lambda w: "1" if w.get_active() else "0"  # noqa: E731
        return {
            "description": self.entry_desc.get_text().strip(),
            "gateway": ", ".join(e.get_text().strip() for e in self.gw_entries if e.get_text().strip()),
            "auth_method": "psk",
            "psk": self.entry_psk.get_text(),
            "sso": b(self.chk_sso),
            "saml_port": str(self.spin_saml.get_value_as_int()),
            "callback_port": str(self.spin_callback.get_value_as_int()),
            "browser": self.combo_browser.get_child().get_text().strip(),
            "username": self.entry_user.get_text().strip() if not self.chk_sso.get_active() else "",
            "password": self.entry_pass.get_text() if not self.chk_sso.get_active() else "",
            "remote_networks": ", ".join(ipsec.split_list(nets)),
            "ike_version": "2",
            "address_assignment": "manual" if self.r_manual.get_active() else "modecfg",
            "local_ip": self.entry_local_ip.get_text().strip(),
            "ike_port": str(self.spin_ike_port.get_value_as_int()),
            "p1_proposals": self.p1_props.value(),
            "p1_dh": ", ".join(g for g, c in self.dh_checks.items() if c.get_active()),
            "p1_lifetime": self.entry_p1_life.get_text().strip(),
            "local_id": self.entry_local_id.get_text().strip(),
            "dpd": b(self.chk_dpd),
            "nat_traversal": b(self.chk_nat),
            "p2_proposals": self.p2_props.value(),
            "p2_lifetime": self.entry_p2_time.get_text().strip(),
            "p2_lifetime_enabled": b(self.chk_p2_time),
            "p2_lifebytes": self.entry_p2_bytes.get_text().strip(),
            "p2_lifebytes_enabled": b(self.chk_p2_bytes),
            "replay": b(self.chk_replay),
            "pfs": b(self.chk_pfs),
            "p2_dh": self.combo_p2_dh.get_active_id() or "21",
            "ca_file": self.entry_ca.get_text().strip(),
            "helper": self._hidden["helper"],
            "test_ip": self.entry_test.get_text().strip(),
        }

    def get_extras(self) -> str:
        return self._extras

    def validate(self) -> Optional[str]:
        error = validate_profile_name(self.manager, self.mode, self.get_name())
        if error:
            return error
        errors = ipsec.validate(self.get_values())
        return "\n".join(errors) if errors else None

    def show_error(self, text: str) -> None:
        self.error_label.set_text(text)
        self.error_label.show()
        self.error_bar.show()
