import { useState } from "react";
import type { Position } from "./TechnicalFlow";

const fields = {
  requirement: "Требование клиента",
  value: "Прежняя таблица",
  hint: "Подсказка из карты",
  answer: "Ответ завода",
  unit: "Единица поля",
  name: "Название",
};
const groups = { meaning: "Смысл", units: "Единицы", range: "Диапазон", source: "Источник" };
export type Finding = { group: keyof typeof groups; field: keyof typeof fields; reason: string; action: string };
export default function TechQuality({
  list,
  all,
  inspect,
}: {
  list: Position[];
  all: Position[];
  inspect: (p: Position, key: string) => void;
}) {
  const [filter, choose] = useState("");
  const [query, find] = useState("");
  const [page, turn] = useState(0);
  const checks = list.flatMap((p) => {
    const rows = p.preliminary ?? p.data?.rows ?? [];
    return rows.filter((r) => r.quality?.length).map((r) => ({ p, r }));
  });
  const notes = checks.flatMap(({ p, r }) =>
    (r.quality || []).map((n) => {
      const raw =
        n.field === "answer"
          ? "answer" in r
            ? r.answer?.value
            : ""
          : n.field === "hint"
            ? "hint" in r
              ? r.hint
              : ""
            : n.field === "value"
              ? "value" in r
                ? r.value
                : ""
              : r[n.field];
      const ref =
        typeof r.source === "string"
          ? r.source
          : [r.source?.file, r.source?.sheet, r.source?.page].filter(Boolean).join(" · ");
      const label = [
        "Позиция " + (all.indexOf(p) + 1),
        p.model,
        r.section,
        "no" in r ? "№ " + r.no : "Карта",
        r.name,
      ]
        .filter(Boolean)
        .join(" · ");
      return { p, r, n, raw, ref, label };
    }),
  );
  const clean = (s: string) => s.toLowerCase().replace(/ё/g, "е");
  const visible = notes.filter(
    ({ n, raw, label, ref }) =>
      (!filter || n.group === filter) &&
      clean([label, fields[n.field], raw, ref, n.reason].join(" ")).includes(clean(query.trim())),
  );
  const last = Math.max(0, Math.ceil(visible.length / 8) - 1),
    current = Math.min(last, page);
  if (!notes.length) return null;
  return (
    <details className="bhquality">
      <summary>Качество данных · строк с замечаниями: {checks.length}</summary>
      <p>Это подсказки для проверки, не отклонения от ТЗ. Данные и согласования не меняются.</p>
      <div className="bhline">
        {Object.entries({ "": "Все", ...groups }).map(([k, label]) => {
          const count = notes.filter((x) => !k || x.n.group === k).length;
          return count || filter === k ? (
            <button
              key={k}
              aria-pressed={filter === k}
              onClick={() => {
                choose(k);
                turn(0);
              }}
            >
              {label} · {count}
            </button>
          ) : null;
        })}
        <input
          type="search"
          aria-label="Поиск замечаний"
          placeholder="Строка, поле или значение"
          value={query}
          onChange={(e) => {
            find(e.target.value);
            turn(0);
          }}
        />
        {(query || filter) && (
          <button
            onClick={() => {
              find("");
              choose("");
              turn(0);
            }}
          >
            Сбросить поиск замечаний
          </button>
        )}
      </div>
      <div className="bhline" aria-live="polite">
        Замечаний: {visible.length}
        {current > 0 && <button onClick={() => turn(current - 1)}>Предыдущие замечания</button>}
        {last > 0 && (
          <span>
            {current + 1} из {last + 1}
          </span>
        )}
        {current < last && <button onClick={() => turn(current + 1)}>Следующие замечания</button>}
      </div>
      {visible.slice(current * 8, current * 8 + 8).map(({ n, label, raw, ref, p, r }, i) => (
        <article key={i}>
          <div>
            <small>{label}</small>
            <b>
              {fields[n.field]}: {raw || "Не задано"}
            </b>
            {ref && <small>{ref}</small>}
          </div>
          <div>
            <b>{n.reason}</b> {n.action}
            {"key" in r && (
              <div>
                <button onClick={() => inspect(p, r.key)}>К строке карты</button>
              </div>
            )}
          </div>
        </article>
      ))}
    </details>
  );
}
