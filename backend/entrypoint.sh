#!/bin/sh
# D-151 (аудит 22.11.2026 п. 4.1): приложение работает не от root.
# Контейнер стартует от root только для того, чтобы отдать пользователю app каталоги данных
# (тома, созданные прежними версиями, принадлежат root), и сразу передаёт управление пользователю app.
set -eu
if [ "$(id -u)" = "0" ]; then
  mkdir -p /app/data/storage /app/data/quarantine /home/app
  # D-299: приёмник писем (контейнер mx) — сертификат Caddy для MX_HOST читается только root, поэтому копия для пользователя app
  if [ -n "${MX_HOST:-}" ] && [ -d /caddy ]; then
    crt=""
    for f in /caddy/caddy/certificates/*/"$MX_HOST"/"$MX_HOST".crt; do [ -f "$f" ] && crt="$f"; done
    if [ -n "$crt" ] && [ -f "${crt%.crt}.key" ]; then
      mkdir -p /app/data/mx-tls
      cp "$crt" /app/data/mx-tls/cert.pem && cp "${crt%.crt}.key" /app/data/mx-tls/key.pem
      chmod 600 /app/data/mx-tls/key.pem
    fi
  fi
  for d in /app/data /home/app; do
    if [ "$(stat -c %u "$d")" != "10001" ] || [ -n "$(find "$d" -maxdepth 3 ! -user 10001 -print -quit 2>/dev/null)" ]; then
      chown -R 10001:10001 "$d"
    fi
  done
  exec setpriv --reuid=10001 --regid=10001 --init-groups -- "$@"
fi
exec "$@"
