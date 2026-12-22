#!/usr/bin/env bash
# shellcheck disable=SC2086   # списки файлов SQL намеренно разворачиваются по словам: в именах нет пробелов
# Обновление РАБОЧЕГО сервера. Запускать вручную, после того как версия проверена на стенде:
#   sudo bash /opt/gsho-costing/deploy/production/update.sh          # показать, что изменится, и спросить подтверждение
#   sudo bash /opt/gsho-costing/deploy/production/update.sh --yes    # без вопроса
# Ставится только ПРОВЕРЕННАЯ версия (D-158): ветка origin/verified — последний коммит main, прошедший в CI все проверки
# (backend, сборка, интерфейс по ролям, сквозные сценарии, автоматическая приёмка). Непроверенную — только явно:
#   sudo UNVERIFIED="причина" bash /opt/gsho-costing/deploy/production/update.sh   # причина пишется в /var/log/gsho-unverified-deploys.log
# Порядок: копия в Yandex Object Storage → новые SQL из backend/migrations → новая версия → проверка.
# Без успешной копии ничего не меняется. Автообновление (autoupdate.sh, D-309) не включено — решение владельца 08.12.2026 (D-310).
set -euo pipefail
export LC_ALL=C
cd "${GSHO_DIR:-/opt/gsho-costing}"
# Один lock для ручного запуска, автозапуска и повторной финальной проверки.
# flock --close держит его в родительском процессе, но не передаёт docker/git и их потомкам.
STATE_DIR="${GSHO_UPDATE_STATE_DIR:-/var/lib/gsho-production-update}"
LOCK="${GSHO_UPDATE_LOCK_FILE:-/run/lock/gsho-production-update.lock}"
export GSHO_UPDATE_LOG="${GSHO_UPDATE_LOG:-/var/log/gsho-production-update.log}"
PENDING="$STATE_DIR/pending"
if [ "${GSHO_UPDATE_LOCK_HELD:-}" != 1 ]; then
  (umask 077; mkdir -p "$STATE_DIR"; touch "$LOCK" "$GSHO_UPDATE_LOG")
  if flock -n -E 75 --close "$LOCK" env GSHO_UPDATE_LOCK_HELD=1 bash "$PWD/deploy/production/update.sh" "$@"; then
    exit 0
  else
    rc=$?
    [ "$rc" != 75 ] || echo "ОСТАНОВЛЕНО: другое обновление уже выполняется (или занята блокировка $LOCK)" >&2
    exit "$rc"
  fi
fi
log_step() {
  local line
  line="$(date '+%F %T %z') $*"
  printf '%s\n' "$line"
  printf '%s\n' "$line" >> "$GSHO_UPDATE_LOG"
}
trap 'rc=$?; if [ "$rc" != 0 ]; then log_step "ОСТАНОВЛЕНО: код $rc; если есть $PENDING, не повторяйте миграции автоматически." || true; fi' EXIT
log_step "== обновление CRM (${1:-ручное})"
YES=""; [ "${1:-}" = "--yes" ] && YES=1
DC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
BIN="${GSHO_BACKUP_BIN:-/usr/local/sbin/gsho-backup.sh}"
sum_of() { if [ -f "$1" ]; then sha256sum < "$1" | cut -c1-64; fi; }
SELF_SUM="$(sum_of deploy/production/update.sh)"
check_api() {
  # Проверка не читает stdin (COM-консоль может удерживать его открытым).
  # -k завершает также клиент Compose, который не вышел по SIGTERM.
  timeout -k 5s 20s "${DC[@]}" exec -T --interactive=false backend python -c '
import json, sys, urllib.request
with urllib.request.urlopen("http://localhost:8000/api/health", timeout=10) as response:
    data = json.load(response)
sys.exit(0 if data.get("status") == "ok" and data.get("database") == "ok" and data.get("version") == sys.argv[1] else 1)
' "$1" </dev/null >/dev/null 2>&1
}
require_current_health() {
  local expected
  expected="$(git rev-parse --short HEAD)"
  log_step "== проверка API, базы и версии $expected"
  if ! check_api "$expected"; then
    log_step "API/база или версия $expected не подтверждены. Проверьте контейнеры и /api/health."
    return 1
  fi
  log_step "Готовность API и базы, версия $expected — подтверждены"
}
# Отметка создаётся ДО первого изменения БД/кода, а не после него.
# Если процесс прервётся, не следует полагаться на HEAD для повторного применения SQL.
write_pending() {
  local tmp
  tmp="$(mktemp "$STATE_DIR/pending.XXXXXX")"
  printf '%s %s\n' "$CUR" "$NEW" > "$tmp"
  mv -f "$tmp" "$PENDING"
  # Сначала сбрасываем отметку на диск, затем разрешаем изменения БД.
  sync
}
check_pending_target() {
  local from target rest
  if [ -e "$PENDING" ]; then
    if ! read -r from target rest < "$PENDING" || [ -z "$from" ] || [ -z "$target" ] || [ -n "${rest:-}" ]; then
      log_step "ОСТАНОВЛЕНО: повреждена отметка $PENDING; требуется ручной разбор."
      return 1
    fi
    if [ "$target" != "$(git rev-parse HEAD)" ]; then
      log_step "ОСТАНОВЛЕНО: начат переход $from → $target, но HEAD не совпадает с целью. Не повторяйте SQL и не удаляйте отметку без проверки базы/резервной копии."
      return 1
    fi
  fi
}

# Шаги после установки новой версии: антивирус, скрипты копии, размер пакетов, проверка.
# `update.sh --after-deploy` — только эти шаги (так их вызывает предыдущая версия скрипта после установки новой, D-333).
after_deploy() {
  log_step "== антивирус"   # после пересборки clamd 1–2 мин загружает базы; пока он не готов, загрузки файлов получают 503 (D-068)
  local CID H i scanner_ok=1
  if ! CID="$(timeout -k 5s 15s "${DC[@]}" --profile scanner ps -q clamav </dev/null 2>/dev/null)"; then
    log_step "ОСТАНОВЛЕНО: не удалось проверить контейнер антивируса."
    return 1
  fi
  if [ -n "$CID" ]; then
    for i in $(seq 1 "${GSHO_SCANNER_WAIT:-60}"); do
      H="$(timeout -k 5s 15s docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$CID" </dev/null 2>/dev/null || echo unknown)"
      if timeout -k 2s 10s "${DC[@]}" exec -T --interactive=false backend python -c "from app.core.config import get_settings as g; from app.services.file_scanner import version as v; s=g(); v(s.clamd_host, s.clamd_port, 5)" </dev/null >/dev/null 2>&1; then
        log_step "  антивирус отвечает (попытка $i; состояние контейнера: $H)"; break
      fi
      log_step "  ожидание антивируса: попытка $i/${GSHO_SCANNER_WAIT:-60} (состояние: $H)"
      if [ "$i" = "${GSHO_SCANNER_WAIT:-60}" ]; then
        log_step "  ВНИМАНИЕ: антивирус не ответил — файлы не принимаются; см. deploy/clamav/install.md «Антивирус не отвечает»"
        scanner_ok=0
        break
      fi
      sleep 5
    done
  else
    echo "  контейнер антивируса не найден"
  fi
  log_step "== резервное копирование: версия скриптов"   # D-152: исправления скриптов копии доходят до сервера с обычным обновлением
  upd=0
  install_if_changed() {   # $1 — файл из репозитория, $2 — установленный, $3 — права
    if [ -f "$1" ] && [ -f "$2" ] && ! cmp -s "$1" "$2"; then
      if install -m "$3" "$1" "$2"; then echo "  обновлён $2"; upd=1; else echo "  ВНИМАНИЕ: не удалось обновить $2 — установите вручную (deploy/backup/install.md)"; fi
    fi
  }
  install_if_changed deploy/backup/gsho-backup.sh "$BIN" 0750
  install_if_changed deploy/backup/gsho-backup-status.sh /usr/local/sbin/gsho-backup-status.sh 0750
  for u in deploy/backup/*.service deploy/backup/*.timer; do install_if_changed "$u" "/etc/systemd/system/$(basename "$u")" 0644; done
  if [ "$upd" = 1 ]; then systemctl daemon-reload 2>/dev/null || true; else echo "  без изменений"; fi
  log_step "== размер пакетов (D-332)"   # повторный запуск безопасен: правила заменяются, а не дублируются
  if [ "${GSHO_SKIP_MSS:-}" = "" ]; then bash deploy/production/mss-clamp.sh apply 2>&1 | sed 's/^/  /' || echo "  ВНИМАНИЕ: ограничение MSS не включено — deploy/production/mss-clamp.sh apply"; fi
  log_step "== итоговая проверка"
  timeout -k 5s 120s "${DC[@]}" exec -T --interactive=false backend python -m scripts.prod_init check </dev/null 2>&1 | tee -a "$GSHO_UPDATE_LOG"
  [ "$scanner_ok" = 1 ]
}
finish_after_deploy() {
  check_pending_target
  require_current_health
  after_deploy
  require_current_health
  # Удаляем отметку только после всех обязательных проверок.
  rm -f "$PENDING"
  log_step "ИТОГ: обновление завершено, версия $(git rev-parse --short HEAD)"
}
if [ "${1:-}" = "--after-deploy" ]; then
  log_step "== продолжение только проверок после установки (SQL/сборка не выполняются)"
  finish_after_deploy
  exit 0
fi
if [ -e "$PENDING" ]; then
  log_step "ОСТАНОВЛЕНО: обнаружено незавершённое обновление ($PENDING). Для установленной и отвечающей версии выполните update.sh --after-deploy; если HEAD не совпадает с целью или API не отвечает, требуется ручной разбор. SQL повторно не применяется."
  exit 1
fi

log_step "== проверка доступной версии"
timeout -k 5s 120s git fetch -q origin main </dev/null
timeout -k 5s 120s git fetch -q origin verified </dev/null 2>/dev/null || true
CUR="$(git rev-parse HEAD)"; MAIN="$(git rev-parse origin/main)"
if [ -n "${UNVERIFIED:-}" ]; then
  NEW="$MAIN"
  echo "ВНИМАНИЕ: ставится версия БЕЗ проверки CI ($(git rev-parse --short "$NEW")). Причина: $UNVERIFIED"
  printf '%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$(git rev-parse --short "$CUR")" "$(git rev-parse --short "$NEW")" "$UNVERIFIED" >> "${GSHO_UNVERIFIED_LOG:-/var/log/gsho-unverified-deploys.log}"
elif git rev-parse -q --verify origin/verified >/dev/null; then
  NEW="$(git rev-parse origin/verified)"
  if [ "$NEW" != "$MAIN" ]; then
    echo "В main есть версии, ещё не прошедшие проверку CI (или не прошедшие её):"
    git log --oneline --no-merges "$NEW..$MAIN" | sed 's/^/  /' | head -20
    echo "Ставится последняя проверенная: $(git rev-parse --short "$NEW"). Статус проверок: https://github.com/falconitpro/gsho-costing/actions"
  fi
  if [ "$CUR" != "$NEW" ] && git merge-base --is-ancestor "$NEW" "$CUR"; then
    echo "На сервере уже версия новее проверенной ($(git rev-parse --short "$CUR")) — ничего не делаю."; exit 0
  fi
else
  echo "ОСТАНОВЛЕНО: нет отметки проверенной версии (ветка verified). Дождитесь зелёного CI на main или запустите с UNVERIFIED=\"причина\"." >&2
  exit 1
fi
if [ "$CUR" = "$NEW" ]; then
  # Равенство git-версий не гарантирует, что контейнеры были успешно собраны и запущены.
  EXPECTED_SHA="$(git rev-parse --short HEAD)"
  if ! check_api "$EXPECTED_SHA"; then
    echo "Код уже выбран ($EXPECTED_SHA), но готовность API, базы или версия не подтверждены. Проверьте контейнеры и /api/health: повторное применение SQL не выполнялось." >&2
    exit 1
  fi
  log_step "Обновлений нет: $EXPECTED_SHA — готовность подтверждена"; exit 0
fi

echo "Изменения $(git rev-parse --short "$CUR") → $(git rev-parse --short "$NEW"):"
git log --oneline --no-merges "$CUR..$NEW" | sed 's/^/  /'
NEW_SQL="$(git diff --name-only --diff-filter=A "$CUR" "$NEW" -- backend/migrations | grep '\.sql$' || true)"
CHANGED_SQL="$(git diff --name-only --diff-filter=MD "$CUR" "$NEW" -- backend/migrations | grep '\.sql$' || true)"
if [ -n "$CHANGED_SQL" ]; then
  echo "ОСТАНОВЛЕНО: изменены уже применённые SQL-файлы — это нужно разобрать вручную:" >&2
  printf '  %s\n' $CHANGED_SQL >&2
  exit 1
fi
if [ -n "$NEW_SQL" ]; then echo "Новые изменения базы:"; printf '  %s\n' $NEW_SQL; else echo "Изменений базы нет."; fi

if [ ! -x "$BIN" ]; then
  echo "ОСТАНОВЛЕНО: резервное копирование не установлено ($BIN) — рабочий сервер без копии не обновляется (deploy/backup/install.md)" >&2
  exit 1
fi
if [ -z "$YES" ]; then
  read -r -p "Сделать копию и обновить? Введите «да»: " ANSWER
  [ "$ANSWER" = "да" ] || { echo "Отменено, ничего не изменено."; exit 0; }
fi

log_step "== копия перед обновлением $(git rev-parse --short "$CUR") → $(git rev-parse --short "$NEW")"
# настройки копии — из того же файла, что у ежедневной копии по расписанию (systemd читает его так же, как gsho-backup.service)
ENV_FILE="${BACKUP_ENV_FILE:-/etc/gsho/backup.env}"
backup() {
  if [ -z "${RESTIC_REPOSITORY:-}" ] && [ -f "$ENV_FILE" ] && command -v systemd-run >/dev/null; then
    systemd-run --quiet --pipe --wait --collect -p EnvironmentFile="$ENV_FILE" -p Environment=HOME=/root "$BIN" --reason=pre_deploy </dev/null
  else
    "$BIN" --reason=pre_deploy </dev/null
  fi
}
rc=0; backup || rc=$?
if [ "$rc" = 75 ]; then sleep "${GSHO_BACKUP_RETRY_SLEEP:-60}"; rc=0; backup || rc=$?; fi
if [ "$rc" != 0 ]; then echo "ОСТАНОВЛЕНО: копия не создана (код $rc) — ничего не изменено" >&2; exit 1; fi

log_step "Копия перед обновлением создана; фиксирую начало изменений"
write_pending
if [ -n "$NEW_SQL" ]; then
  log_step "== изменения базы"
  for f in $NEW_SQL; do
    log_step "  применение $(basename "$f")"
    git show "$NEW:$f" | "${DC[@]}" exec -T db psql -U gsho -d gsho -v ON_ERROR_STOP=1 -q >/dev/null
    log_step "  $(basename "$f"): ok"
  done
fi

log_step "== новая версия"
DEPLOY_REF="$NEW" BACKUP_REQUIRED=false bash deploy/deploy-remote.sh    # копия уже сделана выше; ставится ровно выбранная версия
# D-333: шаги после установки выполняет НОВАЯ версия этого скрипта — иначе bash доисполняет старую, уже прочитанную
if [ -f deploy/production/update.sh ] && [ "$(sum_of deploy/production/update.sh)" != "$SELF_SUM" ]; then
  log_step "update.sh обновлён — шаги после установки выполняет новая версия"
  exec bash deploy/production/update.sh --after-deploy
fi
finish_after_deploy
