#!/usr/bin/env bash
# D-298: перенос задачника «Задачи и поручения» (tasks.dobrov.pro) в раздел CRM «Задачи». Запускает владелец на рабочем сервере.
#
#   sudo bash deploy/production/import-zadachi.sh fetch https://tasks.dobrov.pro/<секретная папка>/   # скачать выгрузку
#   sudo bash deploy/production/import-zadachi.sh check     # пробный прогон: сверка и список сотрудников без учётной записи
#   sudo bash deploy/production/import-zadachi.sh run       # перенос
#   sudo bash deploy/production/import-zadachi.sh update    # последняя выгрузка перед отключением: новые записи + обновление перенесённых
#
# Рабочая папка /root/zadachi-import: zadachi-db.dump (pg_dump -Fc) и zadachi-files.tgz (или части zadachi-files.part00…).
# База задачника временно восстанавливается в отдельную базу zadachi_src внутри контейнера db (не в базу CRM) и удаляется сразу
# после выгрузки. Пароли и ключи из задачника не переносятся. Повторный запуск ничего не дублирует. docker compose down не вызывается.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/../.." && pwd)"
DC=(docker compose -f "$DIR/docker-compose.yml" -f "$DIR/docker-compose.prod.yml")
W=/root/zadachi-import
mode="${1:-}"

fetch() {
  local base="${1:?укажите адрес секретной папки}"
  base="${base%/}"
  mkdir -p "$W"
  curl -fsS -o "$W/zadachi-db.dump" "$base/zadachi-db.dump"
  if curl -fsS -o "$W/zadachi-files.tgz" "$base/zadachi-files.tgz" 2>/dev/null; then :; else
    rm -f "$W/zadachi-files.tgz"
    for p in 00 01 02 03 04 05; do curl -fsS -o "$W/zadachi-files.part$p" "$base/zadachi-files.part$p" 2>/dev/null || { rm -f "$W/zadachi-files.part$p"; break; }; done
  fi
  # D-298: по неверному адресу сайт задачника отдаёт свою страницу (200 OK) — проверяем, что скачалась база и архив
  if [ "$(head -c 5 "$W/zadachi-db.dump")" != "PGDMP" ]; then
    rm -rf "$W"
    echo "По этому адресу нет выгрузки базы (скачалась страница сайта). Проверьте адрес папки: после .pro/ — 32 символа."
    exit 1
  fi
  ls -lh "$W"
  echo "Скачано. Удалите секретную папку на сервере задачника, затем: sudo bash deploy/production/import-zadachi.sh check"
}

prepare() {
  [ -f "$W/zadachi-db.dump" ] || { echo "Нет $W/zadachi-db.dump — сначала fetch"; exit 1; }
  if [ ! -f "$W/zadachi-files.tgz" ] && ls "$W"/zadachi-files.part* >/dev/null 2>&1; then cat "$W"/zadachi-files.part* > "$W/zadachi-files.tgz"; fi
  [ -f "$W/zadachi-files.tgz" ] || { echo "Нет архива вложений zadachi-files.tgz"; exit 1; }
  gzip -t "$W/zadachi-files.tgz"
  echo "== восстановление базы задачника во временную базу zadachi_src"
  "${DC[@]}" cp "$W/zadachi-db.dump" db:/tmp/zadachi.dump
  "${DC[@]}" exec -T db psql -q -U gsho -d postgres -c "DROP DATABASE IF EXISTS zadachi_src" -c "CREATE DATABASE zadachi_src"
  "${DC[@]}" exec -T db pg_restore -U gsho -d zadachi_src --no-owner --no-acl /tmp/zadachi.dump
  SQL="$("${DC[@]}" exec -T backend python -m scripts.import_zadachi --sql)"
  "${DC[@]}" exec -T db psql -U gsho -d zadachi_src -tAc "$SQL" > "$W/export.json"
  "${DC[@]}" exec -T db psql -q -U gsho -d postgres -c "DROP DATABASE IF EXISTS zadachi_src"
  "${DC[@]}" exec -T db rm -f /tmp/zadachi.dump
  rm -rf "$W/files" && mkdir -p "$W/files" && tar xzf "$W/zadachi-files.tgz" -C "$W/files" --no-same-owner
  "${DC[@]}" exec -T backend rm -rf /tmp/zimport
  "${DC[@]}" exec -T backend mkdir -p /tmp/zimport
  "${DC[@]}" cp "$W/export.json" backend:/tmp/zimport/export.json
  "${DC[@]}" cp "$W/files" backend:/tmp/zimport/files
}

case "$mode" in
  fetch) fetch "${2:-}" ;;
  check) prepare; "${DC[@]}" exec -T backend python -m scripts.import_zadachi /tmp/zimport/export.json /tmp/zimport/files || true ;;
  run) prepare; "${DC[@]}" exec -T backend python -m scripts.import_zadachi /tmp/zimport/export.json /tmp/zimport/files --yes ;;
  update) prepare; "${DC[@]}" exec -T backend python -m scripts.import_zadachi /tmp/zimport/export.json /tmp/zimport/files --yes --update ;;
  *) sed -n 2,12p "$0"; exit 2 ;;
esac
