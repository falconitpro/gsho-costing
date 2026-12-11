#!/usr/bin/env bash
# D-323: почта CRM через Microsoft 365 (berg-haus.com) — вход приложения по сертификату.
# Первый запуск:   bash deploy/production/graph-mail-setup.sh
# Новый сертификат: bash deploy/production/graph-mail-setup.sh --renew   (за 30 дней до окончания CRM напомнит)
#
# Что делает:
#   1. выпускает на сервере ключ и сертификат (срок 1 год); закрытый ключ остаётся только в secrets/ (права 600);
#   2. показывает сертификат — его открытую часть нужно загрузить в Entra ID:
#      «Регистрация приложений» → «CRM Berg-Haus Mail» → «Сертификаты и секреты» → «Сертификаты» → «Отправить сертификат»;
#   3. записывает настройки в backend/.env (копия прежнего файла сохраняется), перезапускает backend и worker;
#   4. отправляет три проверочных письма — из crm@, sales@ и supply@. Не ушло — прежние настройки возвращаются,
#      почта работает как раньше (SMTP), ничего не ломается.
set -euo pipefail
cd "${GSHO_DIR:-/opt/gsho-costing}"
DC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
ENVF=backend/.env
[ -f "$ENVF" ] || { echo "Нет $ENVF — сервер не настроен"; exit 1; }
RENEW=0; [ "${1:-}" = "--renew" ] && RENEW=1
getenv() { grep -E "^$1=" "$ENVF" | tail -1 | cut -d= -f2- || true; }

TENANT_D="$(getenv GRAPH_TENANT_ID)"; TENANT_D="${TENANT_D:-fcfdc861-d877-4ac3-9b31-220394cd8264}"
CLIENT_D="$(getenv GRAPH_CLIENT_ID)"; CLIENT_D="${CLIENT_D:-5575acf7-2968-4662-bcc0-c8ab3fcbcf20}"
FROM_D="$(getenv MAIL_FROM)"; case "$FROM_D" in ""|*@example.com) FROM_D=crm@berg-haus.com;; esac
SALES_D="$(getenv MAIL_SALES_FROM)"; SALES_D="${SALES_D:-sales@berg-haus.com}"
SUPPLY_D="$(getenv MAIL_SUPPLY_FROM)"; SUPPLY_D="${SUPPLY_D:-supply@berg-haus.com}"

if [ "$RENEW" = 1 ]; then
  TENANT="$TENANT_D"; CLIENT="$CLIENT_D"; FROM="$FROM_D"; SALES="$SALES_D"; SUPPLY="$SUPPLY_D"
else
  read -rp "Идентификатор каталога (tenant) [$TENANT_D]: " TENANT; TENANT="${TENANT:-$TENANT_D}"
  read -rp "Идентификатор приложения [$CLIENT_D]: " CLIENT; CLIENT="${CLIENT:-$CLIENT_D}"
  read -rp "Ящик системных писем [$FROM_D]: " FROM; FROM="${FROM:-$FROM_D}"
  read -rp "Ящик писем клиентам (КП) [$SALES_D]: " SALES; SALES="${SALES:-$SALES_D}"
  read -rp "Ящик писем заводам и перевозчикам [$SUPPLY_D]: " SUPPLY; SUPPLY="${SUPPLY:-$SUPPLY_D}"
fi
read -rp "Куда отправить проверочные письма (ваш e-mail): " TEST
[ -n "$TEST" ] || { echo "Адрес для проверки обязателен — ничего не изменено"; exit 1; }

# 1. ключ и сертификат — на сервере, ключ наружу не выходит
mkdir -p secrets
STAMP="$(date +%Y%m%d)"
KEY="secrets/graph-mail-$STAMP.key"; CRT="secrets/graph-mail-$STAMP.crt"
if [ ! -f "$KEY" ]; then
  openssl req -x509 -newkey rsa:2048 -sha256 -days 365 -nodes -subj "/CN=CRM Berg-Haus Mail" \
    -keyout "$KEY" -out "$CRT" 2>/dev/null
fi
chown 10001:10001 "$KEY" "$CRT"   # пользователь app в контейнере backend/worker
chmod 600 "$KEY"; chmod 644 "$CRT"
THUMB="$(openssl x509 -in "$CRT" -noout -fingerprint -sha1 | cut -d= -f2 | tr -d :)"
TILL="$(openssl x509 -in "$CRT" -noout -enddate | cut -d= -f2)"

echo
echo "Сертификат выпущен. Отпечаток: $THUMB, действует до: $TILL"
echo "Загрузите его открытую часть в Entra ID:"
echo "  1) выделите и скопируйте весь блок ниже — от строки BEGIN до строки END включительно;"
echo "  2) на Mac в Терминале выполните:  pbpaste > ~/Desktop/crm-mail.cer"
echo "  3) entra.microsoft.com → «Регистрация приложений» → «CRM Berg-Haus Mail» → «Сертификаты и секреты»"
echo "     → «Сертификаты» → «Отправить сертификат» → файл crm-mail.cer с рабочего стола → «Добавить»;"
echo "  4) проверьте, что отпечаток в списке совпадает: $THUMB"
echo
cat "$CRT"
echo
read -rp "Когда сертификат загружен, нажмите Enter (Ctrl+C — выйти, ничего не меняя)… " _

# 2. настройки (прежний .env — в копии, для возврата)
BAK="$ENVF.bak-graph-$(date +%Y%m%d%H%M%S)"
cp -p "$ENVF" "$BAK"
setenv() { sed -i "/^$1=/d" "$ENVF"; printf '%s=%s\n' "$1" "$2" >> "$ENVF"; }
setenv MAIL_PROVIDER outlook
setenv GRAPH_TENANT_ID "$TENANT"
setenv GRAPH_CLIENT_ID "$CLIENT"
setenv GRAPH_CERT_KEY "/app/$KEY"
setenv GRAPH_CERT_FILE "/app/$CRT"
setenv MAIL_FROM "$FROM"
setenv MAIL_SALES_FROM "$SALES"
setenv MAIL_SUPPLY_FROM "$SUPPLY"
setenv MAIL_SEND_AS_DOMAINS ""   # личные ящики не подключены (решение 11.12.2026): письма — из общих ящиков, ответ — сотруднику
chmod 600 "$ENVF"

restart() { "${DC[@]}" up -d backend worker >/dev/null; sleep 10; }
echo "Перезапуск сервера приложения и фоновых заданий…"
restart

send_test() {
  "${DC[@]}" exec -T -e TEST_TO="$TEST" backend python -c '
import os
from app.adapters import OutlookGraphMail
from app.core.config import get_settings
from app.adapters.mail import OutgoingMail
m = OutlookGraphMail(get_settings())   # без запасного SMTP: проверяем именно Microsoft 365
for box, what in (("", "системные письма"), ("sales", "письма клиентам"), ("supply", "письма заводам и перевозчикам")):
    addr = m.mailbox(str(), box)
    print(" ", addr, "—", what, "…", end=" ", flush=True)
    m.send(OutgoingMail(to=[os.environ["TEST_TO"]], subject=f"Проверка почты CRM: {addr}", box=box,
                        body_html=f"<p>Почта CRM через Microsoft 365 подключена: {what} уходят из ящика {addr}.</p>"))
    print("отправлено")
'
}

ok=0
for i in 1 2 3; do
  echo "Проверочные письма на $TEST (попытка $i из 3)…"
  if send_test; then ok=1; break; fi
  [ "$i" -lt 3 ] && { echo "Не ушло — Microsoft 365 мог ещё не принять новый сертификат, ждём минуту…"; sleep 60; }
done

if [ "$ok" = 1 ]; then
  echo
  echo "Готово. Проверьте ящик $TEST — три письма: из $FROM, $SALES и $SUPPLY (и папку «Спам»)."
  echo "Копии писем — в «Отправленных» этих ящиков. Прежние настройки сохранены в $BAK."
  echo "Срок сертификата — до $TILL; за 30 дней CRM напомнит запустить:  bash deploy/production/graph-mail-setup.sh --renew"
else
  echo
  echo "Письма через Microsoft 365 не ушли. Возвращаю прежние настройки — почта работает как раньше."
  cp -p "$BAK" "$ENVF"
  restart
  echo "Проверьте: сертификат загружен в нужное приложение и отпечаток совпадает ($THUMB);"
  echo "ящики $FROM, $SALES, $SUPPLY помечены CustomAttribute1=CRM и входят в область CRM-Mailboxes."
  echo "Через 10–30 минут можно запустить скрипт ещё раз — ключ этого дня будет использован повторно."
  exit 1
fi
