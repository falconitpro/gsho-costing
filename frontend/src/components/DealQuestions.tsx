import { memo, useState } from "react";
import type { Overview, Position } from "./TechnicalFlow";
import "./deal-questions.css";

const labels = {
  major: "Вероятно существенные",
  source: "Проверить данные",
  assess: "Оценить отклонение",
  minor: "Вероятно несущественные",
  check: "Сопоставить",
  factory: "Уточнить у завода",
  accept: "Принять решение",
  done: "Решение сохранено",
};
type Group = keyof typeof labels;
const lanes = {
  mine: "Моё решение",
  factory: "Подтверждение завода",
  director: "На согласование",
  auto: "Сверено и обработано",
};
type Lane = keyof typeof lanes;
const route: Record<Group, Lane> = {source:"mine", check:"mine", accept:"mine", major:"director", minor:"director", assess:"director", factory:"factory", done:"auto"};
export type Question = [Group, string] | null;
type Entry = {
  p: Position;
  number: number;
  key?: string;
  no?: number;
  name: string;
  unit: string;
  requirement: string;
  value: string;
  group: Group;
  reason: string;
  source: string;
  preliminary: boolean;
};
function DealQuestions({
  desk,
  focus,
  blocked,
  open,
}: {
  desk: Overview;
  focus?: string;
  blocked: boolean;
  open: (p: Position, key?: string, no?: number) => void;
}) {
  const [group, choose] = useState<Group | "">("");
  const [query, find] = useState("");
  const [page, turn] = useState(0);
  const [position, pick] = useState("");
  const [expanded, expand] = useState(false);
  const [lane, setLane] = useState<Lane | "">("");
  const totals = {mine:0, factory:0, director:0, auto:0};
  let requirements = 0;
  const groups = new Map<string, Entry[]>();
  const counts = new Map<Group, number>();
  const needle = query.trim().toLocaleLowerCase().replace(/ё/g, "е");
  let total = 0;
  desk.positions.forEach((p, i) => {
    if ((focus || position) && (focus || position) !== p.id) return;
    for (const r of p.preliminary ?? (p.stale ? [] : (p.data?.rows ?? []))) {
      if (r.state === "internal") continue;
      if (r.requirement) requirements++;
      const [kind, reason] = r.question ?? ("no" in r
        ? ["factory", r.reason || (r.state === "similar" ? "Запись совпала. Требуется новое подтверждение завода" : "Значение из прежней таблицы нужно подтвердить")] as const
        : ["done", r.label] as const);
      totals[route[kind]]++;
      if (lane && route[kind] !== lane) continue;
      const value = "value" in r ? r.value : r.answer?.value || "";
      const source =
        typeof r.source === "string"
          ? r.source
          : [r.source?.file, r.source?.sheet, r.source?.page].filter(Boolean).join(" · ");
      const no = "no" in r ? r.no : undefined;
      if (
        needle &&
        ![no, p.model, r.name, r.section, r.unit, r.requirement, value, reason, source]
          .join(" ")
          .toLocaleLowerCase()
          .replace(/ё/g, "е")
          .includes(needle)
      )
        continue;
      total++;
      counts.set(kind, (counts.get(kind) || 0) + 1);
      if (!expanded || (group && group !== kind)) continue;
      const id = JSON.stringify([
        kind,
        reason,
        r.section,
        r.name,
        r.unit,
        r.requirement,
        value,
        r.state,
        no !== undefined,
      ]);
      const entries = groups.get(id) ?? [];
      entries.push({
        p,
        number: i + 1,
        key: "key" in r ? r.key : undefined,
        no,
        name: r.name,
        unit: r.unit,
        requirement: r.requirement,
        value,
        group: kind,
        reason,
        source,
        preliminary: no !== undefined,
      });
      groups.set(id, entries);
    }
  });
  if (!total && !query && !position && !group && !lane) return null;
  const next: Lane = totals.mine ? "mine" : totals.director ? "director" : totals.factory ? "factory" : "auto";
  function filterBy(value: Lane | "") {
    setLane(value); choose(""); turn(0); find(""); expand(true);
  }
  const kinds = Object.keys(labels) as Group[];
  const items = [...groups.values()].sort(([a], [b]) => kinds.indexOf(a.group) - kinds.indexOf(b.group));
  const last = Math.max(0, Math.ceil(items.length / 6) - 1),
    current = Math.min(page, last);
  return (
    <section className="dq" aria-label="Вопросы по всей сделке" onKeyDown={e => {
      if (expanded && e.altKey && ["ArrowRight","ArrowLeft"].includes(e.key)) {
        e.preventDefault();
        turn(Math.max(0, Math.min(last, current + (e.key === "ArrowRight" ? 1 : -1))));
      }
    }}>
      <small>{focus || position ? "Выбранная машина" : "Вся сделка"} · требований заводу: {requirements} · без внутренних строк БХ</small>
      <div className="dqLanes">
        {(Object.keys(lanes) as Lane[]).map(k => <button key={k} aria-pressed={expanded && lane === k}
          onClick={() => filterBy(k)}><strong>{totals[k]}</strong>{lanes[k]}</button>)}
      </div>
      {!expanded && <div className="bhline">
        <button className="bhmain" onClick={() => filterBy(next)}>{{
          mine:"Разобрать мои вопросы", factory:"Проверить состав запроса", director:"Проверить отклонения", auto:"Посмотреть решения"
        }[next]}</button>
        <small>Подтверждение завода не означает отправку запроса. Решение по отклонениям принимают КД или ЗГД.</small>
      </div>}
      <button type="button" className="dqHead" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        <strong>
          {lane ? lanes[lane] : "Все строки"} · {total}
          {query || position ? " по фильтру" : ""}
        </strong>
        <span>{expanded ? "Свернуть" : "Разобрать вопросы"}</span>
      </button>
      {!expanded && (
        <small>
          {kinds
            .filter((k) => counts.has(k))
            .map((k) => labels[k] + ": " + counts.get(k))
            .join(" · ")}
        </small>
      )}
      {expanded && (
        <>
          <p>
            Оценка не заменяет согласование. Счётчики показывают строки по машинам, одинаковые вопросы собраны
            вместе. Выберите позицию для разбора.
          </p>
          <div className="bhline">
            <input
              type="search"
              placeholder="Параметр, модель или № строки"
              aria-label="Поиск по вопросам"
              value={query}
              onChange={(e) => {
                find(e.target.value);
                turn(0);
              }}
            />
            {!focus && desk.positions.length > 1 && (
              <select
                aria-label="Машина в очереди"
                value={position}
                onChange={(e) => {
                  pick(e.target.value);
                  turn(0);
                }}
              >
                <option value="">Все машины</option>
                {desk.positions.map((p, i) => (
                  <option key={p.id} value={p.id}>
                    № {i + 1} · {p.model} × {p.qty}
                  </option>
                ))}
              </select>
            )}
            {(query || position || group || lane) && (
              <button
                onClick={() => {
                  find("");
                  pick("");
                  setLane("");
                  choose("");
                  turn(0);
                }}
              >
                Сбросить фильтры
              </button>
            )}
          </div>
          <div className="bhline">
            <button
              aria-pressed={!group}
              onClick={() => {
                choose("");
                turn(0);
              }}
            >
              Все · {total}
            </button>
            {kinds
              .filter((k) => counts.has(k) || k === group)
              .map((k) => (
                <button
                  key={k}
                  aria-pressed={group === k}
                  onClick={() => {
                    choose(k);
                    turn(0);
                  }}
                >
                  {labels[k]} · {counts.get(k) || 0}
                </button>
              ))}
          </div>
          {!items.length && <p>По выбранным условиям вопросов нет.</p>}
          {items.slice(current * 6, current * 6 + 6).map((entries) => {
            const a = entries[0];
            return (
              <article key={[a.p.id, a.key ?? a.no, a.name].join(":")}>
                <div>
                  <small className={["major", "minor", "assess"].includes(a.group) ? "bhdiff" : ""}>
                    {labels[a.group]}
                  </small>
                  <b>
                    {a.name}
                    {a.unit ? " · " + a.unit : ""}
                  </b>
                  <span>{a.reason}</span>
                </div>
                <div>
                  <small>Требование клиента</small>
                  {a.requirement || "Не задано"}
                </div>
                <div>
                  <small>{a.preliminary ? "Прежняя таблица · не подтверждено" : "Ответ завода"}</small>
                  {a.value || "Нет значения"}
                </div>
                <div>
                  <small>
                    {a.preliminary
                      ? desk.editable
                        ? "К подготовке карты"
                        : "Только просмотр"
                      : "К строке карты"}
                  </small>
                  {entries.map((x, i) => {
                    const label = (
                      <>
                        № {x.number} · {x.p.model} × {x.p.qty}
                        <small>
                          {x.preliminary ? "Строка " + x.no : x.p.data?.recipient_name}
                          {x.source && " · " + x.source}
                        </small>
                      </>
                    );
                    return x.preliminary && !desk.editable ? (
                      <div key={i}>{label}</div>
                    ) : (
                      <button
                        className="dqLink"
                        key={i}
                        disabled={blocked}
                        onClick={() => open(x.p, x.key, x.no)}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
              </article>
            );
          })}
          {last > 0 && (
            <div className="bhline">
              <button disabled={!current} onClick={() => turn(current - 1)}>
                Назад
              </button>{" "}
              {current + 1} из {last + 1} · Alt + ← / →{" "}
              <button disabled={current === last} onClick={() => turn(current + 1)}>
                Далее
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default memo(DealQuestions);
