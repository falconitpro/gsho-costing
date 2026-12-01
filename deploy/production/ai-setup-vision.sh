#!/usr/bin/env bash
# D-237: подключение Yandex Vision OCR — распознавание сканов и фото писем и договоров (данные в РФ, ≈0,11 ₽ за страницу).
# Запуск на сервере:  sudo bash /opt/gsho-costing/deploy/production/ai-setup-vision.sh
# Заранее в консоли Yandex Cloud (каталог тот же, что для Yandex AI Studio):
#   1) сервисному аккаунту CRM добавить роль ai.vision.user;
#   2) создать этому аккаунту API-ключ с областью yc.ai.vision.execute (можно один ключ с двумя областями:
#      yc.ai.languageModels.execute и yc.ai.vision.execute — тогда введите его же).
# Ключ вводится скрытно и пишется только в backend/.env (права 600) — в чат и в журнал не попадает.
set -euo pipefail
cd "${GSHO_DIR:-/opt/gsho-costing}"
DC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
ENVF=backend/.env
[ -f "$ENVF" ] || { echo "Нет $ENVF — сервер не настроен"; exit 1; }
grep -q '^YANDEX_FOLDER_ID=' "$ENVF" || { echo "Сначала подключите Yandex AI Studio: deploy/production/ai-setup.sh"; exit 1; }

echo "Ключ Vision OCR. Пустой ввод — использовать общий ключ Yandex AI Studio (если у него есть область yc.ai.vision.execute)."
read -rsp "API-ключ (ввод не отображается): " KEY; echo
if printf '%s' "$KEY" | grep -q '[[:space:]]'; then echo "В ключе есть пробел или перевод строки — вставьте только ключ. Ничего не изменено."; exit 1; fi

cp -p "$ENVF" "$ENVF.bak-vision-$(date +%Y%m%d%H%M%S)"
sed -i '/^YANDEX_VISION_API_KEY=/d' "$ENVF"
if [ -n "$KEY" ]; then printf 'YANDEX_VISION_API_KEY=%s\n' "$KEY" >> "$ENVF"; fi
chmod 600 "$ENVF"
unset KEY

echo "Перезапуск сервера приложения и фоновых заданий…"
"${DC[@]}" up -d backend worker >/dev/null
sleep 8
echo "Проверочное распознавание (картинка без личных данных)…"
if "${DC[@]}" exec -T backend python -c '
import sys
from app.api.ai_gateway import _test_vision
r = _test_vision()
print(("Работает: " + r.get("answer", "")) if r["ok"] else ("Ошибка: " + r.get("message", "")))
sys.exit(0 if r["ok"] else 1)
'; then
  echo "Готово. Сканы писем и договоров теперь распознаёт Vision OCR (переключатель — «Настройки → ИИ»)."
else
  echo "Vision OCR не ответил. Проверьте: роль ai.vision.user у сервисного аккаунта, область ключа yc.ai.vision.execute, тот же каталог."
fi
