#!/usr/bin/env bash
# D-235: подключение Kimi (Moonshot) к шлюзу ИИ CRM — зарубежный провайдер (Китай), личные данные уходят только метками.
# Запуск на сервере:  sudo bash /opt/gsho-costing/deploy/production/ai-setup-kimi.sh
# Заранее: platform.kimi.ai → регистрация разработчика → пополнение баланса → API Keys → создать ключ.
# Ключ подписки Kimi (Kimi Code, kimi.com) НЕ подходит: по условиям Kimi он только для программ разработчика.
# Ключ вводится скрытно и пишется только в backend/.env (права 600) — в чат и в журнал не попадает.
# Какие задачи отдать Kimi, выбирается после в CRM: «Настройки → ИИ» → провайдер задачи.
set -euo pipefail
cd "${GSHO_DIR:-/opt/gsho-costing}"
DC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
ENVF=backend/.env
[ -f "$ENVF" ] || { echo "Нет $ENVF — сервер не настроен"; exit 1; }

read -rsp "API-ключ Kimi с platform.kimi.ai (ввод не отображается): " KEY; echo
read -rp "Модель по умолчанию [kimi-k3]: " MODEL; MODEL="${MODEL:-kimi-k3}"
read -rp "Глубина рассуждений low/high/max [low — дешевле и быстрее]: " EFF; EFF="${EFF:-low}"
if [ -z "$KEY" ]; then echo "Ключ обязателен — ничего не изменено"; exit 1; fi
if printf '%s' "$KEY" | grep -q '[[:space:]]'; then echo "В ключе есть пробел или перевод строки — вставьте только ключ. Ничего не изменено."; exit 1; fi
if ! printf '%s' "$MODEL" | grep -Eq '^[a-z0-9][a-z0-9._-]*$'; then echo "Имя модели «$MODEL» неверно (пример: kimi-k3). Ничего не изменено."; exit 1; fi
case "$EFF" in low|high|max) ;; *) echo "Глубина рассуждений: low, high или max. Ничего не изменено."; exit 1;; esac

cp -p "$ENVF" "$ENVF.bak-kimi-$(date +%Y%m%d%H%M%S)"
setenv() { sed -i "/^$1=/d" "$ENVF"; printf '%s=%s\n' "$1" "$2" >> "$ENVF"; }
setenv LLM_KIMI_API_KEY "$KEY"
setenv LLM_KIMI_MODEL "$MODEL"
setenv LLM_KIMI_REASONING "$EFF"
chmod 600 "$ENVF"
unset KEY

echo "Перезапуск сервера приложения и фоновых заданий…"
"${DC[@]}" up -d backend worker >/dev/null
sleep 8
echo "Проверочный запрос к Kimi (без личных данных)…"
if "${DC[@]}" exec -T backend python -c '
import sys
from app.services import ai_gateway as gw
try:
    r = gw.build("kimi", gw.provider_model("kimi")).complete("Ты проверка связи.", "Переведи на китайский: ковш экскаватора", max_tokens=200)
except Exception as e:  # noqa: BLE001 — коротко, без трассировки
    print("Ошибка:", str(e)[:400])
    sys.exit(1)
print("Kimi ответила (" + r.model + "):", (r.text or "")[:80])
'; then
  echo "Готово. Перевод писем на китайский теперь идёт через Kimi (если в «Настройки → ИИ» у задачи не выбран другой провайдер)."
  echo "Другие задачи можно переключить на Kimi там же: «Настройки → ИИ» → провайдер задачи."
  echo "Отключить — удалить LLM_KIMI_API_KEY из backend/.env и перезапустить и переключить задачи в «Настройки → ИИ» обратно на Yandex AI Studio."
else
  echo "Kimi не ответила. Проверьте: ключ с platform.kimi.ai (не ключ подписки), баланс пополнен, имя модели верное."
fi
