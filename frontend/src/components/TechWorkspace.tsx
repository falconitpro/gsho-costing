import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router-dom";
import { BrandImg } from "./BrandLogo";
import { api } from "../api";
import type { Overview, Position, GridRow as Row } from "./TechnicalFlow";
import type { useGrid } from "./TechGrid";
import type { Analysis } from "./TechnicalPilot";
import Machine from "./TechMachine";
import { Icon } from "./SideNav";
import "./techWorkspace.css";
import { tasks, filters, origin, coverage, rowStatus, sharedReason, readyForOffer, noFactoryValue, differs, remainingWork } from "./techTasks";
import DealBoard from "./TechDealBoard";
import { EditionPicker, DecisionBrief } from "./TechChoice";
import PilotRun, { runStatus, unavailable } from "./PilotRun";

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
  linkDraft: (key:string)=>void;
  undo: ReactNode;
  decision: (r: Row) => ReactNode;
  tools: (
    inspect: (name: string, keys?: string[], x?: Position) => void,
    notify: (data: Analysis) => void,
    part: string,
  ) => ReactNode;
  aside: (kind: string, inspect: (name: string, keys?: string[], x?: Position) => void) => ReactNode;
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
  10: "Сделка",
};
const parts: [string, string][] = [
  ["machines", "Машины"],
  ["questions", "Вопросы и дозапросы"],
  ["terms", "Требования и обязательства"],
  ["checks", "Проверки"],
  ["run", "Разбор и расчёт"],
  ["release", "Выпуск по сделке"],
];
const sides: Record<string, string> = {
  quick: "Быстрая сверка с оригиналом",
  ai: "Вопросы заводу и черновик спецификации",
  handbook: "Инженерный справочник",
  guide: "Помощник по исходным строкам",
  fields: "Поля профилей",
};
const menu: [number, string][] = [
  [10, "deals"],
  [0, "board"],
  [2, "clients"],
  [8, "tasks"],
  [9, "summary"],
  [7, "catalog"],
];
const group = (r: Row) => r.section || "Прочее";
const normalized = (s: string) => s.toLowerCase().replace(/ё/g, "е").trim();
function positionLabel(p: Position) {
  return (
    p.data?.rows.find((r) => r.key === "common.model")?.answer?.value ||
    p.data?.recipient_name ||
    "Без карты"
  );
}
function progress(p:Position) {
  if(!p.data||p.stale)return "";
  const rows=p.data.rows.filter(r=>!r.internal);
  return rows.length ? "КП "+rows.filter(readyForOffer).length+"/"+rows.length+" · " : "";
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
  linkDraft,
  undo,
  decision,
  tools,
  aside,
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
  const [subset, limit] = useState<{ name: string; keys: string[]; source?:string; facts?:boolean; revision?:number }>();
  const [attested,attest]=useState("");
  const [section, sectionSet] = useState("");
  const [fold, toggle] = useState<string[]>([]);
  const [key, inspectRow] = useState("");
  const [batch, review] = useState<{ revision: number; rows: Row[]; facts:boolean }>();
  const [analysis, receive] = useState<{ url: string; data: Analysis }>();
  const [bookError, report] = useState("");
  const [revision, recheck] = useState(0);
  const [selected, pick] = useState("");
  const [part, partSet] = useState("machines");
  const [side, sideSet] = useState("");
  const drawer = useRef<HTMLDivElement>(null);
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
    if (!ready || !desk.editable || tab === 8) return;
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
          if (live) receive({ url, data: unavailable });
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
    sideSet("");
  }, [p.id, p.revision, tab]);
  useEffect(() => {
    const first = side && drawer.current?.querySelector<HTMLDetailsElement>("details:not([open])");
    if (first) first.open = true;
  }, [side]);
  const { lane, checks, queue: allIssues, byKey, deviations, reviews } = tasks(rows, result);
  const sourceRows = new Map(rows.map(r=>[r.key,r]));
  function linkedValue(r: Row) {
    const draft=r.linked_draft||reviews.get(r.key)?.preliminary;
    const from=draft && sourceRows.get(draft.fromKey);
    if (!draft || !from || r.answer?.value || r.decision || r.offer ||
        grid.dirty(p,r) || grid.dirty(p,from)) return null;
    return <small title={draft.file}>Предварительно: {draft.value} · не подтверждено</small>;
  }
  const [focus, focusOn] = useState("");
  useEffect(()=>focusOn(""),[url,tab]);
  const disputed = [...reviews.values()].filter(v=>v.disputed);
  const queue=allIssues.filter(issue=>!focus||issue.members.some(r=>{
    const v=reviews.get(r.key);
    return focus==="ai"?v?.disputed:v?.category===focus;
  }));
  const matchesFilter = (r: Row, i:number) => i===0 ? !r.internal :
    i===6 ? readyForOffer(r) : i===3 ? noFactoryValue(r) :
    i===1 ? deviations.keys.has(r.key) : lane(r)===i;
  const counts = filters.map((_, i) => rows.filter(r=>matchesFilter(r,i)).length);
  const work=remainingWork(rows,lane,deviations.keys);
  const documents=new Map<string,Row[]>();
  for(const r of rows)if(r.source_group){
    if(!documents.has(r.source_group))documents.set(r.source_group,[]);
    documents.get(r.source_group)!.push(r);
  }
  const facts=rows.filter(r=>r.batch_fact);
  const documentCount=Array.from(documents.values()).reduce((n,rs)=>n+rs.length,0);
  function openDocument(source:string){
    const groupRows=documents.get(source);
    if(locked||!groupRows?.length)return;
    clear();
    limit({name:"Сверка: "+groupRows[0].document,source,revision:p.revision,keys:groupRows.map(r=>r.key)});
  }
  const sourceMode=!!subset?.source;
  const factMode=!!subset?.facts;
  const batchEligible=(r:Row)=>sourceMode ? r.source_group===subset?.source :
    factMode ? !!r.batch_fact : lane(r)===9;
  useEffect(()=>{
    if(subset?.revision!==undefined&&subset.revision!==p.revision)limit(undefined);
    attest("");
  },[subset,p.revision,p.id,query,section,fold]);
  const choices = Array.from(new Set(rows.map(group)));
  const visible = rows.filter(
    (r) =>
      (subset
        ? subset.keys.includes(r.key)
        : matchesFilter(r,filter)) &&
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
        batchEligible(r) &&
        !r.internal &&
        !r.blocked &&
        !r.proposal_draft &&
        !fold.includes(group(r)),
    )
    .map((r) => ({ p, r }));
  const checked = eligible.filter(grid.picked);
  const matches = (sourceMode||checked.length ? checked : eligible).map((x) => x.r);
  const signature=JSON.stringify([p.id,p.revision,subset?.source,matches.map(r=>r.key)]);
  const current = rows.find((r) => r.key === key);
  const issue =
    queue.find((x) => x.members.some((r) => r.key === selected)) || queue[0];
  const active =
    issue?.members.find((r) => r.key === selected) ||
    issue?.members.find(r=>focus==="ai"?reviews.get(r.key)?.disputed:reviews.get(r.key)?.category===focus) || issue?.members[0];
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
  function inspect(name: string, keys?: string[], x = p) {
    if (locked) return;
    go(0, x);
    if (keys?.length) limit({ name, keys });
    else search(name);
  }
  function open(r: Row) {
    prior.current = document.activeElement as HTMLElement;
    inspectRow(r.key);
  }
  function close() {
    if (side) {
      sideSet("");
      if (key) return;
    }
    inspectRow("");
    review(undefined);
    requestAnimationFrame(() => prior.current?.focus({ preventScroll: true }));
  }
  const overlay = !!(batch || current || side);
  useEffect(() => {
    const bg = root.current?.querySelector<HTMLElement>(".wxShell");
    if (bg) bg.inert = overlay;
    if (overlay) root.current?.querySelector<HTMLElement>(".wxClose")?.focus();
  }, [overlay]);
  const status = (r: Row) =>
    rowStatus(r, lane(r), !!linkedValue(r), grid.dirty(p, r));
  const article = (r: Row, known: string[] = []) => {
    const info = byKey.get(r.key), finding=reviews.get(r.key),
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
            {r.normalized_value&&<small>В единицах карты: {r.normalized_value}</small>}
            {!grid.dirty(p,r)&&r.nearby?.map(item=>{
              const other=sourceRows.get(item.key);
              if(!other?.answer?.value||grid.dirty(p,other))return null;
              return <details key={item.key}>
                <summary>Похожая строка: {other.name}</summary>
                <small>{other.section} · {other.answer.value} · {other.answer.file}</small>
                <p>{item.note} Это не подтверждение по текущей строке.</p>
                <button disabled={locked} onClick={()=>inspect("Сравнение источников",[r.key,item.key])}>Сопоставить две строки</button>
              </details>;
            })}
            {r.linked_draft&&linkedValue(r)&&<div>
              <small>Совпали условие и предел: {r.linked_draft.value} · {r.linked_draft.file}. Подтверждение не переносится.</small>
              {mayWrite&&<button disabled={locked||busy} onClick={()=>linkDraft(r.key)}>Внести в черновик без подтверждения</button>}
            </div>}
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
            <small>{readyForOffer(r) ? "Допущено в КП" : "Без допуска в КП"}</small>
          </dd>
        </dl>
        {finding && !grid.dirty(p,r) && <div className="wxFinding">
          <strong>{finding.category} · {finding.owner}</strong>
          {finding.priority && <small>{finding.priority}</small>}
          {!known.includes(finding.reason?.trim()) && <p>{finding.reason}</p>}
          {finding.preliminary && linkedValue(r) && <p>Предварительно: <strong>{finding.preliminary.value}</strong> · {finding.preliminary.file}. Это не ответ завода по данной строке.</p>}
          {finding.disputed && <small>ИИ выбрал разные вопросы{finding.tips.length===2?": "+finding.tips.join(" / "):""}. Это не заключение о соответствии.</small>}
          {!!finding.parts.length && <details><summary>Проверить условия · {finding.parts.length}</summary>
            <ul>{finding.parts.map((part,i)=><li key={i}>{part}</li>)}</ul></details>}
          <small>ТЗ: {finding.request||"сверить источник"} · Ответ: {finding.source||"нет ссылки"}</small>
          {!finding.approved && <details><summary>Черновик дозапроса</summary><p>{finding.question}</p></details>}
        </div>}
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
          <details className="wxTip">
            <summary>{r.insight?.title || "Подсказка по проверке"}</summary>
            {info && <small>{origin(info)}</small>}
            <p>{checks.get(r.key) || r.insight?.text || info?.technical}</p>
            {info?.semantic && <p>{info.semantic}</p>}
            {info?.detail && <p>{info.detail}</p>}
            {!checks.has(r.key) && (r.insight?.question || info?.question) && (
              <p>{r.insight?.question || info?.question}</p>
            )}
          </details>
        )}
        {[
          r.warning,
          r.cross,
          r.missingParts,
          r.clientCheck,
          r.hint && `Предварительно · ${r.manual_by || r.hint_origin || "Берг-Хаус"}: ${r.hint}`,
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
  const fast = rows.filter((r) => r.fast).length + (p.data?.composites?.length || 0);
  const flagged = rows.filter((r) => !r.internal && r.quality?.length);
  const common = issue ? sharedReason(issue.members, reviews) : "";
  const mayWrite = desk.editable;
  const next = !ready
    ? 2
    : allIssues.length
      ? 8
      : rows.some((r) => !r.internal && !r.answer?.value)
        ? 2
        : desk.calculation
          ? 9
          : 7;
  const quick = [...menu].filter(([t]) => t !== 9 || desk.calculation);
  const allowed = (t: number) =>
    !locked &&
    (ready || t === 0 || t === 2 || t === 10) &&
    (![1, 2, 3, 4].includes(t) || mayWrite || (ready && t === 2));
  const scope = (i: number) => {
    clear();
    setFilter(i);
  };
  const dealPath = useLocation().pathname;
  const route = (
    to: string,
    label: string,
    body: ReactNode = label,
    cls = "",
  ) =>
    locked ? (
      <span
        className={cls}
        aria-disabled="true"
        title="Завершите текущую операцию перед переходом"
      >
        {body}
      </span>
    ) : (
      <Link className={cls} to={to} title={label} aria-label={label}>
        {body}
      </Link>
    );
  const trail = (short: boolean) => (
    <nav
      className={"wxTrail" + (short ? " wxTrailShort" : "")}
      aria-label="Навигация по CRM"
    >
      {route(
        "/",
        "Берг-Хаус: на главную",
        <BrandImg variant={short ? "mark" : "full-dark"} />,
        "wxLogo",
      )}
      {route("/deals", "Сделки")}
      <span aria-hidden="true">/</span>
      {route(dealPath, "Обзор сделки " + number, number)}
      {!short && (
        <span className="wxCrumb" aria-current="page">
          / Техника
        </span>
      )}
    </nav>
  );
  return createPortal(
    <div
      ref={root}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label="Техника · рабочее место"
      className={"bhflow wx " + density + (full ? " wxFull" : "")}
      onPointerDown={(e) => {
        const options =
          root.current?.querySelector<HTMLDetailsElement>(".wxOptions[open]");
        if (options && !options.contains(e.target as Node))
          options.open = false;
      }}
      onKeyDown={(e) => {
        if (
          e.key === "Escape" &&
          !e.defaultPrevented &&
          !busy &&
          !document.querySelector("dialog[open],.sec-overlay")
        ) {
          const options =
            root.current?.querySelector<HTMLDetailsElement>(".wxOptions[open]");
          if (overlay) close();
          else if (options) options.open = false;
          else if (full) expand(false);
        }
      }}
    >
      <div className="wxShell">
        <div className="wxTop">
          {!full && trail(false)}
          <b>{names[tab]}</b>
          {mayWrite && ready && tab===0 && analysisNow?.state==="done" &&
            <span className="wxAiStatus" role="status" title={runStatus(analysisNow)}>{coverage(analysisNow, true) || runStatus(analysisNow)}</span>}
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
              {i === 8 && allIssues.length > 0 && <b>{allIssues.length}</b>}
            </button>
          ))}
          {next !== activeTab && allowed(next) && (
            <div className="wxStep">
              <small>Следующий шаг</small>
              <button onClick={() => go(next)}>{names[next]} ›</button>
            </div>
          )}
          <nav className="wxRelated" aria-label="Разделы сделки">
            <small>В сделке</small>
            {route(dealPath + "?tab=request", "Запрос клиента")}
            {route(dealPath + "?tab=positions", "Состав и цены")}
            {route(dealPath + "?tab=offers", "Условия заводов")}
          </nav>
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
            {full && trail(true)}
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
                        {progress(x)}{x.qty} шт. · {positionLabel(x)}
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
                    {i + 1}. {x.model} × {x.qty} · {progress(x)}{positionLabel(x)}
                  </option>
                ))}
              </select>
            )}
            <button aria-pressed={full} onClick={() => expand(!full)}>
              {full ? "Показать меню" : "На весь экран"}
            </button>
            {mayWrite && ready && (tab === 0 || tab === 8) && (
              <PilotRun
                key={url}
                base={base}
                p={p}
                result={analysisNow}
                retry={() => recheck((n) => n + 1)}
                blocked={locked}
                fail={report}
                started={() => {
                  receive({
                    url,
                    data: {
                      state: "pending",
                      mode: analysisNow?.mode || "",
                      version: "",
                      aliases: 0,
                    },
                  });
                  recheck((n) => n + 1);
                }}
              />
            )}
            {mayWrite && ready && tab === 0 && (
              <button disabled={locked} onClick={() => go(3)}>
                Загрузить ответ
              </button>
            )}
            {tab !== 0 && full && (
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
          {!ready && tab !== 2 && tab !== 10 ? (
            <div className="wxPage">
              <h2>
                {p.stale ? "Требования изменились" : "Карта ещё не собрана"}
              </h2>
              <p>
                {p.stale
                  ? "Проверьте новую редакцию перед выпуском документов."
                  : (p.intake?.count
                      ? `Из запроса клиента перенесено требований: ${p.intake.count}${p.intake.profile && desk.profiles[p.intake.profile] ? ` · исполнение: ${desk.profiles[p.intake.profile]}` : ""}. `
                      : "Требований клиента пока нет — их можно внести в «Запросе клиента». ") +
                    (p.intake?.draft?.prefilled
                      ? `Из выбранной модели перенесено известных значений: ${p.intake.draft.prefilled}${p.intake.draft.prefillOrigin ? ` (${p.intake.draft.prefillOrigin})` : ""} — это подсказки, каждое подтверждает или меняет завод. `
                      : "") +
                    "Выберите изготовителя — карта соберётся без повторного ввода."}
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
                {[0, 1, 3].map((i) => (
                  <button
                    key={i}
                    aria-pressed={!subset && filter === i}
                    onClick={() => scope(i)}
                  >
                    {filters[i]}{" "}
                    <span>
                      {i === 1 && result?.decisions && deviations.keys.size===counts[i] && rows.every(r=>deviations.keys.has(r.key)===differs(r))
                        ? deviations.groups.length + " · строк: " + counts[i]
                        : i === 1
                          ? "строк: " + counts[i]
                          : counts[i]}
                    </span>
                  </button>
                ))}
                {mayWrite&&documentCount>0&&<select aria-label="Сверить ответы завода" className="wxSources"
                  disabled={locked} value={subset?.source||""} title="Сверить ответы завода по исходной загрузке"
                  onChange={e=>e.target.value?openDocument(e.target.value):clear()}>
                  <option value="">Сверить · {documentCount}</option>
                  {[...documents].map(([id,rs])=><option key={id} value={id}>{rs.length} стр. · {rs[0].document}</option>)}
                </select>}
                <select
                  aria-label="Действие по строке"
                  className="wxActions"
                  value={
                    !subset && [2, 5, 6, 7, 8, 9].includes(filter) ? filter : 0
                  }
                  onChange={(e) => e.target.value.startsWith("work:") ? inspect(...work[Number(e.target.value.slice(5))])
                    : e.target.value.startsWith("doc:") ? openDocument(e.target.value.slice(4))
                    : e.target.value==="facts" ? (()=>{if(!locked){clear();limit({name:"Завод подтвердил · без ограничения ТЗ",facts:true,revision:p.revision,keys:facts.map(r=>r.key)})}})()
                    : e.target.value==="pending" ? inspect("До КП",rows.filter(r=>!r.internal&&!readyForOffer(r)).map(r=>r.key))
                    : e.target.value==="ai" ? inspect("Разные подсказки ИИ",disputed.map(v=>v.key))
                    : e.target.value==="quality" ? inspect("Качество данных",flagged.map(r=>r.key))
                    : e.target.value==="quick" ? sideSet("quick") : scope(Number(e.target.value))}
                >
                  <option value={0}>Все действия</option>
                  {mayWrite&&documents.size>0&&<optgroup label="Сверить по документу · без допуска в КП">
                    {[...documents].map(([id,rs])=><option disabled={locked} key={id} value={"doc:"+id}>{rs[0].document} · {rs.length}</option>)}
                  </optgroup>}
                  {mayWrite&&facts.length>0&&<option disabled={locked} value="facts">Принять факты без ограничения ТЗ · {facts.length}</option>}
                  {counts[0]>counts[6]&&<option value="pending">До КП · {counts[0]-counts[6]}</option>}
                  {!!disputed.length&&<option value="ai">Разные подсказки ИИ · {disputed.length}</option>}
                  {mayWrite&&!!fast&&<option value="quick">Быстрая сверка · {fast}</option>}
                  {!!flagged.length&&<option value="quality">Качество данных · {flagged.length}</option>}
                  {[2, 5, 8, 7, 9, 6].map((i) => (
                    <option key={i} value={i}>
                      {filters[i]} · {counts[i]}
                    </option>
                  ))}
                  {!!work.length&&<optgroup label="До КП · каждая строка один раз">
                    {work.map(([title,keys],i)=><option key={title} value={"work:"+i}>{title} · {keys.length}</option>)}
                  </optgroup>}
                </select>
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
                    <button onClick={() => sideSet("handbook")}>Справочник</button>
                    <button onClick={() => sideSet("guide")}>Помощник</button>
                    {desk.gd && (
                      <button onClick={() => sideSet("fields")}>
                        Поля профилей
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
              {(filter===3||filter===6)&&!subset&&<div className="wxNote">
                {filter===3?"Нет значения завода. Включены и строки с отдельным решением БХ для КП.":"Допущены в КП. Подтверждение завода и допуск в договор проверяются отдельно."}
              </div>}
              {(subset || section || filter === 4) && (
                <div className="wxNote">
                  {subset?.name || section || "Внутри БХ"}{" "}
                  <button onClick={clear}>Все строки</button>
                  {sourceMode&&<small> Отметьте только прямо подтверждённые заводом значения. Прочитанный ответ сам по себе не является подтверждением.</small>}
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
                            aria-label={sourceMode?"Выбрать видимые ответы документа":factMode?"Выбрать подтверждённые факты":"Выбрать доступные совпадения"}
                            checked={checked.length === eligible.length}
                            onChange={(e) =>
                              {attest("");grid.choose(eligible, e.target.checked)}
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
                                batchEligible(r) &&
                                !r.internal &&
                                !r.blocked &&
                                !r.proposal_draft && (
                                  <input
                                    type="checkbox"
                                    aria-label={"Выбрать: " + r.name}
                                    checked={grid.picked({ p, r })}
                                    onChange={(e) =>
                                      {attest("");grid.choose([{ p, r }], e.target.checked)}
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
                              {!!r.quality?.length && (
                                <i
                                  className="wxMark"
                                  role="img"
                                  aria-label="Проверить данные"
                                  title={r.quality.map((f) => f.reason).join(" · ")}
                                />
                              )}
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
                              {linkedValue(r)}
                              {sourceMode&&<small>{r.answer?.file} · {r.answer?.evidence}</small>}
                              {r.normalized_value&&!grid.dirty(p,r)&&<small>В карте: {r.normalized_value}</small>}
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
                                title={grid.dirty(p,r)?undefined:reviews.get(r.key)?.reason}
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
                {mayWrite&&grid.canUndo&&!sourceMode&&<button disabled={locked} onClick={()=>grid.revert()}>Отменить запись</button>}
                {mayWrite&&sourceMode&&!!matches.length&&<>
                  <label><input type="checkbox" checked={attested===signature} disabled={locked}
                    onChange={e=>attest(e.target.checked?signature:"")}/> Завод подтвердил выбранное в оригинале</label>
                  <button disabled={locked||signature!==attested||subset?.revision!==p.revision}
                    onClick={()=>{attest("");grid.applyGroup(p,matches,"source")}}>Зафиксировать · {matches.length}</button>
                </>}
                {mayWrite && !sourceMode && !!matches.length && (
                  <button
                    disabled={locked}
                    onClick={(e) => {
                      prior.current = e.currentTarget;
                      review({ revision: p.revision, rows: matches, facts:factMode });
                    }}
                  >
                    {factMode?"Принять факты":checked.length
                      ? "Принять выбранные"
                      : "Принять совпадения"}{" "}
                    · {matches.length}
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div key={(tab === 10 ? "" : p.id) + ":" + tab} className="wxPage">
              {tab === 10 && (
                <>
                  <div className="bhline">
                    {parts.filter(([k]) => k !== "release" || desk.positions.length > 1).map(([k, label]) => (
                      <button
                        key={k}
                        aria-pressed={part === k}
                        onClick={() => partSet(k)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  {part === "machines" && (
                    <DealBoard
                      positions={desk.positions}
                      current={p.id}
                      locked={locked}
                      open={(x, name, keys) =>
                        keys ? inspect(name || "", keys, x) : go(name && mayWrite ? 2 : 0, x)
                      }
                    />
                  )}
                </>
              )}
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
                  <div className="wxReviewLine">
                    {!!reviews.size&&<select aria-label="Причина проверки" value={focus} onChange={e=>{focusOn(e.target.value);pick("");}}>
                      <option value="">Все задачи · {allIssues.length}</option>
                      <option value="ai">Разные подсказки ИИ</option>
                      {Object.keys(result?.reviewDesk?.counts||{}).map(k=><option key={k} value={k}>{k}</option>)}
                    </select>}
                    {mayWrite && analysisNow?.state !== "pending" && (
                      <span role="status">{runStatus(analysisNow)}</span>
                    )}
                    {mayWrite && (
                      <button disabled={locked} onClick={() => sideSet("ai")}>
                        Вопросы заводу · ИИ
                      </button>
                    )}
                    <details>
                      <summary>Фильтры карты</summary>
                      <div className="wxShortcuts">
                        {[2, 5, 8, 7, 9]
                          .filter((i) => counts[i])
                          .map((i) => (
                            <button
                              key={i}
                              disabled={locked}
                              onClick={() => {
                                go(0);
                                setFilter(i);
                              }}
                            >
                              {filters[i]} · {counts[i]} стр.
                            </button>
                          ))}
                      </div>
                    </details>
                  </div>
                  {active ? (
                    <div className="wxQueue">
                      <div>
                        <b>К разбору · {queue.length}</b>
                        {queue.map((x) => (
                          <button
                            key={x.members[0].key}
                            aria-pressed={issue === x}
                            onClick={() => {
                                pick((x.members.find(r=>focus==="ai"?reviews.get(r.key)?.disputed:reviews.get(r.key)?.category===focus)||x.members[0]).key);
                            }}
                          >
                            {x.name}
                            <small>
                              {x.action}
                              {x.members.length > 1
                                ? " · строк: " + x.members.length
                                : ""}
                            </small>
                          </button>
                        ))}
                      </div>
                      <div className="wxArticle" key={issue.members[0].key}>
                        <strong>{issue.action}</strong>
                        {queue.length>1&&<button disabled={locked} onClick={()=>{
                          const step=queue[(queue.indexOf(issue)+1)%queue.length];
                          pick((step.members.find(r=>focus==="ai"?reviews.get(r.key)?.disputed:reviews.get(r.key)?.category===focus)||step.members[0]).key);
                        }}>Следующий вопрос ›</button>}
                        {issue.choice && (
                          <EditionPicker
                            key={url}
                            choice={issue.choice}
                            rows={issue.members}
                            disabled={
                              !mayWrite ||
                              locked ||
                              busy ||
                              !!grid.count ||
                              !!grid.call ||
                              !ready
                            }
                            save={(edits) => grid.saveProposals(p, edits)}
                          />
                        )}
                        {issue.brief && (
                          <DecisionBrief
                            key={url + issue.members[0].key}
                            brief={issue.brief}
                          />
                        )}
                        {issue.impact && !issue.brief && <p>{issue.impact}</p>}
                        {common && common !== issue.impact?.trim() && <p>{common}</p>}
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
                        {issue.choice ? (
                          <details>
                            <summary>Исходные характеристики и решения</summary>
                            {article(active, [common, issue.impact?.trim() || ""])}
                          </details>
                        ) : (
                          article(active, [common, issue.impact?.trim() || ""])
                        )}
                      </div>
                    </div>
                  ) : (
                    <p>
                      {focus?"Нет открытых задач по этому фильтру.":"Нет отдельных задач в очереди. Строки для сверки и подтверждения доступны через фильтры."}
                    </p>
                  )}
                </>
              )}
              <fieldset key={tab === 8 ? revision : 0} disabled={busy}>
                {tools(inspect, (data) => receive({ url, data }), tab === 10 ? part : "")}
              </fieldset>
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
            ref={drawer}
            role="dialog"
            aria-modal="true"
            aria-label={batch ? "Принятие совпадений" : side ? sides[side] : "Разбор характеристики"}
          >
            <button className="wxClose" disabled={busy} onClick={close}>
              {side && key ? "‹ К строке" : "Закрыть ×"}
            </button>
            {error && message && (
              <p className="wxNote" role="alert">
                {message}
              </p>
            )}
            {batch ? (
              <>
                <h2>Принятие · {batch.rows.length}</h2>
                {batch.facts&&<p>Для этих параметров нет ограничения в ТЗ. Фиксируются подтверждённые значения, а не соответствие требованию.</p>}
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
                  disabled={
                    locked ||
                    p.revision !== batch.revision ||
                    batch.rows.some((r) => batch.facts?!sourceRows.get(r.key)?.batch_fact:lane(r) !== 9)
                  }
                  onClick={() => {
                    close();
                    grid.applyGroup(p,batch.rows,batch.facts?"facts":"match");
                  }}
                >
                  Подтвердить принятие · {batch.rows.length}
                </button>
              </>
            ) : side ? (
              <div className="wxArticle">
                <h2>{sides[side]}</h2>
                <fieldset disabled={busy}>{aside(side, inspect)}</fieldset>
              </div>
            ) : (
              current && (
                <>
                  {article(current)}
                  <div className="bhline">
                    <button onClick={() => sideSet("handbook")}>
                      Справочник по профилю
                    </button>
                    <button onClick={() => sideSet("guide")}>
                      Найти в исходных строках
                    </button>
                  </div>
                </>
              )
            )}
          </div>
        </div>
      )}
    </div>,
    document.body,
  );
}
