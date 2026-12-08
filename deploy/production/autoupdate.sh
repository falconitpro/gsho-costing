#!/usr/bin/env bash
# D-310 (08.12.2026): владелец решил автообновление НЕ включать — install без нового решения владельца не запускать.
# D-309: автообновление РАБОЧЕГО сервера по решению владельца 07.12.2026 («Сервер сам раз в несколько минут проверяет ветку
# verified и запускает update.sh с резервной копией»).
#
#   sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh install     # включить: cron раз в 5 минут (владелец, один раз)
#   sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh uninstall   # выключить
#   sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh status      # последние записи журнала
#   sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh run         # одна проверка (так его вызывает cron)
#
# Ставит только ПРОВЕРЕННУЮ версию (ветка verified, D-158) через update.sh --yes: копия в Yandex Object Storage → версия → проверка.
# Без успешной копии ничего не меняется (так устроен update.sh). UNVERIFIED не используется никогда.
# Новые SQL-миграции (D-019) по умолчанию НЕ применяются автоматически: версия ждёт ручного запуска update.sh,
# администраторам и ЗГД приходит сообщение в системе. Разрешить и миграции: AUTOUPDATE_MIGRATIONS=yes в /etc/gsho/autoupdate.env.
# Пауза без выключения: sudo touch /etc/gsho/autoupdate.pause (снять — удалить файл).
# Неудачная версия повторно не ставится (отметка в $STATE/failed-<коммит>) — до ручного разбора или следующей версии.
set -u
DIR="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="${GSHO_AU_STATE:-/var/lib/gsho-autoupdate}"
LOG="${GSHO_AU_LOG:-/var/log/gsho-autoupdate.log}"
CRON=/etc/cron.d/gsho-autoupdate
CONF="${GSHO_AU_CONF:-/etc/gsho/autoupdate.env}"
PAUSE="${GSHO_AU_PAUSE:-/etc/gsho/autoupdate.pause}"
RUNNING="${GSHO_AU_RUNNING:-/run/gsho-update.running}"   # пока идёт обновление, сторож (watchdog.sh) не перезапускает backend
DC=(docker compose -f "$DIR/docker-compose.yml" -f "$DIR/docker-compose.prod.yml")

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
notify() { timeout 60 "${DC[@]}" exec -T backend python -m scripts.prod_init notify --text "$1" >/dev/null 2>&1 9>&- || true; }
short() { git -C "$DIR" rev-parse --short "$1" 2>/dev/null; }

run() {
  mkdir -p "$STATE"
  [ -e "$PAUSE" ] && exit 0
  exec 9>"$STATE/lock"; flock -w 10 9 || exit 0   # предыдущий запуск ещё идёт
  cd "$DIR" || exit 0
  # 9>&- — блокировку держит только этот скрипт: фоновые процессы git (auto gc) не должны её унаследовать
  timeout 120 git fetch -q origin main verified 2>/dev/null 9>&- || exit 0   # GitHub недоступен — попробуем через 5 минут
  git rev-parse -q --verify origin/verified >/dev/null || exit 0
  local cur new; cur=$(git rev-parse HEAD); new=$(git rev-parse origin/verified)
  [ "$cur" = "$new" ] && exit 0
  git merge-base --is-ancestor "$new" "$cur" && exit 0           # на сервере уже новее (поставлено вручную)
  [ -e "$STATE/failed-$new" ] && exit 0                          # эта версия уже не встала — ждёт разбора
  local mig=no; [ -r "$CONF" ] && mig=$(sed -n 's/^AUTOUPDATE_MIGRATIONS=//p' "$CONF" | tail -1)
  local sql; sql=$(git diff --name-only --diff-filter=AMD "$cur" "$new" -- backend/migrations | grep '\.sql$' || true)
  if [ -n "$sql" ] && [ "$mig" != "yes" ]; then
    if [ ! -e "$STATE/waiting-$new" ]; then
      touch "$STATE/waiting-$new"
      log "$(short "$cur") → $(short "$new"): есть изменения базы ($(echo "$sql" | xargs -n1 basename | tr '\n' ' ')) — жду ручного запуска update.sh"
      notify "Автообновление: версия $(short "$new") меняет базу — нужен ручной запуск: sudo bash $DIR/deploy/production/update.sh"
    fi
    exit 0
  fi
  log "обновление $(short "$cur") → $(short "$new")"
  touch "$RUNNING"
  local rc=0
  timeout 3600 bash "$DIR/deploy/production/update.sh" --yes >> "$LOG" 2>&1 9>&- || rc=$?
  rm -f "$RUNNING"
  if [ "$rc" = 0 ] && [ "$(git rev-parse HEAD)" = "$new" ]; then
    log "готово: $(short "$new")"
    rm -f "$STATE"/failed-* "$STATE"/waiting-*
    return 0
  fi
  touch "$STATE/failed-$new"
  log "НЕ ВЫШЛО (код $rc): $(short "$new"), на сервере $(short HEAD). Повторно эту версию не ставлю — нужен разбор"
  notify "Автообновление: версия $(short "$new") не установлена (код $rc). Журнал: $LOG. Сейчас на сервере $(short HEAD)."
}

case "${1:-run}" in
  install)
    mkdir -p "$STATE" /etc/gsho; touch "$LOG"
    echo "*/5 * * * * root /usr/bin/env bash $DIR/deploy/production/autoupdate.sh run >/dev/null 2>&1" > "$CRON"
    chmod 644 "$CRON"
    echo "Автообновление включено: проверка ветки verified раз в 5 минут, журнал $LOG";;
  uninstall) rm -f "$CRON"; echo "Автообновление выключено (ручной update.sh работает как раньше)";;
  status)
    [ -e "$CRON" ] && echo "включено" || echo "выключено"; [ -e "$PAUSE" ] && echo "на паузе ($PAUSE)"
    echo "на сервере: $(short HEAD), проверенная: $(git -C "$DIR" rev-parse --short origin/verified 2>/dev/null)"
    tail -n 20 "$LOG" 2>/dev/null || echo "журнала ещё нет";;
  run) run;;
  *) echo "использование: $0 install|uninstall|status|run"; exit 2;;
esac
