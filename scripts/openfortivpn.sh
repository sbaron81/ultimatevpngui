#!/usr/bin/env bash
# Plugin ultimatevpngui: openfortivpn
#
# Contrato:
#   openfortivpn.sh connect    <arquivo.conf>
#   openfortivpn.sh disconnect <arquivo.conf>
#   openfortivpn.sh status     <arquivo.conf>
#   openfortivpn.sh routes     <arquivo.conf>
#
# status imprime uma linha em stdout e retorna:
#   "CONNECTED <pid>" -> exit 0
#   "CONNECTING"      -> exit 2
#   "DISCONNECTED"    -> exit 1
#   erro                -> exit 3
#
# routes imprime a tabela de rotas relacionada à VPN (texto livre).
#
# Chaves aceitas no .conf (além das nativas do openfortivpn):
#   type = openfortivpn        (obrigatória, usada pelo ultimatevpngui)
#   saml = 1                   (1 = login SAML no navegador, --saml-login;
#                                0 = usuário/senha. Padrão: 1, que era o
#                                comportamento fixo de versões anteriores)
#   browser = google-chrome    (abre o fluxo SAML automaticamente, opcional;
#                                também aceito comentado: #browser = ...)
#   test_ip = 10.0.0.1         (opcional; um ou mais IPs para o botão
#                                "Testar conectividade" da GUI — pode repetir
#                                a linha ou usar uma lista separada por vírgula)
#   host = ...
#   port = ...
set -euo pipefail

# Binário: $OPENFORTIVPN_BIN, senão /usr/local/bin (compilado localmente),
# senão o do PATH (pacote da distribuição, /usr/bin/openfortivpn).
if [[ -n "${OPENFORTIVPN_BIN:-}" ]]; then
  OPENFORTI="$OPENFORTIVPN_BIN"
elif [[ -x /usr/local/bin/openfortivpn ]]; then
  OPENFORTI=/usr/local/bin/openfortivpn
else
  OPENFORTI="$(command -v openfortivpn || echo /usr/bin/openfortivpn)"
fi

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
# saml, browser, test_ip/test_ips). O openfortivpn tem parser estrito: uma chave
# desconhecida gera "Bad key" e aborta o parsing do restante do arquivo
# (perdendo host/port). Por isso geramos uma cópia sem essas chaves e
# passamos ELA para o binário real.
CLEAN_CONF="${STATE_DIR}/${PROFILE}.real.conf"

write_clean_conf() {
  grep -Ev '^[[:space:]]*(type|saml|browser|test_ips?)[[:space:]]*=' "$CONF_PATH" > "$CLEAN_CONF"
}

SAML="$(grep -E '^[[:space:]]*saml[[:space:]]*=' "$CONF_PATH" | head -n1 | cut -d'=' -f2- | xargs || true)"
case "${SAML,,}" in
  0|no|false|off) SAML=0; EXTRA_ARGS=() ;;
  *)              SAML=1; EXTRA_ARGS=(--saml-login) ;;
esac

# Executa um comando com privilégio sem travar esperando senha em terminal:
#  1) tenta sudo -n (requer NOPASSWD configurado no sudoers para o comando
#     específico — testado com `sudo -n -l`, não com `sudo -n true`, pois
#     o sudoers pode liberar só binários pontuais em vez de ALL)
#  2) se houver SUDO_ASKPASS configurado, usa sudo -A (prompt gráfico)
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

pids_for_conf() {
  pgrep -f -- "${OPENFORTI} -c ${CLEAN_CONF}" 2>/dev/null || true
}

open_saml_in_browser() {
  local browser host port url
  browser="$(grep -E '^\s*#?\s*browser\s*=' "$CONF_PATH" | head -n1 | cut -d'=' -f2- | xargs || true)"
  host="$(grep -E '^\s*host\s*=' "$CONF_PATH" | head -n1 | cut -d'=' -f2- | xargs || true)"
  port="$(grep -E '^\s*port\s*=' "$CONF_PATH" | head -n1 | cut -d'=' -f2- | xargs || true)"
  if [[ -n "$browser" && -n "$host" && -n "$port" ]]; then
    url="https://${host}:${port}/remote/saml/start?redirect=1"
    ("$browser" "$url" >/dev/null 2>&1 &) || true
  fi
}

do_connect() {
  local existing
  existing="$(pids_for_conf | tail -n1)"
  if [[ -n "$existing" ]]; then
    echo "$existing" > "$PID_FILE"
    echo "Já em execução (PID ${existing})"
    return 0
  fi

  write_clean_conf
  run_privileged "$OPENFORTI" -c "$CLEAN_CONF" "${EXTRA_ARGS[@]}" >>"$LOG_FILE" 2>&1 &
  disown || true

  sleep 2
  local real_pid
  real_pid="$(pids_for_conf | tail -n1)"
  if [[ -z "$real_pid" ]]; then
    echo "Não foi possível confirmar o início da VPN. Veja o log: $LOG_FILE" >&2
    return 1
  fi
  echo "$real_pid" > "$PID_FILE"
  [[ "$SAML" == 1 ]] && open_saml_in_browser
  echo "Conectando (PID ${real_pid})"
}

do_disconnect() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1; then
    run_privileged kill "$pid" || true
    sleep 1
  fi
  run_privileged pkill -f -- "${OPENFORTI} -c ${CLEAN_CONF}" || true
  rm -f "$PID_FILE"

  if [[ -n "$(pids_for_conf)" ]]; then
    echo "Processo ainda ativo; verifique permissões de sudo." >&2
    return 1
  fi
  echo "Desconectada"
}

do_status() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1; then
    echo "CONNECTED ${pid}"
    return 0
  fi
  local found
  found="$(pids_for_conf | tail -n1)"
  if [[ -n "$found" ]]; then
    echo "$found" > "$PID_FILE"
    echo "CONNECTED ${found}"
    return 0
  fi
  echo "DISCONNECTED"
  return 1
}

do_routes() {
  # openfortivpn sempre sobe um túnel ponto-a-ponto (ppp0, ppp1, ...).
  local out
  out="$(ip route show 2>/dev/null | grep -E 'dev ppp[0-9]+' || true)"
  if [[ -z "$out" ]]; then
    echo "(nenhuma rota via interface PPP encontrada)"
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
