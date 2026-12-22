# Рабочий сервер: установка

Отдельный сервер для настоящих данных. Стенд `crm.dobrov.pro` остаётся тестовым и обновляется сам; рабочий сервер обновляется только вручную (раздел 9).

Правила:
- секреты создаются на сервере и хранятся в защищённой заметке; в чат и в репозиторий не попадают;
- ключи и пароли стенда на рабочем сервере не используются — для копий нужен отдельный бакет и отдельные сервисные аккаунты;
- до восстановления копии на чистой ВМ (шаг 8) настоящие данные не вносятся.

## 1. Сервер и адрес

- Ubuntu 24.04, 2 ядра, **не меньше 4 ГБ памяти** (антивирус занимает около 1 ГБ), диск от 50 ГБ. Спокойнее 8 ГБ.
- Открыты порты 22, 80, 443.
- DNS: A-запись адреса рабочей системы → IP сервера. Сделать до шага 2: сертификат выпускается при первом запуске.

## 2. Настройка сервера

```bash
curl -fsSL https://raw.githubusercontent.com/falconitpro/gsho-costing/main/deploy/production/setup.sh -o /root/setup.sh
bash /root/setup.sh --domain crm.example.ru --email admin@example.ru
```

Скрипт создаёт файл подкачки 2 ГБ, ставит Docker, скачивает код в `/opt/gsho-costing`, создаёт настройки рабочего режима со своими секретами, собирает образы и запускает базу и антивирус. CRM он **не** запускает и демо-данные не добавляет.

Сразу сохраните секреты в защищённую заметку:

```bash
sudo cat /opt/gsho-costing/.env
sudo grep -E '^(SECRET_KEY|MFA_ENCRYPTION_KEY)=' /opt/gsho-costing/backend/.env
```

Без `MFA_ENCRYPTION_KEY` после потери сервера коды из приложения у всех сотрудников перестанут работать.

## 3. Антивирус

```bash
cd /opt/gsho-costing
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile scanner ps clamav
```

Дождитесь `healthy` (первый запуск скачивает базы, 3–10 минут).

## 4. База

Новая пустая база:

```bash
sudo bash /opt/gsho-costing/deploy/production/init-db.sh
```

Скрипт создаёт таблицы, применяет SQL `001…019` по порядку, добавляет справочники без демо-данных (схемы оплаты, заготовки компаний группы, маршруты) и печатает проверку. На базе, где уже есть сотрудники, он останавливается.

**Перенос данных со стенда** — вместо этого шага выполните `deploy/production/transfer.md`: копия стенда восстанавливается в пустую базу, пароли и служебные данные сбрасываются.

## 5. Первый пользователь и запуск

```bash
cd /opt/gsho-costing
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --no-deps backend \
  python -m scripts.prod_init admin --email ВАШ_АДРЕС --name "Фамилия Имя"
```

Команда один раз печатает временный пароль. Затем запуск:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile scanner up -d backend frontend caddy clamav
curl -s https://АДРЕС/api/health
```

Ожидается `"env":"prod","auth":"password","file_scan":"clamav"`. Если backend не стартует, причина названа в журнале: `docker compose logs backend | tail -20`.

Войдите с временным паролем — система потребует задать свой. Затем «Настройки → Безопасность»: включите код из приложения и сохраните резервные коды.

## 6. Копии

По `deploy/backup/install.md`, с **новым** бакетом, новыми сервисными аккаунтами и новым паролем шифрования. Затем:

```bash
sudo systemctl start gsho-backup.service && sudo gsho-backup-status.sh --check
sudo sed -i 's/^BACKUP_REQUIRED=.*/BACKUP_REQUIRED=true/' /etc/gsho/deploy.env
```

## 7. Проверки

```bash
cd /opt/gsho-costing
docker compose exec backend python -m scripts.prod_init check      # «ИТОГ: готово к запуску»
docker compose exec backend python -m scripts.scanner_check        # «ИТОГ: антивирус готов»
docker compose exec backend python -m scripts.load_smoke           # «ИТОГ: PASS»
```

В браузере: на странице входа нет ссылки Microsoft 365; в шапке нет переключателя «Войти как»; загрузка обычного файла проходит.

## 8. Восстановление

По `deploy/backup/recovery-smoke.md` — копия рабочего сервера восстанавливается на чистой ВМ. Пока не пройдено, сотрудников не зовём.

## 9. Обновление

Только вручную и только версией, проверенной на стенде:

```bash
sudo bash /opt/gsho-costing/deploy/production/update.sh
```

Скрипт показывает, что изменится, спрашивает подтверждение, делает копию, применяет новые SQL, обновляет версию и печатает проверку. Если копия не создана — ничего не меняется.

**Обновляйте по SSH** (терминал Mac/Linux), а не через браузерную COM-консоль. На первом запуске исправления, когда ещё исполняется старая версия скрипта, после проверки списка изменений и решения установить версию можно использовать `sudo bash /opt/gsho-costing/deploy/production/update.sh --yes </dev/null` — это отключает ввод, но убирает вопрос подтверждения. Не передавайте `</dev/null` обычному запуску с вопросом.

- Встроенная блокировка `/run/lock/gsho-production-update.lock` не допускает двух ручных/автоматических обновлений одновременно (код 75 при занятой блокировке). Файл блокировки не удаляйте: освобождается сама блокировка, а не файл.
- Журнал этапов: `sudo tail -n 100 /var/log/gsho-production-update.log`. Он содержит версии, прогресс и итог, но не значения секретов.
- Проверки API и файлового антивируса выполняются без интерактивного stdin, с жёсткой границей времени (TERM, затем KILL только для клиента проверки). Во время SQL-потока stdin сохраняется; принудительного общего тайм-аута миграций/резервной копии нет.
- Если вывод остановился, не перезагружайте сервер и не запускайте второй update. Из другого SSH-сеанса проверьте `pgrep -af 'update\.sh|deploy-remote\.sh'`, `docker ps` и `git -C /opt/gsho-costing rev-parse --short HEAD`. Проверка внутреннего API:

```bash
timeout -k 5s 20s docker exec gsho-costing-backend-1 python -c 'import urllib.request; print(urllib.request.urlopen("http://localhost:8000/api/health",timeout=10).read().decode())' </dev/null
```

**Прерванное обновление.** После успешной копии, до первого изменения базы или выбора нового кода, создаётся `/var/lib/gsho-production-update/pending` (исходный и целевой коммиты). При её наличии обычное обновление остановится, чтобы не повторять SQL. Если старый процесс уже отсутствует, текущий HEAD равен цели и внутренний API подтверждает ту же версию и доступность БД, допустимо закончить только финальные проверки:

```bash
sudo bash /opt/gsho-costing/deploy/production/update.sh --after-deploy </dev/null
```

Команда сама проверяет совпадение версии, не применяет SQL и не пересобирает образы; отметка будет удалена только после успешных проверок. Если HEAD не совпадает с целью, API не отвечает или версия отличается, **не удаляйте отметку и не повторяйте миграции**. Нужен ручной разбор применённых SQL, журналов и резервной копии. Автоматического отката нет. Старая версия скрипта (до этого исправления) ещё не создаёт отметку — в переходном обновлении проверка статуса особенно важна.


## 9а. Сторож сервера (D-279, по желанию)

Раз в минуту проверяет, что CRM отвечает. После 3 неудачных проверок подряд перезапускает backend и worker (база и файлы не трогаются) и присылает уведомление администратору и ЗГД. Перезапуск не чаще раза в 15 минут.

```bash
sudo bash /opt/gsho-costing/deploy/production/watchdog.sh install    # включить
sudo bash /opt/gsho-costing/deploy/production/watchdog.sh status     # последние записи
sudo bash /opt/gsho-costing/deploy/production/watchdog.sh uninstall  # выключить
```

Журнал: `/var/log/gsho-watchdog.log`, вывод backend перед перезапуском: `/var/lib/gsho-watchdog/backend-before-restart.log`. Состояние сервера видно в «Настройки → Ошибки системы».

Сторож работает на том же сервере: если сервер выключен или пропала сеть, он не сообщит. Для этого стоит завести бесплатную внешнюю проверку доступности (например, UptimeRobot или аналог): адрес `https://crm.dobrov.pro/api/health`, интервал 5 минут, оповещение на почту или в Telegram.

## 9б. Автообновление (D-309) — НЕ ВКЛЮЧЕНО (D-310, решение владельца 08.12.2026)

Рабочий сервер обновляется только вручную (`update.sh`, раздел 9). Скрипт ниже оставлен в репозитории неактивным; включать — только по новому решению владельца с записью в журнале.

Раз в 5 минут сервер проверяет ветку `verified` (последняя версия main, прошедшая все проверки CI). Если там новая версия — запускает `update.sh --yes`: копия в Yandex Object Storage → версия → проверка. Без успешной копии ничего не меняется. Непроверенные версии (`UNVERIFIED`) не ставятся никогда.

- Новые изменения базы (SQL в `backend/migrations`) по умолчанию автоматически **не** применяются: версия ждёт ручного запуска `update.sh`, администратору и ЗГД приходит сообщение в системе. Разрешить: `AUTOUPDATE_MIGRATIONS=yes` в `/etc/gsho/autoupdate.env`.
- Не встала версия — повторно она не ставится (до следующей версии или ручного разбора), приходит сообщение.
- Пока идёт обновление, сторож (9а) не перезапускает backend.
- Какая версия стоит — поле `version` в `https://crm.dobrov.pro/api/health`.

```bash
sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh install    # включить (один раз)
sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh status     # что стоит, что проверено, журнал
sudo touch /etc/gsho/autoupdate.pause                                  # пауза (снять — удалить файл)
sudo bash /opt/gsho-costing/deploy/production/autoupdate.sh uninstall  # выключить
```

Журнал: `/var/log/gsho-autoupdate.log`.

## 10. Чего на рабочем сервере быть не должно

| Что | Как проверить |
|---|---|
| Таймер автоматического обновления | `systemctl list-timers \| grep gsho-autodeploy` — пусто |
| Старый контейнер локальных копий | `docker compose ps backup` — пусто |
| Демо-пользователи | «Настройки → Сотрудники»: нет адресов `@example.com` |
| Тестовый вход | `/api/health` показывает `"auth":"password"` |
