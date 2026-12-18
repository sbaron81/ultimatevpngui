#!/usr/bin/env bash
# Plugin ultimatevpngui: openvpn
#
# Contrato:
#   openvpn.sh connect    <arquivo.conf>
#   openvpn.sh disconnect <arquivo.conf>
#   openvpn.sh status     <arquivo.conf>
#   openvpn.sh routes     <arquivo.conf>
#
# O arquivo .conf é o próprio arquivo de configuração do cliente OpenVPN
# (formato .ovpn), com uma linha extra `type = openvpn` no topo para o
# ultimatevpngui reconhecer o plugin. Serve de exemplo de como plugar um
# novo tipo de VPN no aplicativo.
#
# test_ip = 10.8.0.1   (opcional; um ou mais IPs para o botão "Testar
#                        conectividade" da GUI — pode repetir a linha ou
#                        usar uma lista separada por vírgula)
#
# O openvpn roda como root pelo helper
# /usr/local/libexec/ultimatevpngui/vpn-process-helper.py (sudo NOPASSWD,
# instalado por install/install-helpers.sh). O helper recusa diretivas que
# executam programas ou carregam bibliotecas (up, down, plugin,
# script-security...), então um .ovpn de terceiros não ganha root.
set -euo pipefail

HELPER=/usr/local/libexec/ultimatevpngui/vpn-process-helper.py
KIND=openvpn

ACTION="${1:-}"
CONF_PATH="${2:-}"

if [[ -z "$ACTION" || -z "$CONF_PATH" ]]; then
  echo "Uso: $0 {connect|disconnect|status|routes} <arquivo.conf>" >&2
  exit 3
fi
[[ -f "$CONF_PATH" ]] || { echo "ERRO: conf não encontrado: $CONF_PATH" >&2; exit 3; }

PROFILE="$(basename "$CONF_PATH" .conf)"
PLUGIN_NAME="$(basename "$0" .sh)"

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/ultimatevpngui/${PLUGIN_NAME}"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/ultimatevpngui/${PLUGIN_NAME}"
mkdir -p "$DATA_DIR"
LOG_FILE="${DATA_DIR}/${PROFILE}.log"

# Versões antigas deixavam uma cópia legível do perfil e o PID aqui.
rm -f "${STATE_DIR}/${PROFILE}.real.conf" "${STATE_DIR}/${PROFILE}.pid" 2>/dev/null || true

# Identificador do perfil para o helper: slug + hash do nome.
profile_id() {
  local slug hash
  slug="$(printf '%s' "$PROFILE" | LC_ALL=C tr 'A-Z' 'a-z' | LC_ALL=C tr -cs 'a-z0-9' '-' | sed 's/^-*//; s/-*$//' | cut -c1-30)"
  hash="$(printf '%s' "$PROFILE" | sha256sum | cut -c1-8)"
  echo "${slug:-perfil}-${hash}"
}
ID="$(profile_id)"
RUN_DIR="/run/ultimatevpngui/${UID}"
PID_FILE="${RUN_DIR}/${KIND}-${ID}.pid"
REAL_CONF="${RUN_DIR}/${KIND}-${ID}.conf"

# Roda o helper como root: tenta sudo -n (regra NOPASSWD); se o sudo pedir
# senha e houver SUDO_ASKPASS, tenta sudo -A. A configuração (stdin) é lida
# antes, para poder ser reenviada na segunda tentativa. Não dá para testar
# antes com "sudo -n -l": ele responde "liberado" também quando o comando
# só é permitido com senha.
SUDO_NEEDS_AUTH='password|authentication is required|terminal is required'
run_helper() {
  local input="" out rc=0
  if [[ ! -x "$HELPER" ]]; then
    echo "Helper não instalado em $HELPER. Rode: sudo ./install/install-helpers.sh" >&2
    return 1
  fi
  [[ "$1" == up ]] && input="$(cat)"
  out="$(printf '%s\n' "$input" | sudo -n "$HELPER" "$@" 2>&1)" || rc=$?
  if (( rc != 0 )) && grep -qiE "$SUDO_NEEDS_AUTH" <<<"$out" && [[ -n "${SUDO_ASKPASS:-}" ]]; then
    rc=0
    out="$(printf '%s\n' "$input" | sudo -A "$HELPER" "$@" 2>&1)" || rc=$?
  fi
  if (( rc != 0 )) && grep -qiE "$SUDO_NEEDS_AUTH" <<<"$out"; then
    out="ERRO: sudo pede senha para $HELPER. Rode: sudo ./install/install-helpers.sh"
  fi
  if (( rc == 0 )); then echo "$out"; else echo "$out" >&2; fi
  return "$rc"
}

# PID do openvpn deste perfil, conferindo a linha de comando (o PID pode
# ter sido reaproveitado por outro processo).
running_pid() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  tr '\0' '\n' <"/proc/${pid}/cmdline" 2>/dev/null | grep -qxF -- "$REAL_CONF" || return 1
  echo "$pid"
}

do_connect() {
  local pid
  if pid="$(running_pid)"; then
    echo "Já em execução (PID ${pid})"
    return 0
  fi
  # Só as chaves do ultimatevpngui saem aqui; o helper valida o resto.
  grep -Ev '^[[:space:]]*(type|test_ips?)[[:space:]]*=' "$CONF_PATH" \
    | run_helper up "$KIND" "$ID" --log "$LOG_FILE"
}

do_disconnect() {
  run_helper down "$KIND" "$ID"
}

do_status() {
  local pid
  if pid="$(running_pid)"; then
    echo "CONNECTED ${pid}"
    return 0
  fi
  echo "DISCONNECTED"
  return 1
}

do_routes() {
  # Usa o "dev" declarado no .conf (ex.: "dev tun0" ou "dev tun") para
  # filtrar as rotas da interface; sem essa chave, mostra qualquer tun/tap.
  local dev_prefix out
  dev_prefix="$(grep -E '^\s*dev\s+' "$CONF_PATH" | head -n1 | awk '{print $2}' | tr -cd 'A-Za-z0-9_.-')"
  [[ -z "$dev_prefix" ]] && dev_prefix="(tun|tap)"
  out="$(ip route show 2>/dev/null | grep -E "dev ${dev_prefix}[0-9]*\b" || true)"
  if [[ -z "$out" ]]; then
    echo "(nenhuma rota encontrada para a interface '${dev_prefix}*')"
    return 0
  fi
  echo "$out"
}

case "$ACTION" in
  connect)    do_connect ;;
  disconnect) do_disconnect ;;
  status)     do_status ;;
  routes)     do_routes ;;
  *)
    echo "Ação inválida: $ACTION" >&2
    exit 3
    ;;
esac
