#!/usr/bin/env bash
# D-299: приёмник писем tasks@dobrov.pro → раздел CRM «Задачи» (контейнер mx, SMTP :25). Запускает владелец на рабочем сервере.
#
#   sudo bash deploy/production/mx-setup.sh enable     # включить: сертификат для inbox.dobrov.pro через Caddy + запуск приёмника
#   sudo bash deploy/production/mx-setup.sh status     # состояние, последние записи журнала, очередь писем
#   sudo bash deploy/production/mx-setup.sh disable    # выключить приёмник (письма снова не принимаются этим сервером)
#
# После enable — в DNS (R01) запись «A inbox» → адрес этого сервера. MX inbox.dobrov.pro и правило пересылки iCloud
# (tasks@dobrov.pro → tasks@inbox.dobrov.pro) не меняются. Обновления (update.sh) пересобирают приёмник, если он включён.
# Ничего в базе не удаляет; docker compose down не вызывает.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/../.." && pwd)"
DC=(docker compose -f "$DIR/docker-compose.yml" -f "$DIR/docker-compose.prod.yml" --profile mx)
HOST="${MX_HOST:-inbox.dobrov.pro}"
SITE="$DIR/deploy/caddy-tls/mx.site"

case "${1:-}" in
  enable)
    mkdir -p "$DIR/deploy/caddy-tls"
    printf '%s {\n\trespond "CRM tasks mail receiver" 200\n}\n' "$HOST" > "$SITE"
    "${DC[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || "${DC[@]}" up -d --force-recreate caddy >/dev/null
    MX_HOST="$HOST" "${DC[@]}" up -d --build mx
    sleep 5
    "${DC[@]}" logs --tail 5 mx
    ip="$(curl -fsS -4 --max-time 5 https://ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')"
    echo
    echo "Приёмник запущен. Теперь в DNS (R01): запись A для inbox → $ip"
    echo "Когда DNS обновится (до часа), Caddy получит сертификат для $HOST; затем: sudo bash deploy/production/mx-setup.sh restart"
    echo "Проверка: письмо со своей почты на tasks@dobrov.pro — через минуту задача в разделе «Задачи»."
    ;;
  restart)
    "${DC[@]}" up -d --force-recreate mx
    sleep 5
    "${DC[@]}" logs --tail 5 mx
    ;;
  status)
    "${DC[@]}" ps mx
    echo "== журнал (последние 30 строк, без содержимого писем)"
    "${DC[@]}" logs --tail 30 mx || true
    echo "== очередь: $("${DC[@]}" exec -T mx sh -c 'ls /app/data/mx-spool/*.eml 2>/dev/null | wc -l' || echo '?') писем ждут, $("${DC[@]}" exec -T mx sh -c 'ls /app/data/mx-spool/*.failed 2>/dev/null | wc -l' || echo '?') отложено"
    ;;
  disable)
    "${DC[@]}" stop mx || true
    "${DC[@]}" rm -f mx || true
    rm -f "$SITE"
    "${DC[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || true
    echo "Приёмник выключен. Письма в очереди сохранены в томе mx_spool."
    ;;
  *) sed -n 2,11p "$0"; exit 2 ;;
esac
