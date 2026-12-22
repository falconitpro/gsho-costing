#!/usr/bin/env bash
# Вызывается GitHub Actions по SSH (или autodeploy.sh) после зелёных тестов: обновить код и пересобрать изменившиеся сервисы.
#
# Копия перед обновлением (docs/operations/03 §9): при BACKUP_REQUIRED=true в /etc/gsho/deploy.env деплой сначала делает
# зашифрованную копию в Yandex Object Storage и останавливается ДО git reset/сборки, если копия не удалась.
# До прохождения restore gate флаг не задан — деплой работает как раньше и не блокируется отсутствием настройки.
# Миграции здесь не запускаются (D-019): их применяет владелец вручную после копии и репетиции.
set -euo pipefail
cd "${GSHO_DIR:-/opt/gsho-costing}"
DC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
log_step() {
  local line
  line="$(date '+%F %T %z') $*"
  printf '%s\n' "$line"
  if [ -n "${GSHO_UPDATE_LOG:-}" ]; then printf '%s\n' "$line" >> "$GSHO_UPDATE_LOG"; fi
}

# D-333: после git reset продолжает НОВАЯ версия этого скрипта (exec), а не старая, уже прочитанная bash:
# изменения сборки и перезапуска доходят до сервера с тем же обновлением. Новая версия получает GSHO_DEPLOY_STAGE=after_reset
# и пропускает копию и git (они уже сделаны).
sum_of() { if [ -f "$1" ]; then sha256sum < "$1" | cut -c1-64; fi; }
if [ "${GSHO_DEPLOY_STAGE:-}" = "after_reset" ]; then
  CADDY_BEFORE="${GSHO_CADDY_BEFORE:-}"
else
DEPLOY_ENV="${GSHO_DEPLOY_ENV:-/etc/gsho/deploy.env}"
BACKUP_REQUIRED="${BACKUP_REQUIRED:-}"
if [ -z "$BACKUP_REQUIRED" ] && [ -r "$DEPLOY_ENV" ]; then
  BACKUP_REQUIRED="$(sed -n 's/^BACKUP_REQUIRED=//p' "$DEPLOY_ENV" | tail -1)"
fi
if [ "${BACKUP_REQUIRED:-false}" = "true" ]; then
  echo "pre-deploy: копия в Yandex Object Storage…"
  BIN="${GSHO_BACKUP_BIN:-/usr/local/sbin/gsho-backup.sh}"
  if [ "$(id -u)" = 0 ]; then BK=("$BIN" --reason=pre_deploy); else BK=(sudo -n "$BIN" --reason=pre_deploy); fi
  rc=0; "${BK[@]}" || rc=$?
  if [ "$rc" = 75 ]; then   # идёт ежедневная копия — дождаться её и повторить один раз
    sleep "${GSHO_BACKUP_RETRY_SLEEP:-60}"; rc=0; "${BK[@]}" || rc=$?
  fi
  if [ "$rc" != 0 ]; then
    echo "pre-deploy: копия НЕ создана (код $rc) — обновление остановлено, стенд не изменён" >&2
    exit 1
  fi
fi

# D-158: рабочий сервер передаёт проверенную версию (DEPLOY_REF = коммит ветки verified); тестовый стенд — origin/main
REF="${DEPLOY_REF:-origin/main}"
CADDY_BEFORE="$(sum_of deploy/Caddyfile)"; SELF_BEFORE="$(sum_of deploy/deploy-remote.sh)"
timeout -k 5s 120s git fetch -q origin main </dev/null
timeout -k 5s 120s git fetch -q origin verified </dev/null 2>/dev/null || true
git reset -q --hard "$REF"
if [ -f deploy/deploy-remote.sh ] && [ "$(sum_of deploy/deploy-remote.sh)" != "$SELF_BEFORE" ]; then
  echo "deploy-remote.sh обновлён — продолжает новая версия"
  GSHO_DEPLOY_STAGE=after_reset GSHO_CADDY_BEFORE="$CADDY_BEFORE" exec bash deploy/deploy-remote.sh
fi
fi
EXPECTED_SHA="$(git rev-parse --short HEAD)"
export VITE_RELEASE="$EXPECTED_SHA"  # версия статического frontend для диагностик загрузки чанков
if [ -d backend ]; then printf '%s\n' "$EXPECTED_SHA" > backend/VERSION; fi   # D-309: версия в /api/health
# антивирус (deploy/clamav): если владелец его уже запустил — пересобираем вместе с остальными; сам деплой его не включает
SERVICES=(backend worker frontend caddy); PROFILE=()   # worker — фоновые задания (D-143)
SCANNER_CID="$(timeout -k 5s 15s "${DC[@]}" --profile scanner ps -q clamav </dev/null)"
if [ -n "$SCANNER_CID" ]; then
  SERVICES+=(clamav); PROFILE=(--profile scanner)
fi
# D-299: приёмник писем tasks@dobrov.pro (deploy/production/mx-setup.sh) — так же: только если владелец его уже включил
MX_CID="$(timeout -k 5s 15s "${DC[@]}" --profile mx ps -q mx </dev/null)"
if [ -n "$MX_CID" ]; then
  SERVICES+=(mx); PROFILE+=(--profile mx)
fi
log_step "== сборка и запуск контейнеров (версия $EXPECTED_SHA)"
"${DC[@]}" ${PROFILE[@]+"${PROFILE[@]}"} up -d --build "${SERVICES[@]}" </dev/null
# D-333: Caddyfile смонтирован файлом. git заменяет файл новым, а работающий контейнер видит прежний — reload его не подхватывает.
# Caddyfile изменился → перезапуск caddy (несколько секунд без ответа, данные и сессии не теряются); иначе — reload
# (подхватывает сертификаты в каталоге deploy/caddy-tls).
if [ "$(sum_of deploy/Caddyfile)" != "$CADDY_BEFORE" ]; then
  echo "Caddyfile изменён — перезапуск caddy"
  "${DC[@]}" restart caddy </dev/null >/dev/null
else
  log_step "== обновление конфигурации Caddy"
  timeout -k 5s 30s "${DC[@]}" exec -T --interactive=false caddy caddy reload --config /etc/caddy/Caddyfile </dev/null >/dev/null 2>&1 || log_step "ВНИМАНИЕ: Caddy reload не подтверждён"
fi
# Нельзя объявлять успех, если запущена старая версия или база недоступна.
healthy=0
for i in $(seq 1 "${GSHO_HEALTH_ATTEMPTS:-30}"); do
  log_step "== готовность API/БД и версии $EXPECTED_SHA: попытка $i/${GSHO_HEALTH_ATTEMPTS:-30}"
  if timeout -k 5s 20s "${DC[@]}" exec -T --interactive=false backend python -c '
import json, sys, urllib.request
with urllib.request.urlopen("http://localhost:8000/api/health", timeout=10) as response:
    data = json.load(response)
sys.exit(0 if data.get("status") == "ok" and data.get("database") == "ok" and data.get("version") == sys.argv[1] else 1)
' "$EXPECTED_SHA" </dev/null >/dev/null 2>&1; then
    healthy=1; break
  fi
  log_step "  готовность пока не подтверждена (ошибка или тайм-аут)"
  if [ "$i" != "${GSHO_HEALTH_ATTEMPTS:-30}" ]; then sleep "${GSHO_HEALTH_RETRY_SLEEP:-3}"; fi
done
if [ "$healthy" != 1 ]; then
  echo "ОБНОВЛЕНИЕ НЕ ПОДТВЕРЖДЕНО: API/база или версия $EXPECTED_SHA не прошли проверку. Код уже сменён; проверьте docker compose ps, журналы backend и /api/health. Автоматического отката нет." >&2
  exit 1
fi
log_step "Готовность API и базы, версия $EXPECTED_SHA — подтверждены"
# демо-данные — только на стенде с APP_ENV=dev; в рабочем режиме (APP_ENV=prod) seed не запускается (03 §9)
if timeout -k 5s 20s "${DC[@]}" exec -T --interactive=false backend python -c "import sys; from app.core.config import get_settings; sys.exit(0 if get_settings().is_dev else 1)" </dev/null >/dev/null 2>&1; then
  "${DC[@]}" exec -T --interactive=false backend python -m scripts.seed </dev/null >/dev/null || true
fi
log_step "== очистка неиспользуемых образов"
timeout -k 5s 60s docker image prune -f </dev/null >/dev/null || log_step "ВНИМАНИЕ: очистка образов не завершена"
log_step "deployed $(git rev-parse --short HEAD)"
