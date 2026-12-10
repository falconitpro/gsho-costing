#!/usr/bin/env bash
# Этап C: подключение приложения WeCom (企业微信) — копии уведомлений о задачах и поручениях в WeChat.
# Запуск на сервере:  sudo bash /opt/gsho-costing/deploy/production/wecom-setup.sh
# Порядок и где взять значения — docs/WECOM_SETUP.md. Secret и EncodingAESKey вводятся скрытно и пишутся только
# в backend/.env (права 600) — в чат и в журнал не попадают.
set -euo pipefail
cd "${GSHO_DIR:-/opt/gsho-costing}"
DC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
ENVF=backend/.env
[ -f "$ENVF" ] || { echo "Нет $ENVF — сервер не настроен"; exit 1; }

echo "Внешний IP сервера (его нужно добавить в «企业可信IP / Trusted IP» приложения): $(curl -s --max-time 10 https://ifconfig.me || echo 'не удалось определить')"
read -rp "Corp ID (My Company → внизу страницы, начинается с ww…): " CORP
read -rp "AgentId приложения: " AGENT
read -rsp "Secret приложения (ввод не отображается): " SECRET; echo
read -rp "Token (из «Receive messages / 接收消息» → API): " TOKEN
read -rsp "EncodingAESKey, 43 символа (ввод не отображается): " AESKEY; echo
if [ -z "$CORP" ] || [ -z "$AGENT" ] || [ -z "$SECRET" ] || [ -z "$TOKEN" ] || [ ${#AESKEY} -ne 43 ]; then
  echo "Нужны все пять значений, EncodingAESKey — ровно 43 символа. Ничего не изменено"; exit 1
fi

cp -p "$ENVF" "$ENVF.bak-wecom-$(date +%Y%m%d%H%M%S)"
setenv() { sed -i "/^$1=/d" "$ENVF"; printf '%s=%s\n' "$1" "$2" >> "$ENVF"; }
setenv MESSENGER_PROVIDER wecom
setenv WECOM_CORP_ID "$CORP"
setenv WECOM_AGENT_ID "$AGENT"
setenv WECOM_SECRET "$SECRET"
setenv WECOM_TOKEN "$TOKEN"
setenv WECOM_ENCODING_AES_KEY "$AESKEY"
chmod 600 "$ENVF"
unset SECRET AESKEY

echo "Перезапуск сервера приложения и фоновых заданий…"
"${DC[@]}" up -d backend worker >/dev/null
sleep 8
echo "Проверка доступа к WeCom (получение токена)…"
if "${DC[@]}" exec -T backend python -c '
from app.adapters import messenger
m = messenger()
m._token(force=True)
print("Токен получен — Corp ID и Secret верны")
'; then
  echo "Готово. Теперь в консоли WeCom сохраните адрес приёма сообщений и добавьте IP сервера в Trusted IP (docs/WECOM_SETUP.md, шаги 5–6),"
  echo "затем в CRM: Уведомления → Напоминания о сроках → WeChat → «проверить»."
else
  echo "Токен не получен. Проверьте Corp ID и Secret (Secret — у приложения, не у компании). Прежний .env сохранён рядом с расширением .bak-wecom-…"
fi
