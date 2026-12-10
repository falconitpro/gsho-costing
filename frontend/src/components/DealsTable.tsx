/** Таблица «Сделки» (v2): одна сделка — одна строка; колонки по блоку реестра, набор и плотность — на выбор пользователя. */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { fmtDate, fmtRub } from "../api";
import { STATUS_TITLES, type Deal } from "../types";
import { toneOf } from "../colors";

export type Exec = { done: number; total: number; overdue: number; next: { title: string; on: string } | null; delay_days: number | null };
export type Waiting = { role: string; role_title: string; name: string; due: string | null; overdue: boolean; title: string; count: number };
export type Stage = "request" | "calc" | "kp" | "execution" | "closed";
export type Block = "work" | "won" | "lost" | "archive";
export type Row = Deal & { updated_at?: string; group?: string; parent_number?: string; related_count?: number; manager_name?: string; machines?: number; equipment?: string;
  equipment_lines?: { qty: number; name: string }[]; equipment_more?: number; equipment_short?: string;
  price_rub?: number | null; price_amount?: number | null; price_currency?: string | null; exec?: Exec; my_tasks?: { title: string; due: string | null; overdue: boolean; block?: string | null }[];
  factory_contract_number?: string | null; kind?: "gsho" | "parts"; stage?: Stage; stage_title?: string; block?: Exclude<Block, "archive">; status_text?: string; lines?: number; urgent?: boolean; closed?: string;
  kp_due_time?: string; tender_platform?: string; tender_number?: string; decision_expected_on?: string | null; stage_since?: string; stage_days?: number;
  waiting?: Waiting[]; waiting_more?: number; factories?: { requested: number; answered: number; selected: number; first_sent: string | null };
  margin_pct?: number; delivery?: { contract_on: string | null; forecast_on: string | null; done_on: string | null; batches: number };
  payments?: { total: number; received: number; pct: number; currency: string; overdue: number; count: number; paid: number } };

export const STAGE_TITLES: Record<Stage, string> = { request: "Запрос", calc: "Расчёт и согласование", kp: "КП у клиента", execution: "Исполнение", closed: "Закрыта" };
export const PRIO_ORDER: Record<string, number> = { low: 0, normal: 1, medium: 1, high: 2, urgent: 3, critical: 3 };
const PRIO_TITLE = ["низкий", "обычный", "высокий", "срочный"];
const todayIso = () => new Date().toISOString().slice(0, 10);
export const daysTo = (iso?: string | null) => (iso ? Math.round((new Date(iso.slice(0, 10)).getTime() - new Date(todayIso()).getTime()) / 86400000) : null);
const PRE_RESULT = ["draft", "logistics_calc", "service_calc", "calc_ready", "cd_approval", "fd_visa", "gd_visa", "rework", "approved", "kp_sent"];
export const isPreResult = (d: Row) => d.kind !== "parts" && PRE_RESULT.includes(d.status);
const days = (n: number) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? "день" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "дня" : "дней"}`;
const initials = (s?: string) => (s || "").replace(/\(.*?\)/g, "").trim().split(/\s+/).filter(Boolean).slice(0, 2).map((x) => x[0]).join("").toUpperCase() || "—";

/** Обратный отсчёт: «через 3 дн.» (жёлтый ≤ 3), «сегодня», «просрочен 2 дн.» (красный). */
export function Countdown({ on, active = true, doneText }: { on?: string | null; active?: boolean; doneText?: string }) {
  if (!on || !active) return doneText ? <span className="dl-cd done">{doneText}</span> : null;
  const n = daysTo(on)!;
  const cls = n < 0 ? "bad" : n <= 3 ? "warn" : "";
  return <span className={"dl-cd " + cls}>{n < 0 ? `просрочен ${-n} дн.` : n === 0 ? "сегодня" : `через ${n} дн.`}</span>;
}

/** Этап воронки до результата: 5 шагов; текущий — тёмный, пройденные — серые. */
const STEPS: [string, string[]][] = [["Запрос", ["draft", "logistics_calc", "service_calc"]], ["Расчёт", ["calc_ready", "rework"]], ["Визы", ["cd_approval", "fd_visa", "gd_visa"]],
  ["КП", ["approved"]], ["Решение", ["kp_sent"]]];
export function StageBar({ d }: { d: Row }) {
  if (d.kind === "parts") {
    const [bg, fg] = toneOf("draft");
    return <span className="badge dl-badge" style={{ background: bg, color: fg }}>{d.closed ? d.status_text : STAGE_TITLES[d.stage || "request"]}</span>;
  }
  const idx = STEPS.findIndex(([, st]) => st.includes(d.status));
  if (idx < 0) return <StatusBadge d={d} />;
  const detail = d.status_detail || STATUS_TITLES[d.status] || d.status;
  return <div className="dl-stage" title={detail + (d.stage_days != null ? ` · на этапе ${days(d.stage_days)}` : "")}>
    <div className="dl-steps" aria-hidden>{STEPS.map(([t], i) => <span key={t} className={i < idx ? "done" : i === idx ? (d.status === "rework" ? "cur rework" : "cur") : ""} />)}</div>
    <div className="dl-sub">{STATUS_TITLES[d.status] || d.status}{d.stage_days ? <> · <span className={d.stage_days > 7 ? "dl-late" : ""}>{d.stage_days} дн.</span></> : null}</div>
  </div>;
}
export function StatusBadge({ d }: { d: Row }) {
  const [bg, fg] = toneOf(d.kind === "parts" ? (d.closed === "lost" || d.closed === "cancelled" ? "lost" : "draft") : d.status);
  const title = d.kind === "parts" ? (d.closed ? d.status_text : STAGE_TITLES[d.stage || "request"]) : STATUS_TITLES[d.status] || d.status;
  const detail = d.kind === "parts" ? (!d.closed ? d.status_text : "") : (d.status_detail || "").split(" · ").slice(1).join(" · ");
  return <div className="dl-status" title={detail || undefined}><span className="badge dl-badge" style={{ background: bg, color: fg }}>{title}</span>{detail && <div className="dl-sub dl-ell">{detail}</div>}</div>;
}
function Bar({ pct, bad }: { pct: number; bad?: boolean }) {
  return <div className="dl-bar"><div className={bad ? "bad" : ""} style={{ width: `${Math.max(0, Math.min(100, pct))}%` }} /></div>;
}
const money = (d: Row) => (d.price_rub == null ? null : d.price_currency && d.price_currency !== "RUB" && d.price_amount != null
  ? <>{fmtRub(d.price_amount)} {d.price_currency}<div className="dl-sub">≈ {fmtRub(d.price_rub)} RUB</div></> : <>{fmtRub(d.price_rub)} RUB</>);
const dash = <span className="muted">—</span>;

export type SortKey = "number" | "date" | "client" | "status" | "kp_due" | "priority" | "manager" | "price" | "next" | "progress" | "machines" | "task" | "prio_task"
  | "stage_days" | "decision" | "delivery" | "payments" | "margin" | "factories" | "waiting";
export type Col = { key: string; title: string; sort?: SortKey; blocks: Block[]; def: Block[]; fin?: boolean; cost?: boolean; cls?: string; hint?: string; cell: (d: Row) => ReactNode };

const ALL: Block[] = ["work", "won", "lost", "archive"];
export const COLUMNS: Col[] = [
  { key: "number", title: "Сделка", sort: "number", blocks: ALL, def: ALL, cls: "dl-c-num", cell: (d) => {
    const p = PRIO_ORDER[d.priority] ?? 1;
    return <>
      <div className="dl-line">{d.parent_number && <span className="muted">↳ </span>}<span className={"dl-prio p" + p} title={`приоритет: ${PRIO_TITLE[p]}`} />
        <Link to={d.kind === "parts" ? `/deals/parts/${d.id}` : `/deals/${d.id}`} className="dl-no">{d.number}</Link>
        {d.kind === "parts" && <span className="badge dl-kind" title="сделка по запасным частям">ЗЧ</span>}
        {!d.parent_number && (d.related_count || 0) > 0 && <span className="badge dl-kind" title="связанные заявки по одному запросу клиента">+{d.related_count}</span>}</div>
      <div className="dl-sub">{d.parent_number ? `дубль ${d.parent_number} · ` : ""}{fmtDate((d.requested_at || d.created_at || "") as string)}</div></>;
  } },
  { key: "client", title: "Клиент / объект", sort: "client", blocks: ALL, def: ALL, cls: "dl-c-client", cell: (d) => <>
    <div className="dl-ell dl-strong" title={d.client_name || ""}>{d.client_name}</div>{d.site && <div className="dl-sub dl-ell" title={d.site}>{d.site}</div>}</> },
  { key: "equipment", title: "Оборудование", sort: "machines", blocks: ALL, def: ALL, cls: "dl-c-eq", cell: (d) => d.kind === "parts"
    ? <><div className="dl-ell" title={d.equipment || ""}>{d.equipment || <span className="muted">машина не указана</span>}</div><div className="dl-sub">{d.lines} поз.{d.urgent ? <> · <span className="dl-late">машина стоит</span></> : null}</div></>
    : <><div className="dl-ell" title={d.equipment || ""}>{d.equipment_short || d.equipment || dash}</div>{(d.machines || 0) > 0 && <div className="dl-sub">{d.machines} шт.</div>}</> },
  { key: "kp", title: "Приём КП до", sort: "kp_due", blocks: ["work", "lost", "archive"], def: ["work", "lost", "archive"], cls: "dl-c-date",
    hint: "срок, до которого клиент принимает наше КП", cell: (d) => !d.kp_due ? dash : <>
      <div className="dl-line">{fmtDate(d.kp_due)}{d.kp_due_time ? ` ${d.kp_due_time}` : ""} {isPreResult(d) && d.status !== "kp_sent" && <Countdown on={d.kp_due} />}</div>
      {(d.tender_platform || d.tender_number) && <div className="dl-sub dl-ell" title={[d.tender_platform, d.tender_number && `№ ${d.tender_number}`].filter(Boolean).join(" · ")}>
        {[d.tender_platform, d.tender_number && `№ ${d.tender_number}`].filter(Boolean).join(" · ")}</div>}</> },
  { key: "stage", title: "Этап", sort: "status", blocks: ["work"], def: ["work"], cls: "dl-c-stage", cell: (d) => <StageBar d={d} /> },
  { key: "waiting", title: "Ждём", sort: "waiting", blocks: ["work", "won"], def: ["work"], cls: "dl-c-wait", hint: "у кого сделка сейчас: открытые задачи по ролям; после отправки КП — клиент", cell: (d) => {
    const w = d.waiting?.[0];
    if (!w) return dash;
    const more = (d.waiting?.length || 0) - 1 + (d.waiting_more || 0);
    const all = (d.waiting || []).map((x) => `${x.role_title}${x.name && x.role !== "client" ? ` (${x.name})` : ""}: ${x.title}${x.due ? ` — до ${fmtDate(x.due)}` : ""}`).join("\n");
    return <div title={all}><div className="dl-line"><b>{w.role_title}</b>{w.name && w.role !== "client" ? <span className="muted"> · {initials(w.name)}</span> : null}{more > 0 && <span className="muted"> +{more}</span>}</div>
      <div className="dl-sub">{w.due ? <>{fmtDate(w.due)} <Countdown on={w.due} /></> : "без срока"}</div></div>;
  } },
  { key: "factories", title: "Заводы", sort: "factories", blocks: ["work"], def: ["work"], cls: "dl-c-small", hint: "ответили / запрошено", cell: (d) => !d.factories ? dash
    : <div title={`запрошено заводов: ${d.factories.requested}, ответили: ${d.factories.answered}, выбрано: ${d.factories.selected}`}>
      <b className={d.factories.answered < d.factories.requested ? "dl-warn" : ""}>{d.factories.answered}/{d.factories.requested}</b><div className="dl-sub">{d.factories.selected ? `выбран ${d.factories.selected}` : "ответили"}</div></div> },
  { key: "task", title: "Мне сделать", sort: "task", blocks: ["work", "won"], def: ["work"], cls: "dl-c-task", cell: (d) => {
    const t = d.my_tasks?.[0];
    if (!t) return dash;
    return <div title={(d.my_tasks || []).map((x) => `${x.title}${x.due ? ` — до ${fmtDate(x.due)}` : ""}`).join("\n")}>
      <div className={"dl-ell" + (t.overdue ? " dl-late" : "")}>{t.title}</div>
      <div className="dl-sub">{t.due ? <>{fmtDate(t.due)} <Countdown on={t.due} /></> : "без срока"}{(d.my_tasks?.length || 0) > 1 ? ` · ещё ${(d.my_tasks?.length || 0) - 1}` : ""}</div></div>;
  } },
  { key: "decision", title: "Решение клиента", sort: "decision", blocks: ["work"], def: ["work"], cls: "dl-c-date", hint: "когда клиент обещал решение по КП", cell: (d) => d.status === "kp_sent" && d.decision_expected_on
    ? <><div>{fmtDate(d.decision_expected_on)}</div><div className="dl-sub"><Countdown on={d.decision_expected_on} /></div></> : dash },
  { key: "contracts", title: "Договоры", blocks: ["won", "archive"], def: ["won"], cls: "dl-c-contract", cell: (d) => d.kind === "parts" ? <span className="muted">по заказу клиента</span> : <>
    <div className="dl-ell">{d.contract_number ? <>клиент № {d.contract_number}{d.contract_signed_at && <span className="muted"> от {fmtDate(d.contract_signed_at)}</span>}</> : <span className="muted">клиент — нет</span>}</div>
    <div className="dl-sub dl-ell">{d.factory_contract_number ? <>завод № {d.factory_contract_number}{d.factory_contract_signed_at && <> от {fmtDate(d.factory_contract_signed_at)}</>}</> : "завод — нет"}</div></> },
  { key: "delivery", title: "Поставка по договору", sort: "delivery", blocks: ["won", "archive"], def: ["won"], cls: "dl-c-date", hint: "срок поставки по договору и прогноз", cell: (d) => {
    const v = d.delivery;
    if (!v || !(v.contract_on || v.forecast_on)) return dash;
    if (v.done_on) return <><div>{fmtDate(v.done_on)}</div><div className="dl-sub">поставлено</div></>;
    const lag = v.contract_on && v.forecast_on ? daysTo(v.forecast_on)! - daysTo(v.contract_on)! : 0;
    return <><div className="dl-line">{fmtDate(v.contract_on || v.forecast_on)} <Countdown on={v.contract_on || v.forecast_on} /></div>
      {v.forecast_on && v.forecast_on !== v.contract_on && <div className={"dl-sub" + (lag > 0 ? " dl-late" : "")}>прогноз {fmtDate(v.forecast_on)}{lag > 0 ? ` (+${lag} дн.)` : ""}</div>}</>;
  } },
  { key: "progress", title: "Исполнение", sort: "progress", blocks: ["won", "archive"], def: ["won"], cls: "dl-c-prog", cell: (d) => {
    const e = d.exec;
    if (!e || !e.total) return dash;
    return <><Bar pct={(e.done / e.total) * 100} bad={e.overdue > 0} /><div className="dl-sub">{e.done} из {e.total}{e.overdue ? <span className="dl-late"> · просрочено {e.overdue}</span> : ""}
      {e.delay_days ? <span className={e.delay_days > 0 ? "dl-late" : ""}> · {e.delay_days > 0 ? "+" : ""}{e.delay_days} дн.</span> : ""}</div></>;
  } },
  { key: "next", title: "Ближайший этап", sort: "next", blocks: ["won"], def: ["won"], cls: "dl-c-task", cell: (d) => !d.exec?.next ? dash : <>
    <div className="dl-ell" title={d.exec.next.title}>{d.exec.next.title}</div><div className="dl-sub">{fmtDate(d.exec.next.on)} <Countdown on={d.exec.next.on} /></div></> },
  { key: "payments", title: "Оплаты клиента", sort: "payments", blocks: ["won", "archive"], def: ["won"], fin: true, cls: "dl-c-prog", cell: (d) => {
    const p = d.payments;
    if (!p) return dash;
    return <div title={`получено ${fmtRub(p.received)} из ${fmtRub(p.total)} ${p.currency}`}><Bar pct={p.pct} bad={p.overdue > 0} />
      <div className="dl-sub">{p.pct} % · {p.paid} из {p.count}{p.overdue ? <span className="dl-late"> · просрочено {p.overdue}</span> : ""}</div></div>;
  } },
  { key: "sum", title: "Сумма / маржа", sort: "price", blocks: ALL, def: ALL, fin: true, cls: "dl-c-money", cell: (d) => {
    const m = money(d);
    if (!m && d.margin_pct == null) return dash;
    return <>{m ? <div className="dl-line">{m}</div> : null}{d.margin_pct != null && <div className={"dl-sub" + (d.margin_pct < 0 ? " dl-late" : "")}>маржа {String(d.margin_pct).replace(".", ",")} %</div>}</>;
  } },
  { key: "status", title: "Статус", sort: "status", blocks: ["won", "lost", "archive"], def: ["won", "lost", "archive"], cls: "dl-c-status", cell: (d) => <StatusBadge d={d} /> },
  { key: "priority", title: "Приоритет", sort: "priority", blocks: ["work"], def: [], cls: "dl-c-small", cell: (d) => PRIO_TITLE[PRIO_ORDER[d.priority] ?? 1] },
  { key: "manager", title: "Менеджер", sort: "manager", blocks: ALL, def: ALL, cls: "dl-c-mgr", cell: (d) => d.manager_name ? <span className="dl-avatar" title={d.manager_name}>{initials(d.manager_name)}</span> : dash },
  { key: "version", title: "Версия", blocks: ["work", "lost", "archive"], def: [], cls: "dl-c-small", cell: (d) => (d.kind === "parts" ? "" : d.current_version_no || "") },
];

/** Колонки блока с учётом прав и выбора пользователя (запоминается по блоку). */
export function useColumns(block: Block, fin: boolean, cost: boolean) {
  const key = `gsho.dealsCols.${block}`;
  const avail = COLUMNS.filter((c) => c.blocks.includes(block) && (!c.fin || fin || (c.key === "sum" && cost)));
  const read = (): string[] => { try { const v = JSON.parse(localStorage.getItem(key) || "null"); return Array.isArray(v) ? v : avail.filter((c) => c.def.includes(block)).map((c) => c.key); } catch { return avail.filter((c) => c.def.includes(block)).map((c) => c.key); } };
  const [on, setOn] = useState<string[]>(read);
  useEffect(() => { setOn(read()); }, [block]);   // eslint-disable-line react-hooks/exhaustive-deps
  const set = (keys: string[]) => { setOn(keys); try { localStorage.setItem(key, JSON.stringify(keys)); } catch { /* недоступно */ } };
  const reset = () => { try { localStorage.removeItem(key); } catch { /* недоступно */ } setOn(avail.filter((c) => c.def.includes(block)).map((c) => c.key)); };
  const shown = avail.filter((c) => c.key === "number" || on.includes(c.key));
  return { avail, shown, on, set, reset };
}

export function ColumnPicker({ avail, on, set, reset }: { avail: Col[]; on: string[]; set: (k: string[]) => void; reset: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  return <div className="dl-pick" ref={ref}>
    <button type="button" className="btn ghost" aria-expanded={open} onClick={() => setOpen(!open)}>Колонки · {avail.filter((c) => c.key === "number" || on.includes(c.key)).length} ▾</button>
    {open && <div className="dl-pick-menu" role="menu">
      {avail.map((c) => <label key={c.key} className="dl-pick-item" title={c.hint}>
        <input type="checkbox" disabled={c.key === "number"} checked={c.key === "number" || on.includes(c.key)}
          onChange={(e) => set(e.target.checked ? [...on, c.key] : on.filter((k) => k !== c.key))} />{c.title}</label>)}
      <button type="button" className="btn ghost" onClick={() => { reset(); setOpen(false); }}>как по умолчанию</button>
    </div>}
  </div>;
}

/** Лента сроков на 14 дней: приём КП, решения клиентов, этапы исполнения и поставки. Клик по дню — отбор сделок. */
export type TimelineEvent = { on: string; kind: "kp" | "decision" | "exec" | "delivery"; deal: Row };
export function dealEvents(d: Row): TimelineEvent[] {
  const ev: TimelineEvent[] = [];
  if (isPreResult(d) && d.status !== "kp_sent" && d.kp_due) ev.push({ on: d.kp_due.slice(0, 10), kind: "kp", deal: d });
  if (d.status === "kp_sent" && d.decision_expected_on) ev.push({ on: d.decision_expected_on.slice(0, 10), kind: "decision", deal: d });
  if (d.exec?.next?.on) ev.push({ on: d.exec.next.on.slice(0, 10), kind: "exec", deal: d });
  if (d.delivery?.contract_on && !d.delivery.done_on) ev.push({ on: d.delivery.contract_on.slice(0, 10), kind: "delivery", deal: d });
  return ev;
}
const KIND_TITLE = { kp: "приём КП", decision: "решение клиента", exec: "этап исполнения", delivery: "поставка по договору" };
/** «с 28.11» — с какой даты есть просроченные сроки. */
const fmtDay = (iso: string) => `с ${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
export function Timeline({ rows, day, setDay }: { rows: Row[]; day: string; setDay: (d: string) => void }) {
  const ev = rows.flatMap(dealEvents);
  const t0 = new Date(todayIso());
  const dates = Array.from({ length: 14 }, (_, i) => { const x = new Date(t0); x.setDate(x.getDate() + i); return x.toISOString().slice(0, 10); });
  const late = ev.filter((e) => e.on < dates[0]);
  if (!ev.length) return null;
  const cell = (key: string, head: ReactNode, list: TimelineEvent[], extra = "") => {
    const title = list.map((e) => `${e.deal.number} · ${e.deal.client_name || ""} — ${KIND_TITLE[e.kind]}`).join("\n");
    return <button key={key} type="button" className={"dl-tl-day" + extra + (day === key ? " on" : "") + (list.length ? "" : " empty")} title={title || "нет сроков"}
      disabled={!list.length && day !== key} onClick={() => setDay(day === key ? "" : key)} aria-pressed={day === key}>
      <span className="dl-tl-head">{head}</span>
      <span className="dl-tl-dots">{(["kp", "decision", "delivery", "exec"] as const).map((k) => { const n = list.filter((e) => e.kind === k).length; return n ? <span key={k} className={"dl-tl-dot " + k}>{n}</span> : null; })}</span>
    </button>;
  };
  return <div className="dl-tl" aria-label="Ближайшие сроки">
    {late.length > 0 && cell("late", <><span className="dl-tl-wd">просрочено</span><b>{fmtDay(late.reduce((m, e) => (e.on < m ? e.on : m), late[0].on))}</b></>, late, " late")}
    {dates.map((iso, i) => { const x = new Date(iso); const wd = x.toLocaleDateString("ru-RU", { weekday: "short" });
      return cell(iso, <><span className="dl-tl-wd">{i === 0 ? "сегодня" : wd}</span><b>{x.getDate()}</b></>, ev.filter((e) => e.on === iso), x.getDay() === 0 || x.getDay() === 6 ? " we" : ""); })}
    <div className="dl-tl-legend"><span className="dl-tl-dot kp">·</span> приём КП <span className="dl-tl-dot decision">·</span> решение <span className="dl-tl-dot delivery">·</span> поставка <span className="dl-tl-dot exec">·</span> этап</div>
  </div>;
}
export const onDay = (d: Row, day: string) => !day || dealEvents(d).some((e) => (day === "late" ? e.on < todayIso() : e.on === day));
