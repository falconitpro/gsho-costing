import { useState } from "react";
import type { Passport } from "./TechnicalFlow";

type Props = {
  data: Passport[];
  rows: { key: string; name: string; unit: string; answer?: unknown }[];
  labels: Record<string, string>;
  error: string;
  save: (body: object) => void;
};
const decisions: Record<string, string> = {
  offer: "Только КП",
  agreed: "Урегулировано",
  accept: "Принято",
  local: "Дооснащение",
  reject: "Невыполнимо",
  alternative: "Дозапрос",
};
export default function Knowledge({ data, rows, labels, error, save }: Props) {
  const [query, search] = useState("");
  const [mode, filter] = useState("");
  const [picked, select] = useState<{ origin: string; keys: string[] }>({ origin: "", keys: [] });
  const byKey = new Map(rows.map((r) => [r.key, r]));
  const models = new Map<string, Passport[]>();
  for (const p of data) {
    const id = p.model.toLowerCase();
    models.set(id, [...(models.get(id) || []), p]);
  }
  const readOnly = rows.some((r) => r.answer);
  const best = data.find((p) => p.same && p.safe?.length);
  return (
    <div className="bhsection">
      <h3>База моделей · {models.size}</h3>
      <p>
        {error ||
          (!data.length
            ? "Нет подтверждённых паспортов доступных моделей."
            : "До 20 последних доступных карт этого изготовителя и профиля. Завод заново подтверждает каждую характеристику.")}
      </p>
      {readOnly && <small>После первого ответа паспорта доступны только для сравнения.</small>}
      {data.length > 0 && (
        <details open className="bhengineering">
          <summary>Подбор по текущему ТЗ</summary>
          <p>
            Сначала та же модель, затем меньше отклонений и больше совпадений. Нет данных не означает соответствие.
          </p>
          {data.slice(0, 5).map((p) => (
            <div key={p.origin} className="bhline">
              <b>
                {p.model} · {p.number}
              </b>
              <span>
                Совпало: {p.matches} · отклонений: {p.differences}
              </span>
              {p.same && p.compatible===false && <small>Другая марка или исполнение · только сравнение</small>}
              {!!p.conflicts?.length && <button onClick={()=>{search(p.model); filter("var")}}>
                Разные значения · {p.conflicts.length}
              </button>}
              <button
                onClick={() => {
                  search(p.model);
                  filter("");
                }}
              >
                Показать модель
              </button>
            </div>
          ))}
          {!readOnly && best && (
            <details>
              <summary>
                Предзаполнить из {best.number} · {best.safe.length} знач.
              </summary>
              <p>
                Только пустые поля той же модели без расхождений в найденных паспортах. Источник один. Ответы и
                визы не переносятся.
              </p>
              {best.safe.map((k) => (
                <p key={k}>
                  {byKey.get(k)?.name} · пусто → <b>{best.values[k].value}</b> · {best.values[k].file}
                </p>
              ))}
              <button
                className="bhmain"
                onClick={() => save({ action: "passport", kind: "safe", origin: best.origin, keys: best.safe })}
              >
                Подставить как подсказки · {best.safe.length}
              </button>
            </details>
          )}
        </details>
      )}
      <div className="bhline">
        <input
          type="search"
          placeholder="Модель, параметр или значение"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
        <select value={mode} onChange={(e) => filter(e.target.value)} aria-label="Показать характеристики">
          <option value="">Все параметры</option>
          <option value="diff">Отклонялись раньше</option>
          <option value="now">Отклоняются от ТЗ</option>
          <option value="var">Разные значения</option>
          <option value="dec">Есть решения</option>
        </select>
      </div>
      {[...models.values()]
        .sort((a, b) => Number(b[0].same) - Number(a[0].same))
        .map((group) => {
          const model = group[0].model;
          const keys = [...new Set(group.flatMap((p) => Object.keys(p.values)))];
          const stats = keys
            .map((k) => {
              const entries = group.flatMap((p) => (p.values[k] ? [{ p, v: p.values[k] }] : []));
              const variants = new Set(entries.map(({ v }) => v.value)).size;
              const diff = entries.filter(({ v }) => v.prior === "diff").length;
              const name = byKey.get(k)?.name;
              return { k, name, variants, diff, entries };
            })
            .filter(
              ({ name, entries, variants, diff }) =>
                [model, name, ...entries.map((e) => e.v.value)]
                  .join(" ")
                  .toLowerCase()
                  .includes(query.trim().toLowerCase()) &&
                (!mode ||
                  (mode === "var"
                    ? variants > 1
                    : mode === "diff"
                      ? diff > 0
                      : entries.some(({ v }) => (mode === "now" ? v.compare === "diff" : !!v.decision)))),
            );
          if (!stats.length) return null;
          return (
            <details key={model} open={group[0].same || undefined}>
              <summary>
                {model} · карт {group.length} · параметров {stats.length} · с разночтениями{" "}
                {stats.filter((s) => s.variants > 1).length}
              </summary>
              {group[0].same &&
                !readOnly &&
                picked.keys.length > 0 &&
                group.some((p) => p.origin === picked.origin) && (
                  <div className="bhline">
                    <button className="bhmain" onClick={() => save({ action: "passport", ...picked })}>
                      Подставить подсказки · {picked.keys.length}
                    </button>
                    <button onClick={() => select({ origin: "", keys: [] })}>Сбросить выбор</button>
                  </div>
                )}
              {stats.map(({ k, name, variants, diff, entries }) => (
                <details key={k}>
                  <summary>
                    {name} · {entries[0].v.value} · вариантов {variants} · отклонений раньше {diff} из{" "}
                    {entries.length}
                  </summary>
                  {entries.map(({ p, v }) => (
                    <article className="bhrequirement" key={p.origin}>
                      <div>
                        {p.number} · {p.brand} · {new Date(p.date).toLocaleDateString("ru")}
                        <small>{v.file}</small>
                      </div>
                      <div>
                        {v.value} · {byKey.get(k)?.unit}
                        <small>
                          Тогда: {labels[v.prior]} · {decisions[v.decision] || "без решения"}
                        </small>
                        Сейчас: {labels[v.compare]}
                      </div>
                      {p.same && p.compatible!==false && !readOnly && v.eligible && (
                        <label>
                          <input
                            type="checkbox"
                            disabled={!!picked.keys.length && picked.origin !== p.origin}
                            title={
                              picked.keys.length && picked.origin !== p.origin
                                ? "Снимите выбор в другом паспорте. Смешивать комплектации нельзя."
                                : undefined
                            }
                            checked={picked.origin === p.origin && picked.keys.includes(k)}
                            onChange={(e) =>
                              select({
                                origin: p.origin,
                                keys: e.target.checked
                                  ? [...picked.keys, k]
                                  : picked.keys.filter((key) => key !== k),
                              })
                            }
                          />{" "}
                          Подсказка из одной карты
                        </label>
                      )}
                    </article>
                  ))}
                </details>
              ))}
            </details>
          );
        })}
    </div>
  );
}
