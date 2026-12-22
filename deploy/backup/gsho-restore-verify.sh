#!/usr/bin/env bash
# Восстановление снимка restic в отдельный каталог и проверка артефактов — ТОЛЬКО на изолированной recovery-ВМ (docs/operations/13 §4).
#
#   gsho-restore-verify.sh --snapshot=<ID> --target=<ПУСТОЙ_КАТАЛОГ> [--pg-restore-to=<имя_новой_БД>]
#
# Окружение: RESTIC_REPOSITORY, RESTIC_PASSWORD (или RESTIC_PASSWORD_FILE) и ключ restore SA (storage.viewer) — из защищённого env recovery-ВМ.
# Шаги: restic restore → SHA256SUMS → manifest → pg_restore --list → (опционально) pg_restore в НОВУЮ пустую БД по PG* → распаковка файлов.
# Печатает отчёт без секретов и без содержимого данных: только ID, размеры, хэши, число объектов.
# Отказывается работать на хосте с рабочим деревом /opt/gsho-costing, даже если backend остановлен.
set -Eeuo pipefail
umask 077
# --no-lock: ключ восстановления только читает хранилище (sa-gsho-restore, storage.viewer) и не может поставить блокировку;
# без флага restic ждёт и падает с «unable to create lock in backend: Access Denied» (11.11.2026, D-059).

SNAP=""; TARGET=""; PGDB=""
for a in "$@"; do
  case "$a" in
    --snapshot=*) SNAP="${a#--snapshot=}" ;;
    --target=*) TARGET="${a#--target=}" ;;
    --pg-restore-to=*) PGDB="${a#--pg-restore-to=}" ;;
    *) echo "неизвестный аргумент: $a" >&2; exit 2 ;;
  esac
done
[[ "$SNAP" =~ ^[0-9a-f]{8,64}$ ]] || { echo "укажите --snapshot=<ID> (не latest: снимок выбирают осознанно)" >&2; exit 2; }
[ -n "$TARGET" ] || { echo "укажите --target=<каталог>" >&2; exit 2; }
[ -n "${RESTIC_REPOSITORY:-}" ] || { echo "RESTIC_REPOSITORY не задан" >&2; exit 2; }

# Runbook разрешает восстановление PostgreSQL только в локальный сервер
# recovery-ВМ. Сервисное имя libpq и PGHOSTADDR могут незаметно перенаправить
# psql/createdb/pg_restore даже при корректном PGHOST. Проверяем ДО restic.
if [ -n "$PGDB" ]; then
  [[ "$PGDB" =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "имя БД: только [a-z0-9_]" >&2; exit 2; }
  case "${PGHOST:-}" in
    ""|localhost|127.0.0.1|::1|/var/run/postgresql|/tmp) ;;
    *) echo "СТОП: для восстановления PostgreSQL разрешён только локальный сервер recovery-ВМ." >&2; exit 3 ;;
  esac
  case "${PGHOSTADDR:-}" in
    ""|127.0.0.1|::1) ;;
    *) echo "СТОП: PGHOSTADDR должен быть локальным." >&2; exit 3 ;;
  esac
  if [ -n "${PGSERVICE:-}" ] || [ -n "${PGSERVICEFILE:-}" ]; then
    echo "СТОП: PGSERVICE/PGSERVICEFILE не разрешены при восстановлении." >&2; exit 3
  fi
fi


if [ -d /opt/gsho-costing ]; then
  echo "СТОП: найден рабочий каталог /opt/gsho-costing. Восстановление — только на отдельной recovery-ВМ (исходники в /opt/recovery-src)." >&2
  exit 3
fi
if [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null)" ]; then echo "каталог $TARGET не пустой" >&2; exit 2; fi
mkdir -p "$TARGET"

t0=$(date +%s)
echo "== Снимок"
restic snapshots --no-lock --compact "$SNAP"
restic restore --no-lock "$SNAP" --target "$TARGET" --quiet
DIR=$(find "$TARGET" -type f -name manifest.json -path '*gsho-backup*' -printf '%h\n' | head -1)
[ -n "$DIR" ] || { echo "в снимке нет manifest.json" >&2; exit 1; }

echo "== Контрольные суммы"
(cd "$DIR" && sha256sum -c SHA256SUMS)

echo "== Manifest"
python3 - "$DIR/manifest.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
print(f"  reason {m.get('reason')}, создан {m.get('created_at')}, commit {str(m.get('git_commit') or '—')[:12]}, схема {m.get('schema_revision')}, хранилище {m.get('storage_provider')}")
for a in m.get("artifacts", []):
    extra = f", файлов {a['files']}" if "files" in a else ""
    print(f"  {a['name']}: {a['bytes']} Б{extra}, sha256 {a['sha256'][:16]}…")
PY

echo "== Дамп PostgreSQL"
pg_restore --list "$DIR/db.dump" > "$DIR/.db.list"
echo "  объектов в оглавлении: $(grep -c -v '^;' "$DIR/.db.list")"
echo "  таблиц с данными: $(grep -c 'TABLE DATA' "$DIR/.db.list" || true)"
rm -f "$DIR/.db.list"

if [ -n "$PGDB" ]; then
  echo "== Восстановление в новую БД $PGDB (${PGHOST:-local socket})"
  if psql -d postgres -Atc "select 1 from pg_database where datname='$PGDB'" | grep 1 >/dev/null; then
    echo "БД $PGDB уже существует — восстанавливаем только в новую пустую" >&2; exit 2
  fi
  srv=$(psql -d postgres -Atc "show server_version_num"); cli=$(pg_restore --version | sed -n 's/.* \([0-9][0-9]*\)\..*/\1/p')
  if [ -n "$cli" ] && [ "$cli" -gt "$((srv / 10000))" ]; then
    echo "pg_restore $cli новее сервера PostgreSQL $((srv / 10000)) — нужен клиент той же версии (postgresql-client-$((srv / 10000)))" >&2; exit 2
  fi
  # в дампе есть права (GRANT/REVOKE) для роли приложения gsho; на чистом PostgreSQL её нет — создаём без входа (11.11.2026, D-061)
  psql -d postgres -qc "DO \$\$ BEGIN CREATE ROLE gsho NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END \$\$;"
  createdb "$PGDB"
  pg_restore --no-owner --exit-on-error -d "$PGDB" "$DIR/db.dump"
  echo "  таблиц: $(psql -d "$PGDB" -Atc "select count(*) from information_schema.tables where table_schema='public'")"
  echo "  пользователей: $(psql -d "$PGDB" -Atc 'select count(*) from users' 2>/dev/null || echo '—')"
  echo "  сделок: $(psql -d "$PGDB" -Atc 'select count(*) from deals' 2>/dev/null || echo '—')"
fi

echo "== Вложения"
mkdir -p "$DIR/storage"
tar -C "$DIR/storage" -xf "$DIR/files.tar"
echo "  файлов распаковано: $(find "$DIR/storage" -type f | wc -l)"

echo "== Итог: снимок ${SNAP:0:8} восстановлен и проверен за $(( $(date +%s) - t0 )) с. Каталог: $DIR"
