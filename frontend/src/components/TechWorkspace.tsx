import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import type { Overview, Position, GridRow as Row } from "./TechnicalFlow";
import type { useGrid } from "./TechGrid";
import type { Analysis } from "./TechnicalPilot";
import Machine from "./TechMachine";
import { Icon } from "./SideNav";
import "./techWorkspace.css";

type Props = {
  number: string;
  desk: Overview;
  p: Position;
  tab: number;
  grid: ReturnType<typeof useGrid>;
  discard?: () => void;
  base: string;
  locked: boolean;
  busy: boolean;
  message: string;
  error: boolean;
  refresh: () => void;
  leave: () => void;
  navigate: (p: Position, t: number) => void;
  accept: (keys: string[]) => void;
  undo: ReactNode;
  decision: (r: Row) => ReactNode;
  tools: (inspect: (name: string, keys?: string[]) => void) => ReactNode;
};
const names: Record<number, string> = {
  0: "Характеристики",
  1: "Требования",
  2: "Завод",
  3: "Ответ завода",
  4: "База знаний",
  5: "История",
  6: "Сравнение",
  7: "Спецификация",
  8: "Решения",
  9: "Расчёт",
};
const menu: [number, string][] = [
  [0, "board"],
  [2, "clients"],
  [8, "tasks"],
  [9, "summary"],
  [7, "catalog"],
];
const filters = ["Все", "Отклонения", "Проверить", "Нет ответа", "Внутренние"];
function category(r: Row, kind?: string) {
  if (r.internal) return 4;
  if (r.blocked) return 2;
  const result = r.axes?.compliance.result || r.preliminary?.result;
  if (kind === "diff" || result === "mismatch" || r.state === "diff") return 1;
  if (!r.answer?.value) return 3;
  if (
    kind === "conflict" ||
    r.cross ||
    r.dependency_review ||
    r.warning ||
    r.missingParts ||
    r.worklist === "checkLink" ||
    r.state === "review" ||
    result === "variants" ||
    r.answer.confirmation === "Нет / 否" ||
    r.quality?.some((x) => x.field !== "hint")
  )
    return 2;
  return 0;
}
const group = (r: Row) => r.section || "Прочее";
const normalized = (s: string) => s.toLowerCase().replace(/ё/g, "е").trim();
function positionLabel(p: Position) {
  return (
    p.data?.rows.find((r) => r.key === "common.model")?.answer?.value ||
    p.data?.recipient_name ||
    "Без карты"
  );
}
function Figure({ p }: { p: Position }) {
  const type = (p.data?.profile || p.intake?.profile || "") + " " + p.model;
  if (/пдм|lhd|погрузочно-доставоч/i.test(type)) return <Machine m />;
  if (/самосвал|truck/i.test(type)) return <Machine m={false} />;
  return <Icon k="fleet" />;
}
export default function TechWorkspace({
  number,
  desk,
  p,
  tab,
  grid,
  base,
  locked,
  busy,
  message,
  error,
  refresh,
  leave,
  navigate,
  accept,
  undo,
  decision,
  tools,
  discard,
}: Props) {
  const [density, dense] = useState(() => {
    try {
      const pref = localStorage.getItem("tech.workspace.density");
      if (pref && ["roomy", "compact", "tight"].includes(pref)) return pref;
    } catch {
      /* Только на время сеанса */
    }
    return "compact";
  });
  const [full, expand] = useState(false);
  const [filter, setFilter] = useState(0),
    [query, search] = useState("");
  const [subset, limit] = useState<{ name: string; keys: string[] }>();
  const [section, sectionSet] = useState("");
  const [fold, toggle] = useState<string[]>([]);
  const [key, inspectRow] = useState("");
  const [batch, review] = useState<{ revision: number; rows: Row[] }>();
  const [analysis, receive] = useState<{ url: string; data: Analysis }>();
  const [bookError, report] = useState("");
  const [revision, recheck] = useState(0);
  const [selected, pick] = useState("");
  const [hide, hideMessage] = useState(false);
  const root = useRef<HTMLDivElement>(null),
    scroll = useRef<HTMLDivElement>(null);
  const prior = useRef<HTMLElement | null>(null);
  const ready = !!p.data && !p.stale;
  const rows = ready ? p.data!.rows : [];
  const url = base + "/" + p.id + "/pilot?revision=" + p.revision;
  const analysisNow = analysis?.url === url ? analysis.data : undefined;
  const result = analysisNow?.state === "done" ? analysisNow : undefined;
  useEffect(() => {
    if (!ready || !desk.editable) return;
    let live = true,
      timer: number | undefined;
    const read = () =>
      api
        .get<Analysis>(url)
        .then((data) => {
          if (!live) return;
          receive({ url, data });
          if (data.state === "pending") timer = window.setTimeout(read, 10000);
        })
        .catch(() => {
          if (live) receive(undefined);
        });
    void read();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [url, ready, desk.editable, revision, tab]);
  useEffect(() => {
    const old = document.getElementById("root"),
      before = document.activeElement;
    const inert = old?.inert;
    if (old) old.inert = true;
    root.current?.focus();
    return () => {
      if (old) old.inert = !!inert;
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);
  useEffect(() => {
    hideMessage(false);
  }, [message, busy]);
  useEffect(() => {
    inspectRow("");
    review(undefined);
    report("");
    pick("");
  }, [p.id, p.revision, tab]);
  const byKey = new Map(result?.items?.map((x) => [x.key, x]));
  const lane = (r: Row) => category(r, byKey.get(r.key)?.kind);
  const counts = filters.map(
    (_, i) =>
      rows.filter((r) => (i === 0 ? !r.internal : lane(r) === i)).length,
  );
  const choices = Array.from(new Set(rows.map(group)));
  const visible = rows.filter(
    (r) =>
      (subset
        ? subset.keys.includes(r.key)
        : filter === 0
          ? !r.internal
          : lane(r) === filter) &&
      (!section || group(r) === section) &&
      normalized(
        [
          r.name,
          r.section,
          r.unit,
          r.requirement,
          r.answer?.value,
          r.decision?.final,
          r.proposal_draft?.value,
          r.hint,
        ].join(" "),
      ).includes(normalized(query)),
  );
  const sections = new Map<string, Row[]>();
  visible.forEach((r) => {
    const g = group(r);
    if (!sections.has(g)) sections.set(g, []);
    sections.get(g)!.push(r);
  });
  const eligible = visible
    .filter(
      (r) =>
        r.batch_match &&
        !r.internal &&
        !r.blocked &&
        !r.proposal_draft &&
        !fold.includes(group(r)),
    )
    .map((r) => ({ p, r }));
  const checked = eligible.filter(grid.picked);
  const matches = (checked.length ? checked : eligible).map((x) => x.r);
  const current = rows.find((r) => r.key === key);
  const index = new Map(rows.map((r) => [r.key, r]));
  const queue: { name: string; members: Row[]; impact?: string }[] = [];
  const grouped = new Set<string>();
  for (const d of result?.decisions || []) {
    const members = d.members.flatMap((k) => index.get(k) || []);
    if (d.resolved || !members.length) continue;
    queue.push({ name: d.title, members, impact: d.impact });
    members.forEach((r) => grouped.add(r.key));
  }
  for (const r of rows) {
    if (
      grouped.has(r.key) ||
      r.internal ||
      r.blocked ||
      r.offer ||
      r.batch_match
    )
      continue;
    if (
      lane(r) === 1 ||
      r.cross ||
      r.warning ||
      r.dependency_review ||
      r.missingParts ||
      r.worklist === "resolve" ||
      r.answer?.confirmation === "Нет / 否" ||
      r.axes?.compliance.result === "variants" ||
      byKey.get(r.key)?.kind === "conflict"
    )
      queue.push({ name: r.name, members: [r] });
  }
  const [groupIndex, setGroupIndex] = useState(0);
  const issue = queue[groupIndex] || queue[0];
  const active =
    issue?.members.find((r) => r.key === selected) || issue?.members[0];
  useEffect(() => {
    setGroupIndex(0);
  }, [p.id, p.revision, tab]);
  function clear() {
    grid.clear();
    toggle([]);
    limit(undefined);
    sectionSet("");
    setFilter(0);
    search("");
    if (scroll.current) scroll.current.scrollTop = 0;
  }
  function go(t: number, x = p) {
    if (locked) return;
    clear();
    inspectRow("");
    report("");
    navigate(x, t);
  }
  function inspect(name: string, keys?: string[]) {
    if (locked) return;
    go(0);
    if (keys?.length) limit({ name, keys });
    else search(name);
  }
  function open(r: Row) {
    prior.current = document.activeElement as HTMLElement;
    inspectRow(r.key);
  }
  function close() {
    inspectRow("");
    review(undefined);
    requestAnimationFrame(() => prior.current?.focus({ preventScroll: true }));
  }
  const overlay = !!(batch || current);
  useEffect(() => {
    const bg = root.current?.querySelector<HTMLElement>(".wxShell");
    if (bg) bg.inert = overlay;
    if (overlay) root.current?.querySelector<HTMLElement>(".wxClose")?.focus();
  }, [overlay]);
  function status(r: Row) {
    if (grid.dirty(p, r)) return "После записи";
    const n = lane(r),
      v = r.axes?.compliance.result || r.preliminary?.result;
    if (n === 1)
      return r.axes?.compliance.preliminary
        ? "Возможное отклонение"
        : "Отклонение";
    if (r.offer) return r.contract ? "КП и договор" : "Только КП";
    if (n !== 0) return filters[n];
    if (r.decision) return r.label;
    if (r.batch_match || v === "match" || r.state === "match")
      return "Совпадает";
    return r.worklist === "resolve"
      ? "Решить"
      : r.requirement
        ? "Сверить"
        : "Без ТЗ";
  }
  const article = (r: Row) => {
    const info = byKey.get(r.key),
      a = r.answer;
    return (
      <div className="wxArticle" key={p.revision + r.key}>
        <small>
          {group(r)} · {status(r)}
        </small>
        <h2>
          {r.name} {r.unit}
        </h2>
        <dl>
          <dt>ТЗ клиента</dt>
          <dd>{r.requirement || "Нет ограничения"}</dd>
          <dt>Ответ завода</dt>
          <dd>
            {a?.value || "Нет ответа"}
            <small>
              {a?.confirmed ? "Подтверждено" : "Не подтверждено"}{" "}
              {a?.checked_via}
            </small>
          </dd>
          <dt>Предлагаем в КП</dt>
          <dd>
            {r.decision?.final ||
              r.proposal_draft?.value ||
              r.concise ||
              a?.value ||
              "—"}
            <small>{r.offer ? "Допущено в КП" : "Без допуска в КП"}</small>
          </dd>
        </dl>
        {r.axes?.compliance.reason && (
          <p className={lane(r) === 1 ? "wxDiff" : ""}>
            {r.axes.compliance.reason}
          </p>
        )}
        {r.preliminary?.variants?.map((v) => (
          <p key={v.battery + v.value}>
            {v.battery} → {v.value} ·{" "}
            {v.result === "match"
              ? "В пределах ТЗ"
              : v.result === "mismatch"
                ? "Отклонение"
                : "Проверить"}
          </p>
        ))}
        {(r.insight || info) && (
          <div className="wxTip">
            <b>{r.insight?.title || "Подсказка по проверке"}</b>
            <p>{r.insight?.text || info?.technical}</p>
            {info?.detail && <p>{info.detail}</p>}
            {(r.insight?.question || info?.question) && (
              <p>{r.insight?.question || info?.question}</p>
            )}
          </div>
        )}
        {[
          r.warning,
          r.cross,
          r.missingParts,
          r.clientCheck,
          r.hint,
          r.passport &&
            "Из прошлой модели. Требуется новое подтверждение завода.",
          r.dependency_review &&
            "Изменена связанная характеристика. Сверьте прежнее решение.",
          ...(r.quality || []).map((f) => f.reason + " " + f.action),
        ]
          .filter(Boolean)
          .map((v, i) => (
            <p className="wxNote" key={i}>
              {v}
            </p>
          ))}
        <details>
          <summary>Источник и основания</summary>
          <p>
            {r.source?.file} {r.source?.sheet} {r.source?.page}
          </p>
          <p>{r.source?.quote || r.original || "Нет цитаты из ТЗ"}</p>
          <p>
            {a?.file} {a?.evidence}
          </p>
          <p>{r.manual_by}</p>
        </details>
        {r.decision && (
          <p>
            {r.label} · {r.decision.by} {r.decision.note}
          </p>
        )}
        {locked ? (
          <small>Завершите текущую операцию перед решением.</small>
        ) : (
          decision(r)
        )}
        {tab === 8 && (
          <button
            onClick={() =>
              inspect(
                issue.name,
                issue.members.map((m) => m.key),
              )
            }
            disabled={locked}
          >
            Открыть в таблице
          </button>
        )}
      </div>
    );
  };
  const download = async (kind: string) => {
    report("");
    try {
      await api.download(
        base +
          "/" +
          p.id +
          "/pilot-book?revision=" +
          p.revision +
          "&kind=" +
          kind,
      );
    } catch (e) {
      report((e as Error).message);
    }
  };
  const activeTab = [1, 3, 4, 6].includes(tab) ? 2 : tab === 5 ? 7 : tab;
  const mayWrite = desk.editable;
  const next = !ready
    ? 2
    : queue.length
      ? 8
      : rows.some((r) => !r.internal && !r.answer?.value)
        ? 2
        : desk.calculation
          ? 9
          : 7;
  const quick = [...menu].filter(([t]) => t !== 9 || desk.calculation);
  const allowed = (t: number) =>
    !locked &&
    (ready || t === 0 || t === 2) &&
    (![1, 2, 3, 4].includes(t) || mayWrite || (ready && t === 2));
  const scope = (i: number) => {
    clear();
    setFilter(i);
  };
  return createPortal(
    <div
      ref={root}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label="Техника · рабочее место"
      className={"bhflow wx " + density + (full ? " wxFull" : "")}
      onPointerDown={(e) => {
        const options = root.current?.querySelector<HTMLDetailsElement>(".wxOptions[open]");
        if (options && !options.contains(e.target as Node)) options.open = false;
      }}
      onKeyDown={(e) => {
        if (
          e.key === "Escape" &&
          !e.defaultPrevented &&
          !busy &&
          !document.querySelector("dialog[open],.sec-overlay")
        ) {
          const options = root.current?.querySelector<HTMLDetailsElement>(".wxOptions[open]");
          if (overlay) close();
          else if (options) options.open = false;
          else if (full) expand(false);
        }
      }}
    >
      <div className="wxShell">
        <div className="wxTop">
          <strong>Берг-Хаус</strong>
          <span>{number} / Техника</span>
          <b>{names[tab]}</b>
          <button
            disabled={locked}
            onClick={() => {
              refresh();
              recheck((x) => x + 1);
            }}
          >
            Обновить
          </button>
          <button disabled={locked} onClick={leave}>
            Прежний вид
          </button>
        </div>
        <div className="wxNav">
          {quick.map(([i, k]) => (
            <button
              key={i}
              aria-pressed={activeTab === i}
              disabled={!allowed(i)}
              onClick={() => go(i === 2 && !mayWrite ? 6 : i)}
            >
              <Icon k={k} />
              {names[i]}
              {i === 8 && queue.length > 0 && <b>{queue.length}</b>}
            </button>
          ))}
          {next !== activeTab && allowed(next) && (
            <div className="wxStep">
              <small>Следующий шаг</small>
              <button onClick={() => go(next)}>{names[next]} ›</button>
            </div>
          )}
          <small>
            {desk.gd
              ? "ЗГД"
              : desk.director
                ? "КД / ЗГД"
                : desk.editable
                  ? "Редактирование"
                  : "Просмотр"}
          </small>
        </div>
        <div className="wxMain">
          <div className="wxHead">
            {desk.positions.length <= 2 ? (
              <div className="wxMachines">
                {desk.positions.map((x, i) => (
                  <button
                    key={x.id}
                    disabled={locked}
                    aria-pressed={x.id === p.id}
                    onClick={() => go(!x.data || x.stale ? 0 : tab, x)}
                  >
                    <Figure p={x} />
                    <span>
                      <b>
                        {i + 1}. {x.model}
                      </b>
                      <small>
                        {positionLabel(x)} · {x.qty} шт.
                      </small>
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <select
                aria-label="Машина"
                disabled={locked}
                value={p.id}
                onChange={(e) =>
                  go(
                    0,
                    desk.positions.find((x) => x.id === e.target.value),
                  )
                }
              >
                {desk.positions.map((x, i) => (
                  <option value={x.id} key={x.id}>
                    {i + 1}. {x.model} × {x.qty} · {positionLabel(x)}
                  </option>
                ))}
              </select>
            )}
            <button aria-pressed={full} onClick={() => expand(!full)}>
              {full ? "Показать меню" : "На весь экран"}
            </button>
            {mayWrite && ready && tab === 0 && (
              <button
                className="bhmain"
                disabled={locked}
                onClick={() => go(3)}
              >
                Загрузить ответ
              </button>
            )}
            {tab !== 0 && (
              <button disabled={locked} onClick={() => go(0)}>
                К карте
              </button>
            )}
          </div>
          {(busy || (message && !hide) || bookError) && (
            <div
              role={error || bookError ? "alert" : "status"}
              className="wxNote"
            >
              {busy ? "Проверяем данные…" : bookError || message}
              {!busy && (
                <button
                  onClick={() => {
                    hideMessage(true);
                    report("");
                  }}
                >
                  Закрыть
                </button>
              )}
            </div>
          )}
          {discard && (
            <div className="wxNote">
              Есть несохранённый разбор.
              <button onClick={discard}>Сбросить черновик</button>
            </div>
          )}
          {!ready && tab !== 2 ? (
            <div className="wxPage">
              <h2>
                {p.stale ? "Требования изменились" : "Карта ещё не собрана"}
              </h2>
              <p>
                {p.stale
                  ? "Проверьте новую редакцию перед выпуском документов."
                  : "Сверьте требования и выберите изготовителя."}
              </p>
              {mayWrite ? (
                <button
                  className="bhmain"
                  disabled={locked}
                  onClick={() => go(2)}
                >
                  Подготовить запрос заводу
                </button>
              ) : (
                desk.restriction
              )}
            </div>
          ) : tab === 0 ? (
            <div className="wxCard">
              <div className="wxFilters">
                {[0, 1, 2, 3].map((i) => (
                  <button
                    key={i}
                    aria-pressed={!subset && filter === i}
                    onClick={() => scope(i)}
                  >
                    {filters[i]} <span>{counts[i]}</span>
                  </button>
                ))}
                <input
                  value={query}
                  aria-label="Поиск по карте"
                  placeholder="Найти параметр"
                  onChange={(e) => {
                    search(e.target.value);
                    toggle([]);
                    grid.clear();
                    if (scroll.current) scroll.current.scrollTop = 0;
                  }}
                />
                <select
                  aria-label="Плотность таблицы"
                  value={density}
                  onChange={(e) => {
                    const el = scroll.current,
                      first =
                        el &&
                        Array.from(el.querySelectorAll("tr[data-line]")).find(
                          (x) =>
                            x.getBoundingClientRect().top >=
                            el.getBoundingClientRect().top + 32,
                        ),
                      top = first?.getBoundingClientRect().top;
                    dense(e.target.value);
                    try {
                      localStorage.setItem(
                        "tech.workspace.density",
                        e.target.value,
                      );
                    } catch {
                      /* Только на время сеанса */
                    }
                    requestAnimationFrame(() => {
                      if (first && el?.scrollTop && top !== undefined)
                        el.scrollTop += first.getBoundingClientRect().top - top;
                    });
                  }}
                >
                  <option value="roomy">Свободно</option>
                  <option value="compact">Компактно</option>
                  <option value="tight">Плотно</option>
                </select>
                <details className="wxOptions">
                  <summary>Ещё</summary>
                  <div>
                    <label>
                      Раздел
                      <select
                        value={section}
                        onChange={(e) => {
                          sectionSet(e.target.value);
                          grid.clear();
                          toggle([]);
                          if (scroll.current) scroll.current.scrollTop = 0;
                          e.target.closest("details")?.removeAttribute("open");
                        }}
                      >
                        <option value="">Все разделы</option>
                        {choices.map((g) => (
                          <option key={g}>{g}</option>
                        ))}
                      </select>
                    </label>
                    {!!counts[4] && (
                      <button onClick={() => scope(4)}>
                        Внутри БХ · {counts[4]}
                      </button>
                    )}
                    {grid.controls(mayWrite, true)}
                    {undo}
                    <small>
                      Ввод сохраняется автоматически. Enter: ниже. Shift +
                      Enter: новая строка. Подтверждение завода и допуск в КП
                      независимы.
                    </small>
                  </div>
                </details>
              </div>
              {(subset || section || filter === 4) && (
                <div className="wxNote">
                  {subset?.name || section || "Внутри БХ"}{" "}
                  <button onClick={clear}>Все строки</button>
                </div>
              )}
              <div className="wxScroll" ref={scroll}>
                <table className="wxGrid">
                  <thead>
                    <tr>
                      <th>
                        {mayWrite && !!eligible.length && (
                          <input
                            type="checkbox"
                            aria-label="Выбрать доступные совпадения"
                            checked={checked.length === eligible.length}
                            onChange={(e) =>
                              grid.choose(eligible, e.target.checked)
                            }
                          />
                        )}
                      </th>
                      <th>Характеристика</th>
                      <th>ТЗ клиента</th>
                      <th>Ответ завода</th>
                      <th>Предлагаем в КП</th>
                      <th>Статус</th>
                    </tr>
                  </thead>
                  {Array.from(sections).map(([g, items]) => (
                    <tbody key={g}>
                      <tr className="wxGroup">
                        <th colSpan={6}>
                          <button
                            aria-expanded={!fold.includes(g)}
                            onClick={() => {
                              grid.clear();
                              toggle(
                                fold.includes(g)
                                  ? fold.filter((x) => x !== g)
                                  : [...fold, g],
                              );
                            }}
                          >
                            {fold.includes(g) ? "›" : "⌄"} {g} · {items.length}
                          </button>
                        </th>
                      </tr>
                      {!fold.includes(g) &&
                        items.map((r) => (
                          <tr
                            key={r.key}
                            data-line={r.key}
                            data-picked={grid.picked({ p, r })}
                          >
                            <td>
                              {mayWrite &&
                                r.batch_match &&
                                !r.internal &&
                                !r.blocked &&
                                !r.proposal_draft && (
                                  <input
                                    type="checkbox"
                                    aria-label={"Выбрать: " + r.name}
                                    checked={grid.picked({ p, r })}
                                    onChange={(e) =>
                                      grid.choose([{ p, r }], e.target.checked)
                                    }
                                  />
                                )}
                            </td>
                            <td>
                              <button
                                onClick={() => open(r)}
                                title={r.name + " " + r.unit}
                              >
                                {r.name} {r.unit}
                              </button>
                            </td>
                            <td>
                              <span title={r.requirement}>
                                {r.requirement || "—"}
                              </span>
                            </td>
                            <td>
                              {grid.cell(
                                p,
                                r,
                                "factory",
                                mayWrite && !busy,
                                desk.director,
                                true,
                              )}
                            </td>
                            <td>
                              {grid.cell(
                                p,
                                r,
                                "proposal",
                                mayWrite && !busy,
                                desk.director,
                                true,
                              )}
                            </td>
                            <td>
                              <button
                                data-tone={grid.dirty(p, r) ? 0 : lane(r)}
                                onClick={() => open(r)}
                              >
                                {status(r)}
                                {[1, 2].includes(lane(r)) ? " ›" : ""}
                              </button>
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  ))}
                </table>
                {!visible.length && (
                  <p>
                    Нет подходящих строк.{" "}
                    <button onClick={clear}>Сбросить фильтры</button>
                  </p>
                )}
              </div>
              {grid.bar}
              <div className="wxFoot" hidden={!!grid.count}>
                <span>
                  {visible.length} строк · v{p.revision}
                </span>
                {!mayWrite && <span>Только чтение</span>}
                {mayWrite && !!matches.length && (
                  <button
                    disabled={locked}
                    onClick={(e) => {
                      prior.current = e.currentTarget;
                      review({ revision: p.revision, rows: matches });
                    }}
                  >
                    {checked.length
                      ? "Принять выбранные"
                      : "Принять совпадения"}{" "}
                    · {matches.length}
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div key={p.id + ":" + tab} className="wxPage">
              {activeTab === 2 && (
                <div className="bhline">
                  {(mayWrite ? [1, 2, 3, 6, 4] : [6]).map((i) => (
                    <button
                      key={i}
                      aria-pressed={tab === i}
                      disabled={!allowed(i)}
                      onClick={() => go(i)}
                    >
                      {i === 2 ? "Запрос заводу" : names[i]}
                    </button>
                  ))}
                  {ready && result?.format === 2 && (
                    <button
                      disabled={locked}
                      onClick={() => void download("factory")}
                    >
                      Дозапрос RU / 中文 · Excel
                    </button>
                  )}
                </div>
              )}
              {activeTab === 7 && (
                <div className="bhline">
                  {[7, 5].map((i) => (
                    <button
                      key={i}
                      aria-pressed={tab === i}
                      disabled={!allowed(i)}
                      onClick={() => go(i)}
                    >
                      {names[i]}
                    </button>
                  ))}
                  {result?.format === 2 && (
                    <button
                      disabled={locked}
                      onClick={() => void download("internal")}
                    >
                      Внутренний проект · Excel
                    </button>
                  )}
                </div>
              )}
              {tab === 9 &&
                result?.configurations?.map((c) => (
                  <p key={c.battery}>
                    <b>АКБ {c.battery} кВт·ч</b> · масса {c.mass} кг · нагрузка{" "}
                    {c.payload} кг{" "}
                    {c.delta !== null && c.delta < 0 && (
                      <span className="wxDiff"> · {c.delta} кг</span>
                    )}
                  </p>
                ))}
              {tab === 8 && (
                <>
                  {undo}
                  {active ? (
                    <div className="wxQueue">
                      <div>
                        <b>К разбору · {queue.length}</b>
                        {queue.map((x, i) => (
                          <button
                            key={i}
                            aria-pressed={issue === x}
                            onClick={() => {
                              setGroupIndex(i);
                              pick("");
                            }}
                          >
                            {x.name}
                            <small>
                              {status(x.members[0])}
                              {x.members.length > 1
                                ? " · строк: " + x.members.length
                                : ""}
                            </small>
                          </button>
                        ))}
                      </div>
                      <div className="wxArticle" key={issue.name}>
                        {issue.impact && <p>{issue.impact}</p>}
                        {issue.members.length > 1 && (
                          <div className="bhline">
                            {issue.members.map((x) => (
                              <button
                                key={x.key}
                                aria-pressed={x === active}
                                onClick={() => pick(x.key)}
                              >
                                {x.name}
                              </button>
                            ))}
                          </div>
                        )}
                        {article(active)}
                      </div>
                    </div>
                  ) : (
                    <p>
                      Нет открытых исключений. Подтверждения завода проверяйте в
                      карте.
                    </p>
                  )}
                </>
              )}
              <fieldset disabled={busy}>{tools(inspect)}</fieldset>
            </div>
          )}
        </div>
      </div>
      {overlay && (
        <div
          className="wxShade"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) close();
          }}
        >
          <div
            className="wxDrawer"
            role="dialog"
            aria-modal="true"
            aria-label={batch ? "Принятие совпадений" : "Разбор характеристики"}
          >
            <button className="wxClose" disabled={busy} onClick={close}>
              Закрыть ×
            </button>
            {error && message && <p className="wxNote" role="alert">{message}</p>}
            {batch ? (
              <>
                <h2>Принятие · {batch.rows.length}</h2>
                <p>
                  Позиция: {p.model} · v{batch.revision}. Эти строки станут
                  доступны для КП и договора. Документы не отправляются.
                </p>
                {batch.rows.map((r) => (
                  <p key={r.key}>
                    <b>{r.name}</b>
                    <br />
                    {r.requirement || "Нет ограничения"} → {r.answer?.value}
                  </p>
                ))}
                <button
                  className="bhmain"
                  disabled={locked || p.revision !== batch.revision}
                  onClick={() => {
                    close();
                    accept(batch.rows.map((r) => r.key));
                  }}
                >
                  Подтвердить принятие · {batch.rows.length}
                </button>
              </>
            ) : (
              current && article(current)
            )}
          </div>
        </div>
      )}
    </div>,
    document.body,
  );
}
