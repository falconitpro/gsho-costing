import { useEffect, useRef, useState } from "react";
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
  const [reviewTerms, showTerms] = useState(false);
  const clock = useRef({ start: 0, last: 0, active: 0, clicks: 0, edits: 0, selects: 0 });
  const hasItems = items.length > 0;
  useEffect(() => {
    const now = performance.now();
    clock.current = { start: now, last: now, active: 0, clicks: 0, edits: 0, selects: 0 };
    if (!hasItems) {
      showTerms(false);
      choose(0);
      turn(0);
      find("");
      defer([]);
      compactSet(false);
      say("");
    }
    const pause = () => {
      clock.current.last = 0;
    };
    document.addEventListener("visibilitychange", pause);
    return () => document.removeEventListener("visibilitychange", pause);
  }, [hasItems, url]);
  const touch = () => {
    const m = clock.current;
    const now = performance.now();
    if (m.last && now - m.last <= 60000) m.active += now - m.last;
    m.last = now;
    return m;
  };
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
  const structured = new Set(active.filter(({x,invalid,replace,ready})=>
    !invalid && !replace && !ready && !x.skip && !x.internal && !x.fromScan && !x.measurement &&
    !!x.file?.includes("табл.") && !!x.quote?.includes(" | ") && !x.route?.startsWith("Условия объекта") &&
    (x.method==="limit" || (!x.key && !x.suggestions?.length && !x.name?.startsWith("Условие строки") && x.name!==x.value))
  ).map(a=>a.i));
  const terms = visible.filter(
    ({ x, row, ready, invalid, replace, i }) =>
      row &&
      !ready &&
      !invalid &&
      !replace &&
      !x.skip &&
      !x.internal &&
      !x.fromScan &&
      !x.measurement &&
      !x.suggestions?.length &&
      x.method === "dictionary" &&
      x.confidence === "medium" &&
      !!x.quote &&
      !!row.unit &&
      !later.includes(i) &&
      /^(?:(?:не менее|не более|от|до|>=|<=|≥|≤|>|<|=)\s*)?\d+(?:[.,]\d+)?\s*[^\d\s]+[³²]?$/i.test(x.value.trim()),
  );
  const previewTerms = reviewTerms && terms.length > 0 && !separate;
  const update = (i: number, patch: Partial<Item>) =>
    draft(items.map((v, j) => (i === j ? { ...v, ...patch } : v)));
  function openAll() {
    showTerms(false);
    choose(6);
    find("");
    turn(Math.floor(items.length / 8));
  }
  return (
    <div
      className="bhqueue"
      onClickCapture={(e) => {
        const btn = (e.target as HTMLElement).closest("button");
        if (btn && !btn.hasAttribute("data-measure")) touch().clicks++;
      }}
      onChangeCapture={(e) => {
        if (e.target instanceof HTMLSelectElement) touch().selects++;
      }}
      onBlurCapture={(e) => {
        if (e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement) {
          if (e.target.dataset.edited) {
            touch().edits++;
            delete e.target.dataset.edited;
          }
        }
      }}
      onInputCapture={(e) => {
        if (e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement)
          e.target.dataset.edited = "1";
        touch();
      }}
    >
      {!!items.length && (
        <>
          <div className="bhline">
            <strong>Разбор требований · {items.length}</strong>
            <span>
              Осталось проверить: {sets[0].length} · готово: {sets[4].length}
            </span>
            <span>
              Связано с картой: {list.filter((a) => a.row && !a.x.skip).length} · без изменений:{" "}
              {list.filter((a) => a.same && !a.x.skip).length}
            </span>
            <button
              data-measure=""
              onClick={() => {
                const m = touch();
                say(
                  "С появления очереди: " +
                    Math.round((m.last - m.start) / 1000) +
                    " с · между действиями: " +
                    Math.round(m.active / 1000) +
                    " с · кнопки: " +
                    m.clicks +
                    " · правки и поиск: " +
                    m.edits +
                    " · выбор из списков: " +
                    m.selects +
                    ". Исключены интервалы свыше минуты и смена вкладки. Только текущий экран, без отправки статистики.",
                );
              }}
            >
              Замер работы
            </button>
          </div>
          <div className="bhline">
            {groups.map(
              (label, i) =>
                (i === group || i === 0 || i === 6 || sets[i].length > 0) && (
                  <button
                    key={label}
                    aria-pressed={group === i}
                    onClick={() => {
                      choose(i);
                      showTerms(false);
                      turn(0);
                    }}
                  >
                    {label} · {sets[i].length}
                  </button>
                ),
            )}
          </div>
          <div className="bhline">
            <input
              type="search"
              placeholder="Параметр, цитата, файл"
              aria-label="Поиск требований"
              value={query}
              onChange={(e) => {
                find(e.target.value);
                showTerms(false);
                turn(0);
              }}
            />
            {!separate && !!terms.length && (
              <button aria-expanded={previewTerms} onClick={() => showTerms(!previewTerms)}>
                {previewTerms ? "Вернуться к строкам" : "Сверить словарь · " + terms.length}
              </button>
            )}
            {!previewTerms && !!structured.size && <button onClick={()=>{
              draft(items.map((x,i)=>structured.has(i)?{...x,chosen:true}:x));choose(4);turn(0);find("");
              say("Сверьте выбранные строки. До сохранения карта не изменится.");
            }}>В предпросмотр без замен · {structured.size}</button>}
            {!previewTerms && !!exact.length && (
              <button
                onClick={() =>
                  draft(items.map((x, i) => (exact.some((a) => a.i === i) ? { ...x, chosen: true } : x)))
                }
              >
                Принять точные по фильтру · {exact.length}
              </button>
            )}
            {!previewTerms && !!candidates.length && (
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
          {!previewTerms && !!candidates.length && (
            <small>
              ИИ получает названия, разделы и единицы через шлюз CRM. Значения не
              меняет. Точные совпадения принимаются только в пустые поля.
            </small>
          )}
          {!active.length && <p>В этой группе нет строк. Откройте «Все» или измените поиск.</p>}
          {group === 2 && !!active.length && !previewTerms && (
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
          {previewTerms ? (
            <section className="twterms" aria-label="Проверка связей">
              <p>
                Сверьте каждое условие с полем карты. Только пустые поля на этой странице, без пересчёта единиц.
                Это не подтверждение завода.
              </p>
              {terms.map(({ x, row, i }) => (
                <div key={i}>
                  <span>
                    <small>
                      № {i + 1} · {x.file}
                    </small>
                    {x.quote}
                  </span>
                  <span>
                    <small>{row?.section}</small>
                    {row?.name}: <b>{x.value}</b>
                  </span>
                  <button onClick={() => defer([...later, i])}>Отложить</button>
                </div>
              ))}
              <button
                className="bhmain"
                onClick={() => {
                  const indices = new Set(terms.map((a) => a.i));
                  draft(items.map((x, i) => (indices.has(i) ? { ...x, chosen: true } : x)));
                  showTerms(false);
                  say("Отмечено: " + indices.size + ". В карту не записано. Отменить выбор можно в «Готово».");
                }}
              >
                Подтверждаю связи · {terms.length}
              </button>
            </section>
          ) : separate ? (
            visible.map(({ x, i, ready }) => (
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
          ) : (
            visible.map(({ x, i, row, duplicate, replace, invalid, same, ready }) => {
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
                        title={
                          x.skip
                            ? "Верните строку в разбор"
                            : duplicate
                              ? "Сначала устраните повтор поля"
                              : invalid
                                ? "Укажите название и значение или выберите поле карты"
                                : undefined
                        }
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
            })
          )}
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
          {last > 0 && !previewTerms && (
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
              title={
                pending
                  ? "Завершите проверку сканов"
                  : sets[0].length
                    ? "Проверьте или пропустите оставшиеся строки"
                    : !toSave.length
                      ? "Нет изменений для записи"
                      : toSave.length > 500
                        ? "Разделите пакет на части до 500 строк"
                        : undefined
              }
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
