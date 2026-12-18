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
#
# O openfortivpn roda como root pelo helper
# /usr/local/libexec/ultimatevpngui/vpn-process-helper.py (sudo NOPASSWD,
# instalado por install/install-helpers.sh), que aceita só as chaves
# conhecidas do openfortivpn e recusa pppd-plugin, pppd-log etc.
set -euo pipefail

HELPER=/usr/local/libexec/ultimatevpngui/vpn-process-helper.py
KIND=openfortivpn
# Navegadores que o plugin aceita abrir (a chave browser do perfil não pode
# apontar para um programa qualquer).
BROWSERS=(xdg-open firefox firefox-esr google-chrome google-chrome-stable chromium
          chromium-browser brave-browser microsoft-edge opera vivaldi)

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

# Versões antigas deixavam uma cópia legível do perfil (com a senha) e o
# PID aqui.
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

conf_value() {
  grep -E "^[[:space:]]*$1[[:space:]]*=" "$CONF_PATH" | head -n1 | cut -d'=' -f2- | xargs || true
}

SAML="$(conf_value saml)"
case "${SAML,,}" in
  0|no|false|off) SAML=0 ;;
  *)              SAML=1 ;;
esac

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

# PID do openfortivpn deste perfil, conferindo a linha de comando (o PID
# pode ter sido reaproveitado por outro processo).
running_pid() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  tr '\0' '\n' <"/proc/${pid}/cmdline" 2>/dev/null | grep -qxF -- "$REAL_CONF" || return 1
  echo "$pid"
}

open_saml_in_browser() {
  local browser host port url b allowed=0
  browser="$(grep -E '^\s*#?\s*browser\s*=' "$CONF_PATH" | head -n1 | cut -d'=' -f2- | xargs || true)"
  host="$(conf_value host)"
  port="$(conf_value port)"
  [[ -n "$browser" && -n "$host" && -n "$port" ]] || return 0
  for b in "${BROWSERS[@]}"; do [[ "$browser" == "$b" ]] && allowed=1; done
  if (( ! allowed )); then
    echo "[ultimatevpngui] Navegador '$browser' não está na lista permitida; usando xdg-open." >>"$LOG_FILE"
    browser=xdg-open
  fi
  url="https://${host}:${port}/remote/saml/start?redirect=1"
  ("$browser" "$url" >/dev/null 2>&1 &) || true
}

do_connect() {
  local pid args=(up "$KIND" "$ID" --log "$LOG_FILE")
  if pid="$(running_pid)"; then
    echo "Já em execução (PID ${pid})"
    return 0
  fi
  [[ "$SAML" == 1 ]] && args+=(--saml)
  # Só as chaves do ultimatevpngui saem aqui; o helper valida o resto.
  grep -Ev '^[[:space:]]*(type|saml|browser|test_ips?)[[:space:]]*=' "$CONF_PATH" \
    | run_helper "${args[@]}"
  [[ "$SAML" == 1 ]] && open_saml_in_browser
  return 0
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
