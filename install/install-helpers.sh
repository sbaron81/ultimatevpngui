#!/usr/bin/env bash
# Instala o helper root usado pelas VPNs "FortiClient IPsec + SAML".
#
#   sudo ./install/install-ipsec-helper.sh [usuario]
#
# - instala os pacotes do strongSwan (VICI + plugins EAP), se faltarem;
# - copia libexec/ipsec-vici-helper.py e a biblioteca VICI verificada para
#   /usr/local/libexec/ultimatevpngui/ (root:root), fora do alcance de
#   escrita do usuário — por isso é seguro liberá-lo no sudoers;
# - cria /etc/sudoers.d/ultimatevpngui-ipsec com NOPASSWD só para o helper.
#
# Pode ser rodado de novo para atualizar o helper.
set -euo pipefail
umask 022
[[ $EUID -eq 0 ]] || { echo 'Execute como root: sudo ./install/install-ipsec-helper.sh' >&2; exit 1; }

src="$(cd "$(dirname "$0")/.." && pwd)"
user="${1:-${SUDO_USER:-}}"
[[ -n "$user" ]] && id "$user" >/dev/null 2>&1 || { echo "Usuário inválido. Uso: $0 <usuario>" >&2; exit 1; }

target=/usr/local/libexec/ultimatevpngui
helper="$target/ipsec-vici-helper.py"
wheel="$src/vendor/vici-6.0.3-py3-none-any.whl"
expected=734f52b57e329fbd58f3bffd1305d6546be174aeb35bc4a2ef45c257e95ad924

# libcharon-extra-plugins fornece eap-md5/eap-gtc/eap-identity: sem ele o
# FortiGate recebe EAP_NAK depois do SAML e a conexão falha.
if command -v dpkg-query >/dev/null; then
  packages=(strongswan-starter strongswan-charon strongswan-swanctl
            libstrongswan-standard-plugins libcharon-extauth-plugins libcharon-extra-plugins)
  missing=()
  for pkg in "${packages[@]}"; do
    dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed' || missing+=("$pkg")
  done
  if (( ${#missing[@]} )); then
    echo "Instalando pré-requisitos: ${missing[*]}"
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
  fi
fi

actual="$(sha256sum "$wheel" | awk '{print $1}')"
[[ "$actual" == "$expected" ]] || { echo 'SHA256 da biblioteca VICI não confere.' >&2; exit 1; }

install -d -m 755 -o root -g root "$target"
install -m 755 -o root -g root "$src/libexec/ipsec-vici-helper.py" "$helper"
install -m 644 -o root -g root "$wheel" "$target/vici.whl"

if ! systemctl is-active --quiet strongswan-starter.service && ! systemctl is-active --quiet strongswan.service; then
  systemctl enable --now strongswan-starter.service 2>/dev/null || systemctl enable --now strongswan.service
fi

rule="/etc/sudoers.d/ultimatevpngui-ipsec"
tmp="$(mktemp)"
printf '%s ALL=(root) NOPASSWD: %s\n' "$user" "$helper" > "$tmp"
if visudo -cf "$tmp" >/dev/null; then
  install -m 440 -o root -g root "$tmp" "$rule"
  echo "Regra sudoers criada: $rule"
else
  echo 'Regra sudoers inválida; nada foi alterado no sudoers.' >&2
fi
rm -f "$tmp"

echo "Helper instalado em $helper"
echo "Se o strongSwan já estava rodando antes de instalar libcharon-extra-plugins,"
echo "reinicie-o quando não houver outras VPNs IPsec ativas:"
echo "  sudo systemctl restart strongswan-starter.service"
