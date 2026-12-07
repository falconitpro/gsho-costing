#!/usr/bin/env bash
# D-279: сторож рабочего сервера — раз в минуту проверяет, что CRM отвечает; после 3 неудач подряд перезапускает backend и worker
# (данные не теряются, как при `up -d --force-recreate backend worker`) и сообщает администраторам и ЗГД в системе.
#
#   bash deploy/production/watchdog.sh install     # включить: задание cron раз в минуту (владелец, один раз)
#   bash deploy/production/watchdog.sh uninstall   # выключить
#   bash deploy/production/watchdog.sh status      # последние записи журнала
#   bash deploy/production/watchdog.sh run         # одна проверка (так его вызывает cron)
#
# Журнал: /var/log/gsho-watchdog.log. Не перезапускает чаще раза в 15 минут: если после перезапуска не помогло — только сообщает.
# Ничего не удаляет и базу не трогает; `docker compose down` не вызывает.
set -u
DIR="$(cd "$(dirname "$0")/../.." && pwd)"
STATE=/var/lib/gsho-watchdog
LOG=/var/log/gsho-watchdog.log
CRON=/etc/cron.d/gsho-watchdog
DC=(docker compose -f "$DIR/docker-compose.yml" -f "$DIR/docker-compose.prod.yml")
FAILS_TO_RESTART=3
RESTART_COOLDOWN=900

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

check() {
  # проверка изнутри контейнера backend: API отвечает и база доступна (не зависит от DNS, TLS и Caddy)
  timeout 20 "${DC[@]}" exec -T backend python -c "
import json, urllib.request, sys
r = json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=10))
sys.exit(0 if r.get('status') == 'ok' else 1)" >/dev/null 2>&1
}

site() {   # снаружи через Caddy: страница сайта отдаётся
  local host; host=$(grep -E '^[[:space:]]*CRM_DOMAIN=' "$DIR/.env" 2>/dev/null | head -1 | cut -d= -f2)
  [ -z "$host" ] && return 0
  curl -sk -o /dev/null -m 15 --resolve "$host:443:127.0.0.1" -w '%{http_code}' "https://$host/api/health" | grep -q '^200$'
}

run() {
  mkdir -p "$STATE"
  # D-309: идёт обновление (autoupdate.sh) — backend пересобирается, не мешаем; отметка старше 70 минут не учитывается
  if [ -n "$(find /run/gsho-update.running -mmin -70 2>/dev/null)" ]; then echo 0 > "$STATE/fails"; return 0; fi
  local fails; fails=$(cat "$STATE/fails" 2>/dev/null || echo 0)
  if check && site; then
    if [ "$fails" -ge "$FAILS_TO_RESTART" ]; then
      log "восстановилось после $fails неудачных проверок"
      "${DC[@]}" exec -T backend python -m scripts.prod_init notify --text "Сторож сервера: CRM снова отвечает (было $fails неудачных проверок подряд)" >/dev/null 2>&1
    fi
    echo 0 > "$STATE/fails"
    return 0
  fi
  fails=$((fails + 1)); echo "$fails" > "$STATE/fails"
  log "проверка не прошла ($fails подряд)"
  [ "$fails" -lt "$FAILS_TO_RESTART" ] && return 0
  local last now; last=$(cat "$STATE/last_restart" 2>/dev/null || echo 0); now=$(date +%s)
  if [ $((now - last)) -lt "$RESTART_COOLDOWN" ]; then
    log "перезапуск недавно уже был — жду, нужен разбор (docker compose logs backend)"
    return 0
  fi
  log "перезапуск backend и worker"
  "${DC[@]}" logs --tail=200 backend > "$STATE/backend-before-restart.log" 2>&1
  echo "$now" > "$STATE/last_restart"
  "${DC[@]}" up -d --force-recreate backend worker >> "$LOG" 2>&1
  sleep "${WATCHDOG_SLEEP:-25}"
  "${DC[@]}" exec -T backend python -m scripts.prod_init notify --text "Сторож сервера: CRM не отвечала $fails мин, backend и worker перезапущены. Журнал до перезапуска: $STATE/backend-before-restart.log" >/dev/null 2>&1
}

case "${1:-run}" in
  install)
    echo "* * * * * root /usr/bin/env bash $DIR/deploy/production/watchdog.sh run >/dev/null 2>&1" > "$CRON"
    chmod 644 "$CRON"; touch "$LOG"; mkdir -p "$STATE"
    echo "Сторож включён: проверка раз в минуту, журнал $LOG";;
  uninstall) rm -f "$CRON"; echo "Сторож выключен";;
  status) tail -n 20 "$LOG" 2>/dev/null || echo "журнала ещё нет"; echo "неудач подряд: $(cat "$STATE/fails" 2>/dev/null || echo 0)";;
  run) run;;
  *) echo "использование: $0 install|uninstall|status|run"; exit 2;;
esac
