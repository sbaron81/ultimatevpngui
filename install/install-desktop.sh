#!/usr/bin/env bash
# Cria o atalho do UltimateVPNGUI no menu de aplicativos (só para o seu
# usuário, sem sudo) e, opcionalmente, o início automático com a sessão.
#
#   ./install/install-desktop.sh              atalho no menu
#   ./install/install-desktop.sh --autostart  atalho no menu + autostart
#   ./install/install-desktop.sh --uninstall  remove o atalho e o autostart
#
# O atalho guarda o caminho desta pasta: se mover a pasta do projeto, rode
# o script de novo.
set -euo pipefail

APP_ID="io.github.sbaron81.UltimateVPNGUI"
src="$(cd "$(dirname "$0")/.." && pwd)"
apps_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
autostart_dir="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
menu_file="$apps_dir/$APP_ID.desktop"
autostart_file="$autostart_dir/$APP_ID.desktop"
legacy_autostart="$autostart_dir/ultimatevpngui.desktop"   # versões anteriores do README

[[ $EUID -ne 0 ]] || { echo "Rode sem sudo: o atalho é do seu usuário." >&2; exit 1; }

refresh() {
  command -v update-desktop-database >/dev/null && update-desktop-database -q "$apps_dir" 2>/dev/null || true
}

case "${1:-}" in
  --uninstall)
    rm -f "$menu_file" "$autostart_file" "$legacy_autostart"
    refresh
    echo "Atalho e autostart removidos."
    exit 0
    ;;
  ""|--autostart) ;;
  *) echo "Uso: $0 [--autostart | --uninstall]" >&2; exit 1 ;;
esac

# Exec de arquivos .desktop: argumento entre aspas, escapando \ " ` $
quote() {
  local s="$1"
  s="${s//\\/\\\\\\\\}"; s="${s//\"/\\\\\"}"; s="${s//\`/\\\\\`}"; s="${s//\$/\\\\\$}"
  printf '"%s"' "$s"
}

exec_cmd="$(quote "$src/bin/ultimatevpngui.py")"
icon="$src/icons/ultimatevpngui-connected.svg"

write_desktop() {  # <arquivo> <argumentos extras> <linhas extras>
  local file="$1" extra_args="$2" extra_lines="$3" tmp
  mkdir -p "$(dirname "$file")"
  tmp="$(mktemp "$file.XXXXXX")"
  cat >"$tmp" <<EOF
[Desktop Entry]
Type=Application
Name=UltimateVPNGUI
GenericName=Gerenciador de VPNs
Comment=Conecta várias VPNs (OpenVPN, FortiClient SSL, SAML e IPsec)
Exec=$exec_cmd$extra_args
Icon=$icon
Terminal=false
Categories=Network;
Keywords=vpn;openvpn;fortinet;forticlient;ipsec;saml;
StartupWMClass=$APP_ID
$extra_lines
EOF
  chmod 644 "$tmp"
  mv "$tmp" "$file"
  if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate "$file" || echo "Aviso: desktop-file-validate apontou problemas em $file" >&2
  fi
}

chmod +x "$src/bin/ultimatevpngui.py"
write_desktop "$menu_file" "" ""
refresh
echo "Atalho criado: $menu_file"

if [[ "${1:-}" == --autostart ]]; then
  # --tray: na entrada da sessão, só o ícone na bandeja, sem abrir a janela.
  write_desktop "$autostart_file" " --tray" "X-GNOME-Autostart-enabled=true"
  rm -f "$legacy_autostart"
  echo "Autostart criado: $autostart_file"
fi
