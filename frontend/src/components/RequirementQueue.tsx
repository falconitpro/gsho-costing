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
const groups = [
  "К проверке",
  "Конфликты",
  "Без поля",
  "Внутри БХ",
  "Готово",
  "Пропущено",
  "Все",
  "Похожие поля",
  "Условия объекта",
  "Из скана",
  "Единицы",
];
const methods: Record<string, string> = {
  exact: "Название",
  dictionary: "Словарь",
  learned: "Выбор специалиста в этой сделке",
  ai: "Подсказка ИИ",
  scan: "Скан",
  manual: "Вручную",
};

export default function RequirementQueue({ rows, items, draft, revision, url, save, run, pending }: Props) {
  const [group, choose] = useState(0);
  const [query, find] = useState("");
  const [page, turn] = useState(0);
  const [feedback, say] = useState("");
  const [compact, compactSet] = useState(false);
  const [later, defer] = useState<number[]>([]);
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
    const safe =
      !x.measurement &&
      (!x.confidence || x.confidence === "high") &&
      !x.skip &&
      !invalid &&
      !replace &&
      !x.internal &&
      !!row &&
      x.method === "exact" &&
      !same;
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
    list.filter((a) => !a.x.skip && !a.ready && !a.x.internal && !!a.x.suggestions?.length),
    list.filter((a) => !a.x.skip && a.x.route?.startsWith("Условия объекта")),
    list.filter((a) => !a.x.skip && a.x.fromScan),
    list.filter((a) => !a.x.skip && !!a.x.measurement),
  ];
  const active = sets[group].filter(({ x, row }) =>
    [x.name, x.value, x.file, x.quote, row?.name].join(" ").toLowerCase().includes(query.toLowerCase()),
  );
  const last = Math.max(0, Math.ceil(active.length / 8) - 1);
  const current = Math.min(page, last);
  const visible = active.slice(current * 8, current * 8 + 8);
  const separate = group === 2 && compact;
  const names = new Map<string, number>();
  const clean = (name: string) => name.trim().toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ");
  for (const r of rows) names.set(clean(r.name), 1);
  for (const x of items) if (!x.skip && x.name) names.set(clean(x.name), (names.get(clean(x.name)) || 0) + 1);
  const standalone = visible.filter(
    ({ x, invalid, ready, i }) =>
      !later.includes(i) &&
      !invalid &&
      !ready &&
      x.name &&
      names.get(clean(x.name)) === 1 &&
      !x.method &&
      !x.suggestions?.length &&
      !x.route?.startsWith("Условия объекта") &&
      x.quote &&
      !/^условие строки|: *условие строки|^тип$|^исполнение$|:$|^объект$/i.test(x.name) &&
      x.name.length >= 6,
  );
  const toSave = sets[4].filter((a) => !a.same);
  const candidates = active
    .filter(
      (a) =>
        !a.x.key &&
        !a.x.skip &&
        !a.x.internal &&
        !a.x.fromScan &&
        !a.x.route?.startsWith("Условия объекта") &&
        !a.ready &&
        a.x.quote &&
        a.x.method !== "manual",
    )
    .slice(0, 100);
  const exact = active.filter((a) => a.safe && !a.ready);
  const update = (i: number, patch: Partial<Item>) =>
    draft(items.map((v, j) => (i === j ? { ...v, ...patch } : v)));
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
              Точная привязка: {items.filter((x) => x.confidence === "high").length} · проверить соответствие:{" "}
              {items.filter((x) => x.confidence && x.confidence !== "high").length}
            </span>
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
                onClick={() =>
                  draft(items.map((x, i) => (exact.some((a) => a.i === i) ? { ...x, chosen: true } : x)))
                }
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
                      items.map((x, i) =>
                        map.has(i) ? { ...x, key: map.get(i), chosen: false, method: "ai" } : x,
                      ),
                    );
                    say(
                      "Предложено ИИ: " + links.length + " из " + candidates.length + ". Сверьте перед принятием.",
                    );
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
          {group === 2 && !!active.length && (
            <div className="bhline">
              <button aria-pressed={compact} onClick={() => compactSet(!compact)}>
                {compact ? "Вернуться к выбору полей" : "Проверить как отдельные условия"}
              </button>
            </div>
          )}
          {separate && (
            <p>
              Сверьте название и значение. Отдельное условие станет новым вопросом заводу. Повторы, строки без
              ясного названия и ручные правки проверяйте по одной. Отложенные строки остаются в очереди.
            </p>
          )}
          {separate
            ? visible.map(({ x, i, ready }) => (
                <div key={i} className="bhseparate">
                  <small>
                    № {i + 1} · {x.file} ·{" "}
                    {ready ? "Принято" : standalone.some((a) => a.i === i) ? "В пакет" : "Проверить отдельно"}
                  </small>
                  <div>
                    <b>{x.name}</b> · {x.value}
                  </div>
                  {standalone.some((a) => a.i === i) && (
                    <button onClick={() => defer([...later, i])}>Отложить</button>
                  )}
                  {later.includes(i) && !ready && (
                    <button onClick={() => defer(later.filter((v) => v !== i))}>Вернуть в пакет</button>
                  )}
                  {ready && <button onClick={() => update(i, { chosen: false })}>Отменить выбор</button>}
                </div>
              ))
            : visible.map(({ x, i, row, duplicate, replace, invalid, same, ready }) => {
                const edit = (patch: Partial<Item>) =>
                  update(i, {
                    ...patch,
                    method: "manual",
                    chosen: false,
                    skip: false,
                    remember: false,
                    measurement: patch.key
                      ? x.suggestions?.find((s) => s.key === patch.key)?.measurement
                      : undefined,
                    suggestions: patch.name !== undefined || patch.value !== undefined ? undefined : x.suggestions,
                  });
                return (
                  <article className="bhrequirement" key={i}>
                    <div>
                      <small>
                        № {i + 1} · {methods[x.method || ""] || "Источник"} · {x.file || "Ввод менеджера"}
                        {x.topic && x.method !== "manual" && " · " + x.topic}
                      </small>
                      <div>{x.quote || x.name || "Новое требование"}</div>
                      {x.confidence && (
                        <small>
                          Уверенность: {{ high: "высокая", medium: "средняя", low: "низкая" }[x.confidence]} ·{" "}
                          {x.explanation}
                        </small>
                      )}
                      {row && (
                        <small>
                          В карте: {row.requirement || "не задано"} {row.unit}
                        </small>
                      )}
                      {replace && <strong>Изменение снимет прежний ответ и решение по этой строке.</strong>}
                      {!x.key && x.route && <small>{x.route}</small>}
                      {x.fromScan && <strong>Скан: проверьте число, знак и единицу по оригиналу.</strong>}
                      {x.measurement && <strong>{x.measurement}</strong>}
                      {duplicate && (
                        <strong>
                          Несколько условий для одного поля. Разведите по разным полям или пропустите повтор.
                        </strong>
                      )}
                    </div>
                    <div>
                      {!x.internal && !!x.suggestions?.length && (
                        <div className="bhhints">
                          <small>{x.suggestions[0].reason} · выберите и проверьте</small>
                          {x.suggestions.map((s) => {
                            const target = targets.get(s.key);
                            return (
                              target && (
                                <button
                                  key={s.key}
                                  aria-pressed={x.key === s.key}
                                  onClick={() => edit({ key: s.key })}
                                >
                                  {target.name}
                                  {target.unit && " · " + target.unit} · {target.section}
                                  {target.requirement && " · уже заполнено"}
                                </button>
                              )
                            );
                          })}
                        </div>
                      )}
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
                      {x.method === "manual" &&
                        !x.fromScan &&
                        !!row &&
                        !same &&
                        !/^(custom|position|id)\./.test(row.key) &&
                        x.name &&
                        x.name.length >= 6 &&
                        x.name.length <= 120 &&
                        x.quote?.startsWith(x.name) &&
                        !/^(условие строки)|клети|выработ|тоннел|габариты груза/i.test(x.name) && (
                          <label>
                            <input
                              type="checkbox"
                              checked={!!x.remember}
                              onChange={(e) => update(i, { remember: e.target.checked })}
                            />{" "}
                            Запомнить связь в этой сделке для такого же исполнения
                          </label>
                        )}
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
                      {!x.skip && !x.chosen && !x.key && !x.internal && /[;\n]/.test(x.value) && (
                        <button
                          onClick={() => {
                            const parts = x.value
                              .split(/[;\n]/)
                              .map((t) => t.trim())
                              .filter(Boolean);
                            if (parts.length < 2 || items.length + parts.length - 1 > 500) {
                              say("Нужны две непустые части, всего до 500 строк.");
                              return;
                            }
                            const children = parts.map((value, n) => ({
                              ...x,
                              name: (x.name === x.value ? value : (x.name || "Условие") + " · " + (n + 1)).slice(
                                0,
                                512,
                              ),
                              quote: x.quote || x.value,
                              value,
                              suggestions: undefined,
                              route: undefined,
                              method: "manual",
                              chosen: false,
                              remember: false,
                              measurement: undefined,
                            }));
                            draft([...items.slice(0, i), ...children, ...items.slice(i + 1)]);
                            defer([]);
                            find("");
                            choose(6);
                            turn(Math.floor(i / 8));
                            say("Разделено: " + parts.length + ". Проверьте части по исходной цитате.");
                          }}
                        >
                          Разделить по строкам или «;»
                        </button>
                      )}
                      <button onClick={() => update(i, { skip: !x.skip, chosen: false })}>
                        {x.skip ? "Вернуть" : "Пропустить"}
                      </button>
                    </div>
                  </article>
                );
              })}
          {separate && !!standalone.length && (
            <button
              onClick={() => {
                const indices = new Set(standalone.map((a) => a.i));
                draft(items.map((x, i) => (indices.has(i) ? { ...x, chosen: true } : x)));
                say("Отмечено отдельных требований: " + indices.size + ". Пока не сохранено.");
              }}
            >
              Проверено на этой странице · {standalone.length}
            </button>
          )}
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
                  defer([]);
                  compactSet(false);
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
