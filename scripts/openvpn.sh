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
set -euo pipefail

OPENVPN_BIN="${OPENVPN_BIN:-/usr/sbin/openvpn}"

ACTION="${1:-}"
CONF_PATH="${2:-}"

if [[ -z "$ACTION" || -z "$CONF_PATH" ]]; then
  echo "Uso: $0 {connect|disconnect|status} <arquivo.conf>" >&2
  exit 3
fi
[[ -f "$CONF_PATH" ]] || { echo "ERRO: conf não encontrado: $CONF_PATH" >&2; exit 3; }

PROFILE="$(basename "$CONF_PATH" .conf)"
PLUGIN_NAME="$(basename "$0" .sh)"

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/ultimatevpngui/${PLUGIN_NAME}"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/ultimatevpngui/${PLUGIN_NAME}"
mkdir -p "$STATE_DIR" "$DATA_DIR"

PID_FILE="${STATE_DIR}/${PROFILE}.pid"
LOG_FILE="${DATA_DIR}/${PROFILE}.log"

# O .conf do perfil também carrega chaves só do ultimatevpngui (type,
# test_ip/test_ips), que o parser estrito do OpenVPN não reconhece e trata
# como erro fatal. Por isso geramos uma cópia sem essas chaves e passamos
# ELA para o binário real.
CLEAN_CONF="${STATE_DIR}/${PROFILE}.real.conf"

write_clean_conf() {
  grep -Ev '^[[:space:]]*(type|test_ips?)[[:space:]]*=' "$CONF_PATH" > "$CLEAN_CONF"
}

run_privileged() {
  if sudo -n -l -- "$1" >/dev/null 2>&1; then
    sudo -n "$@"
  elif [[ -n "${SUDO_ASKPASS:-}" ]]; then
    sudo -A "$@"
  else
    echo "ERRO: sudo requer senha para '$1' e nenhum SUDO_ASKPASS está configurado." >&2
    echo "Configure NOPASSWD para $1 no sudoers, ou defina SUDO_ASKPASS." >&2
    return 1
  fi
}

do_connect() {
  if [[ -s "$PID_FILE" ]] && ps -p "$(cat "$PID_FILE")" >/dev/null 2>&1; then
    echo "Já em execução (PID $(cat "$PID_FILE"))"
    return 0
  fi
  rm -f "$PID_FILE"
  write_clean_conf

  # --daemon + --writepid: o próprio openvpn sobe em background e grava o PID.
  run_privileged "$OPENVPN_BIN" --config "$CLEAN_CONF" --daemon \
    --writepid "$PID_FILE" --log "$LOG_FILE"

  sleep 2
  if [[ -s "$PID_FILE" ]]; then
    echo "Conectando (PID $(cat "$PID_FILE"))"
  else
    echo "Não foi possível confirmar o início da VPN. Veja o log: $LOG_FILE" >&2
    return 1
  fi
}

do_disconnect() {
  if [[ -s "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE")"
    if ps -p "$pid" >/dev/null 2>&1; then
      run_privileged kill "$pid" || true
      sleep 1
    fi
  fi
  rm -f "$PID_FILE"
  echo "Desconectada"
}

do_status() {
  if [[ -s "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE")"
    if ps -p "$pid" >/dev/null 2>&1; then
      echo "CONNECTED ${pid}"
      return 0
    fi
  fi
  echo "DISCONNECTED"
  return 1
}

do_routes() {
  # Usa o "dev" declarado no .conf (ex.: "dev tun0" ou "dev tun") para
  # filtrar as rotas da interface; sem essa chave, mostra qualquer tun/tap.
  local dev_prefix out
  dev_prefix="$(grep -E '^\s*dev\s+' "$CONF_PATH" | head -n1 | awk '{print $2}')"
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
