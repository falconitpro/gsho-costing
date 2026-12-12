import { useState } from "react";
import { api } from "../api";
import type { Item } from "./TechnicalFlow";

type Target = {
  key: string;
  name: string;
  unit: string;
  section: string;
  requirement: string;
  answer?: unknown;
  decision?: unknown;
};
type Props = {
  rows: Target[];
  items: Item[];
  draft: (items: Item[]) => void;
  revision: number;
  url: string;
  save: (body: object) => void;
  run: (task: () => Promise<unknown>, message?: string) => void;
  pending: boolean;
};
const groups = ["К проверке", "Конфликты", "Без поля", "Внутри БХ", "Готово", "Пропущено", "Все"];
const methods: Record<string, string> = {
  exact: "Название",
  dictionary: "Словарь",
  ai: "Подсказка ИИ",
  scan: "Скан",
  manual: "Вручную",
};

export default function RequirementQueue({ rows, items, draft, revision, url, save, run, pending }: Props) {
  const [group, choose] = useState(0);
  const [query, find] = useState("");
  const [page, turn] = useState(0);
  const [feedback, say] = useState("");
  const [started] = useState(() => Date.now());
  const [actions, count] = useState(0);
  const targets = new Map(rows.map((r) => [r.key, r]));
  const counts = new Map<string, number>();
  for (const x of items) if (x.key && !x.skip) counts.set(x.key, (counts.get(x.key) || 0) + 1);
  const list = items.map((x, i) => {
    const row = targets.get(x.key || "");
    const same = !!row && !!row.requirement && row.requirement.trim() === x.value.trim() && !x.internal;
    const duplicate = !!x.key && (counts.get(x.key) || 0) > 1;
    const replace = !!row && !same && !!(row.requirement || row.answer || row.decision);
    const invalid = !x.value.trim() || (!x.key && !x.name?.trim()) || (!!x.key && !row) || duplicate;
    const ready = !x.skip && !invalid && (same || x.chosen);
    const safe = !x.skip && !invalid && !replace && !x.internal && !!row && x.method === "exact" && !same;
    return { x, i, row, same, duplicate, replace, invalid, ready, safe };
  });
  const sets = [
    list.filter((a) => !a.x.skip && !a.ready),
    list.filter((a) => !a.x.skip && (a.duplicate || a.replace)),
    list.filter((a) => !a.x.skip && !a.x.key && !a.x.internal),
    list.filter((a) => !a.x.skip && a.x.internal),
    list.filter((a) => a.ready),
    list.filter((a) => a.x.skip),
    list,
  ];
  const active = sets[group].filter(({ x, row }) =>
    [x.name, x.value, x.file, x.quote, row?.name].join(" ").toLowerCase().includes(query.toLowerCase()),
  );
  const last = Math.max(0, Math.ceil(active.length / 8) - 1);
  const current = Math.min(page, last);
  const toSave = sets[4].filter((a) => !a.same);
  const candidates = active
    .filter((a) => !a.x.key && !a.x.skip && !a.x.internal && !a.ready && a.x.quote && a.x.method !== "manual")
    .slice(0, 100);
  const exact = active.filter((a) => a.safe && !a.ready);
  const update = (i: number, patch: Partial<Item>) => draft(items.map((v, j) => (i === j ? { ...v, ...patch } : v)));
  function openAll() {
    choose(6);
    find("");
    turn(Math.floor(items.length / 8));
  }
  return (
    <div
      className="bhqueue"
      onClickCapture={(e) => {
        if ((e.target as HTMLElement).closest("button")) count((n) => n + 1);
      }}
    >
      {!!items.length && (
        <>
          <div className="bhline">
            <strong>Разбор требований · {items.length}</strong>
            <span>
              Связано с картой: {list.filter((a) => a.row && !a.x.skip).length} · без изменений:{" "}
              {list.filter((a) => a.same && !a.x.skip).length}
            </span>
            <button
              onClick={() =>
                say(
                  "С открытия вкладки: " +
                    Math.round((Date.now() - started) / 1000) +
                    " с · нажатий кнопок очереди до замера: " +
                    actions +
                    ". Включая паузы, без учёта набора текста.",
                )
              }
            >
              Замер работы
            </button>
          </div>
          <div className="bhline">
            {groups.map((label, i) => (
              <button
                key={label}
                aria-pressed={group === i}
                onClick={() => {
                  choose(i);
                  turn(0);
                }}
              >
                {label} · {sets[i].length}
              </button>
            ))}
          </div>
          <div className="bhline">
            <input
              type="search"
              placeholder="Параметр, цитата, файл"
              aria-label="Поиск требований"
              value={query}
              onChange={(e) => {
                find(e.target.value);
                turn(0);
              }}
            />
            {!!exact.length && (
              <button
                onClick={() => draft(items.map((x, i) => (exact.some((a) => a.i === i) ? { ...x, chosen: true } : x)))}
              >
                Принять точные по фильтру · {exact.length}
              </button>
            )}
            {!!candidates.length && (
              <button
                onClick={() =>
                  run(async () => {
                    const links = await api.post<{ index: number; key: string }[]>(url + "/suggest-links", {
                      revision,
                      items: candidates.map((a) => a.x),
                    });
                    const map = new Map(links.map((l) => [candidates[l.index].i, l.key]));
                    draft(
                      items.map((x, i) => (map.has(i) ? { ...x, key: map.get(i), chosen: false, method: "ai" } : x)),
                    );
                    say("Предложено ИИ: " + links.length + " из " + candidates.length + ". Сверьте перед принятием.");
                    choose(0);
                    turn(0);
                  })
                }
              >
                Предложить связи через ИИ · {candidates.length}
              </button>
            )}
          </div>
          {feedback && <p role="status">{feedback}</p>}
          <small>
            ИИ получает выбранные по фильтру строки и названия параметров через настройки CRM. Значения не меняет.
            Точные совпадения принимаются только в пустые поля.
          </small>
          {!active.length && <p>В этой группе нет строк. Откройте «Все» или измените поиск.</p>}
          {active.slice(current * 8, current * 8 + 8).map(({ x, i, row, duplicate, replace, invalid, same, ready }) => {
            const edit = (patch: Partial<Item>) =>
              update(i, { ...patch, method: "manual", chosen: false, skip: false });
            return (
              <article className="bhrequirement" key={i}>
                <div>
                  <small>
                    № {i + 1} · {methods[x.method || ""] || "Источник"} · {x.file || "Ввод менеджера"}
                  </small>
                  <div>{x.quote || x.name || "Новое требование"}</div>
                  {row && (
                    <small>
                      В карте: {row.requirement || "не задано"} {row.unit}
                    </small>
                  )}
                  {replace && <strong>Изменение снимет прежний ответ и решение по этой строке.</strong>}
                  {duplicate && (
                    <strong>Несколько условий для одного поля. Разведите по разным полям или пропустите повтор.</strong>
                  )}
                </div>
                <div>
                  <select
                    disabled={x.internal}
                    aria-label="Характеристика"
                    value={x.key || ""}
                    onChange={(e) => edit({ key: e.target.value })}
                  >
                    <option value="">Отдельное условие</option>
                    {rows.map((r) => (
                      <option key={r.key} value={r.key}>
                        {r.name} · {r.unit} · {r.section}
                      </option>
                    ))}
                  </select>
                  {!x.key && (
                    <input
                      aria-label="Название условия"
                      placeholder="Название условия"
                      value={x.name || ""}
                      onChange={(e) => edit({ name: e.target.value })}
                    />
                  )}
                  <textarea
                    aria-label="Значение требования"
                    rows={2}
                    placeholder="Значение с единицей"
                    value={x.value}
                    onChange={(e) => edit({ value: e.target.value })}
                  />
                  <label>
                    <input
                      type="checkbox"
                      checked={!!x.internal}
                      onChange={(e) => edit({ internal: e.target.checked, key: "" })}
                    />{" "}
                    Внутри БХ
                  </label>
                </div>
                <div>
                  {same && !duplicate ? (
                    <small>Уже в карте</small>
                  ) : (
                    <button
                      disabled={invalid || x.skip}
                      aria-pressed={!!ready}
                      onClick={() => update(i, { chosen: !x.chosen })}
                    >
                      {ready ? "Принято" : replace ? "Заменить" : "Принять"}
                    </button>
                  )}
                  <button onClick={() => update(i, { skip: !x.skip, chosen: false })}>
                    {x.skip ? "Вернуть" : "Пропустить"}
                  </button>
                </div>
              </article>
            );
          })}
          {last > 0 && (
            <div className="bhline">
              <button disabled={!current} onClick={() => turn(current - 1)}>
                Назад
              </button>
              <span>
                Страница {current + 1} из {last + 1}
              </span>
              <button disabled={current === last} onClick={() => turn(current + 1)}>
                Далее
              </button>
            </div>
          )}
        </>
      )}
      <div className="bhline">
        <button
          onClick={() => {
            openAll();
            draft([...items, { value: "", method: "manual" }]);
          }}
        >
          Добавить строку
        </button>
        {!!items.length && (
          <>
            <button
              className="bhmain"
              disabled={pending || !!sets[0].length || !toSave.length || toSave.length > 500}
              onClick={() => save({ action: "requirements", items: toSave.map((a) => a.x) })}
            >
              Сохранить в карту · {toSave.length}
            </button>
            <span>
              Осталось проверить: {sets[0].length} · пропущено: {sets[5].length}
            </span>
            {!toSave.length && !sets[0].length && (
              <button
                onClick={() => {
                  draft([]);
                  choose(0);
                  find("");
                  say("");
                }}
              >
                Закрыть разбор без записи
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
