#!/usr/bin/env bash
# D-332: ограничение размера TCP-пакетов (MSS) на сервере CRM — чтобы CRM открывалась у сотрудников с VPN.
#
# Зачем. В туннеле VPN (WireGuard, AmneziaWG, OpenVPN) пакет меньше обычного: 1280–1420 байт вместо 1500. Если полноразмерный
# пакет от сервера по пути теряется, а сообщение «пакет слишком велик» не доходит, первая страница CRM открывается, а файл
# интерфейса «висит» — браузер пишет «превышено время ожидания». Ограничение MSS до 1200 байт заставляет обе стороны сразу
# слать пакеты, которые проходят через любой туннель (1200 + 40 заголовков = 1240 < 1280). На скорость в офисе это почти не влияет.
#
#   sudo bash deploy/production/mss-clamp.sh apply    # включить или обновить (повторный запуск безопасен); ставит gsho-mss.service
#   sudo bash deploy/production/mss-clamp.sh status   # показать действующие правила
#   sudo bash deploy/production/mss-clamp.sh remove   # выключить и убрать службу (откат)
#
# Значение можно задать: GSHO_MSS=1240 sudo bash deploy/production/mss-clamp.sh apply
# Правила только в таблице mangle и только для пакетов SYN; файрвол (ufw), порты и Docker не меняются. Прежнее правило
# Yandex Cloud (1360 на eth0) заменяется этим.
set -euo pipefail
export LC_ALL=C
MSS="${GSHO_MSS:-1200}"
TAG="gsho-mss"
UNIT=/etc/systemd/system/gsho-mss.service
SELF=/usr/local/sbin/gsho-mss-clamp.sh

case "$MSS" in ''|*[!0-9]*) echo "GSHO_MSS должен быть числом" >&2; exit 1;; esac
if [ "$MSS" -lt 536 ] || [ "$MSS" -gt 1460 ]; then echo "GSHO_MSS вне диапазона 536–1460" >&2; exit 1; fi

iface() {   # интерфейс маршрута по умолчанию (eth0, ens3 …)
  ip -4 route show default 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "dev") { print $(i + 1); exit }}'
}

drop_rules() {   # убрать наши правила (с меткой) и прежнее правило Yandex Cloud без метки
  local chain line
  for chain in PREROUTING POSTROUTING; do
    # правил может не быть (grep без совпадений) — это не ошибка
    while read -r line; do
      # shellcheck disable=SC2086   # строка правила из iptables -S разворачивается в аргументы намеренно
      iptables -t mangle ${line/-A /-D } 2>/dev/null || true
    done < <(iptables -t mangle -S "$chain" 2>/dev/null | grep -E -- "-j TCPMSS" | grep -E -- "$TAG|--set-mss 1360" || true)
  done
}

add_rules() {
  local dev="$1"
  # входящие SYN: сервер (и контейнеры за Docker) шлёт пакеты не больше MSS; исходящие SYN/SYN-ACK: клиент шлёт не больше MSS
  iptables -t mangle -A PREROUTING -i "$dev" -p tcp --tcp-flags SYN,RST SYN -m comment --comment "$TAG" -j TCPMSS --set-mss "$MSS"
  iptables -t mangle -A POSTROUTING -o "$dev" -p tcp --tcp-flags SYN,RST SYN -m comment --comment "$TAG" -j TCPMSS --set-mss "$MSS"
}

status() {
  echo "== правила MSS (таблица mangle)"
  iptables -t mangle -S 2>/dev/null | grep -E -- "-j TCPMSS" || echo "  нет"
  if command -v systemctl >/dev/null && [ -f "$UNIT" ]; then echo "== служба: $(systemctl is-enabled gsho-mss.service 2>/dev/null || echo ?)"; fi
}

need_root() { [ "$(id -u)" = 0 ] || { echo "запускать от root (sudo)" >&2; exit 1; }; }

case "${1:-status}" in
  apply)
    need_root
    command -v iptables >/dev/null || { echo "нет iptables — ничего не изменено" >&2; exit 1; }
    DEV="${GSHO_MSS_IFACE:-$(iface)}"
    [ -n "$DEV" ] || { echo "не найден интерфейс маршрута по умолчанию — задайте GSHO_MSS_IFACE" >&2; exit 1; }
    drop_rules
    add_rules "$DEV"
    echo "MSS $MSS на $DEV включён"
    if [ "${GSHO_MSS_NO_UNIT:-}" = "" ] && command -v systemctl >/dev/null; then
      src="$(readlink -f "$0")"
      [ "$src" = "$SELF" ] || install -m 0750 "$src" "$SELF"
      cat > "$UNIT" <<UNIT
[Unit]
Description=Clamp TCP MSS to $MSS (D-332: CRM через VPN)
After=network-online.target docker.service
Wants=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
Environment=GSHO_MSS=$MSS GSHO_MSS_NO_UNIT=1
ExecStart=/bin/bash $SELF apply
ExecStop=/bin/bash $SELF remove-rules
[Install]
WantedBy=multi-user.target
UNIT
      systemctl daemon-reload
      systemctl enable gsho-mss.service >/dev/null 2>&1 || true
      echo "служба gsho-mss.service включена — правила восстановятся после перезагрузки"
    fi
    status
    ;;
  remove-rules)
    need_root; drop_rules ;;
  remove)
    need_root
    if command -v systemctl >/dev/null && [ -f "$UNIT" ]; then
      systemctl disable gsho-mss.service >/dev/null 2>&1 || true
      rm -f "$UNIT"; systemctl daemon-reload
    fi
    drop_rules
    echo "ограничение MSS выключено"
    status
    ;;
  status) status ;;
  *) echo "использование: $0 apply | status | remove" >&2; exit 1 ;;
esac
