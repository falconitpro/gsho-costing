import ActionQueue from "../components/workplace/ActionQueue";
import { useWorkspaceView } from "../components/WorkspaceView";
import { navItems } from "../components/RoleNav";
import { Icon } from "../components/SideNav";
import DownloadRequests from "../components/DownloadRequests";
import ExecWorkplace from "../components/workplace/ExecWorkplace";
import RecentActivity from "../components/workplace/RecentActivity";
import BriefingBlock, { type Briefing } from "../components/BriefingBlock";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ActionMenu, Crumbs, EntryGrid, useQueryParam, type Entry } from "../components/Levels";
import { api, workplaceUrl } from "../api";
import type { Me } from "../types";
import { askConfirm } from "../components/Dialogs";
import { LATEST, NEWS, markNewsSeen, seenNews } from "../whatsNew";
import { ErrorState, Loading } from "../components/States";

// Рабочее место — главная страница под роль. Каркас «командный центр»: показатели → «главное сейчас» → три колонки
// (сегодня и задачи · сделки, согласования, деньги · внимание, уведомления, сроки, команда). Набор блоков — по роли,
// сотрудник скрывает и переставляет блоки, ЗГД закрепляет обязательные для роли.
//
// «Матрёшка» (уровни в адресе): «/» — крупные входы (Сделки и Задачи — главные, остальные направления — спокойные блоки),
// «/?w=<направление>» — все блоки этого направления в прежнем виде, «/?w=all» — полный прежний «командный центр».
// Видимость и порядок блоков из «Настроить блоки» управляют и входами, и вторым уровнем: скрытый блок не даёт данных во вход.

/** Направления первого уровня → блоки рабочего места, которые раскрываются на втором уровне. */
export const WP_GROUPS: { key: string; title: string; blocks: string[] }[] = [
  { key: "deals", title: "Сделки", blocks: ["deals", "approvals", "funnel", "team"] },
  { key: "tasks", title: "Задачи", blocks: ["todo", "tasks", "today", "deadlines"] },
  { key: "attention", title: "Внимание и уведомления", blocks: ["focus", "attention", "briefing", "notifications"] },
  { key: "money", title: "Деньги", blocks: ["money"] },
  { key: "legal", title: "Юридический блок", blocks: ["legal"] },
  { key: "quick", title: "Быстрые действия", blocks: ["quick"] },
];
const groupOf = (b: string) => WP_GROUPS.find((g) => g.blocks.includes(b))?.key || "all";

type Ev = { on: string; time: string; title: string; sub: string; tone: string; url: string; kind: string };
type TaskRow = { can_close: boolean; url?: string; id: string; title: string; due: string; days_left: number; overdue: boolean; deal_id: string; deal_number: string; client_name: string; priority: string; as_deputy: boolean };
type DealRow = { id: string; number: string; client_name: string; site: string; equipment: string; status: string; status_title: string; price_rub: number | null; manager_name: string; action: string; tone: string; exec: { done: number; total: number; delay: number } | null; priority: string; url?: string };
type Approval = { kind: string; title: string; sub: string; url: string; waiting_since: string | null; tone: string };
type Att = { title: string; sub: string; url: string; tone: string };
type Todo = { can_close?: boolean; kind: string; title: string; sub: string; url: string; action: string; tone: string; due: string | null; days_left: number | null; overdue: boolean; when: string; task_id: string | null };
type Data = {
  user: { name: string; first_name: string; role: string; role_title: string; greeting: string };
  date: { iso: string; text: string };
  layout: { order: string[]; hidden: string[]; required: string[]; available: { code: string; title: string }[]; can_lock: boolean; role_required: Record<string, string[]>; roles: Record<string, string>; role_blocks: Record<string, string[]>; all_blocks: Record<string, string> };
  kpis: { title: string; value: string; sub: string; tone: string; url?: string }[];
  focus: { title: string; text: string; action: string; url: string; tone: string } | null;
  today: { events: Ev[]; week: { date: string; wd: string; day: number; today: boolean; count: number; tones: string[] }[] };
  upcoming: Ev[]; todo?: Todo[]; tasks: TaskRow[]; tasks_total: number; tasks_overdue: number; tails?: { key: string; title: string; value: number; url: string }[] | null; deals: DealRow[]; approvals: Approval[]; attention: Att[];
  money: { curve: { week: string; label: string; in: number; out: number; net: number; cum: number | null }[]; receivable_sum: number; receivable_count: number; min_cum: number | null; min_week: string;
    balance_status?: "confirmed" | "partial" | "unknown"; url?: string } | null;
  funnel: { code: string; title: string; count: number; parts?: number }[]; team: { name: string; open: number; exec: number; overdue: number; share: number }[];
  notifications: { id: string; text: string; at: string | null; read: boolean; deal_id: string | null }[];
  legal: { lawyer_review: number; commercial_review: number; poa_active: number; poa_expiring: number; poa_no_scan: number;
    contracts_review: number; contracts_signing: number; contracts_expiring: number; contracts_no_scan: number; contracts_visas: number; claims_open?: number; claims_signing?: number; claims_answer_overdue?: number } | null;
  fin: boolean; quick: { title: string; url: string }[];
  briefing?: Briefing;
};

const TONE_BG: Record<string, string> = { bad: "var(--bad-bg)", warn: "var(--warn-bg)", info: "var(--info-bg)", ok: "var(--ok-bg)", "": "#fafafa" };
const TONE_FG: Record<string, string> = { bad: "var(--bad)", warn: "var(--warn)", info: "var(--info)", ok: "var(--ok)", "": "var(--muted)" };
const TONE_DOT: Record<string, string> = { bad: "#ff3131", warn: "#f59e0b", info: "#2563eb", ok: "#15803d", "": "#a1a1aa" };
// Раскладка (D-097): две колонки — основная (широкая: «Что сделать», сделки, деньги) и боковая; остальные блоки — в более короткую.
const PIN: Record<string, 0 | 1> = { todo: 0, focus: 0, today: 1 };
const WIDE = new Set(["todo", "briefing", "deals", "money", "approvals"]);
const estimate = (d: Data, b: string): number => {
  switch (b) {
    case "todo": return 80 + 58 * Math.max(1, Math.min(12, (d.todo || []).length));
    case "focus": return d.focus ? 150 : 0;
    case "briefing": return d.briefing ? 90 + 96 * Math.max(1, d.briefing.items.length) : 0;
    case "today": return 130 + 58 * d.today.events.length + (d.today.events.length ? 0 : 30);
    case "tasks": return 70 + (d.tasks.length ? 54 * d.tasks.length : 30);
    case "deals": return 80 + (d.deals.length ? 62 * d.deals.length : 30);
    case "approvals": return 60 + (d.approvals.length ? 66 * d.approvals.length : 30);
    case "attention": return d.attention.length ? 60 + 52 * d.attention.length : 0;
    case "money": return d.money ? 240 : 0;
    case "funnel": return 180;
    case "team": return d.team.length ? 60 + 30 * d.team.length : 0;
    case "notifications": return 50 + (d.notifications.length ? 48 * Math.min(6, d.notifications.length) : 30);
    case "deadlines": return 50 + (d.upcoming.length ? 36 * d.upcoming.length : 30);
    case "legal": return d.legal ? 380 : 0;
    case "quick": return 90 + 48 * Math.ceil(d.quick.length / 2);
    default: return 0;
  }
};
const arrange = (d: Data, visible: string[], measured: Record<string, number> = {}): string[][] => {
  const cols: string[][] = [[], []];
  const h = [0, 0];
  const size = (b: string) => (measured[b] ?? estimate(d, b)) + 14;
  const put = (b: string, c: number) => { cols[c].push(b); h[c] += size(b); };
  const rest = visible.filter((b) => !(b in PIN) && b !== "kpis" && size(b) > 14);
  visible.filter((b) => b in PIN && size(b) > 14).forEach((b) => put(b, PIN[b]));
  rest.filter((b) => WIDE.has(b)).forEach((b) => put(b, 0));
  // остальные — в боковую колонку; если она заметно выше основной — в основную (основная в 2 раза шире, поэтому её высота ×0,6)
  rest.filter((b) => !WIDE.has(b)).forEach((b) => put(b, h[1] > h[0] * 1.4 + 200 ? 0 : 1));
  const idx = (b: string) => (b in PIN ? -1 : visible.indexOf(b));
  return cols.map((c) => c.sort((a, b) => idx(a) - idx(b)));
};
const dShort = (iso: string) => { const d = new Date(iso); return `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}`; };
const ago = (iso: string | null) => { if (!iso) return ""; const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000); return m < 60 ? `${m} мин назад` : m < 1440 ? `${Math.round(m / 60)} ч назад` : `${Math.round(m / 1440)} дн. назад`; };
const money = (v: number) => Math.abs(v) >= 1e6 ? `${(v / 1e6).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} млн` : `${Math.round(v / 1e3).toLocaleString("ru-RU")} тыс.`;

/** Рабочее место. У ЗГД — переключатель «Обычный вид / Пульт» (D-153); выбор — в браузере (gsho.gdView). */
export default function WorkplacePage({ me }: { me: Me }) {
  const isGd = me.roles.some((r) => r.code === "gd");
  // D-162 (пакет A): в «Новом виде» рабочее место ЗГД — «Пульт», пока сотрудник сам не выбрал «Обычный вид»
  const [saved, setView] = useState<string | null>(() => { try { return localStorage.getItem("gsho.gdView"); } catch { return null; } });
  const view = saved || ("pult");
  const pick = (v: string) => { setView(v); try { localStorage.setItem("gsho.gdView", v); } catch { /* браузер без хранилища — выбор до перезагрузки */ } };
  if (isGd && view === "pult") return <ExecWorkplace me={me} onClassic={() => pick("classic")} />;
  return <ClassicWorkplace me={me} onPult={isGd ? () => pick("pult") : undefined} />;
}

function ClassicWorkplace({ me, onPult }: { me: Me; onPult?: () => void }) {
  const view = useWorkspaceView();
  const profileKey = "bh.roleFocus." + me.id;
  const [choice, setChoice] = useState<{key:string; value:string} | null>(null);
  const profile = choice?.key === profileKey ? choice.value : (()=>{try {return localStorage.getItem(profileKey) || "";} catch {return "";}})();
  const setProfile = (value:string) => {
    setChoice({key:profileKey,value});
    try {localStorage.setItem(profileKey,value);} catch { /* selection remains in memory */ }
  };
  const nav = useNavigate();
  const loc = useLocation();
  const [w] = useQueryParam("w");                       // уровень: null — входы, "all" — все блоки, иначе — направление
  const group = w && w !== "all" ? WP_GROUPS.find((g) => g.key === w) || null : null;
  const level: "entries" | "group" | "all" = w === "all" ? "all" : group ? "group" : "entries";
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState("");
  const load = (fresh = false) => api.get<Data>(workplaceUrl("/api/workplace", fresh)).then(setD).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); }, []);
  const visibleAll = useMemo(() => d ? d.layout.order.filter((b) => !d.layout.hidden.includes(b)) : [], [d]);
  // второй уровень показывает только блоки выбранного направления (в пользовательском порядке)
  const visible = useMemo(() => level === "group" ? visibleAll.filter((b) => group!.blocks.includes(b)) : visibleAll, [visibleAll, level, group]);
  const [measured, setMeasured] = useState<Record<string, number>>({});
  const rootRef = useRef<HTMLDivElement | null>(null);
  const cols = useMemo(() => d ? arrange(d, visible, measured) : [[], []], [d, visible, measured]);
  // второй проход: после отрисовки измеряем настоящие высоты блоков и раскладываем по колонкам заново
  useLayoutEffect(() => {
    if (!d || !rootRef.current) return;
    const m: Record<string, number> = {};
    rootRef.current.querySelectorAll<HTMLElement>("[data-block]").forEach((el) => { m[el.dataset.block!] = el.offsetHeight; });
    const changed = Object.keys(m).some((k) => Math.abs((measured[k] ?? -1) - m[k]) > 4);
    if (changed) setMeasured(m);
  }, [d, visible]);
  // переход с показателя «#блок» или по ссылке …#блок: прокрутить к блоку и подсветить его
  useEffect(() => {
    if (!d || level === "entries" || !loc.hash) return;
    const el = rootRef.current?.querySelector<HTMLElement>(`[data-block="${loc.hash.slice(1)}"]`);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "start" }); el.classList.add("wp-flash"); setTimeout(() => el.classList.remove("wp-flash"), 1600);
  }, [d, level, loc.hash, cols]);
  if (!d) return err ? <ErrorState hint={err} onRetry={() => { setErr(""); load(); }} /> : <Loading text="Загрузка рабочего места…" />;
  const done = (t: TaskRow) => api.post(`/api/tasks/${t.id}/done`, { comment: "с рабочего места" }).then(() => load(true)).catch((e) => setErr((e as Error).message));

  const closeTask = async (id: string, title: string) => { if ((await askConfirm(`Закрыть задачу «${title}»?`))) api.post(`/api/tasks/${id}/done`, { comment: "с рабочего места" }).then(() => load(true)).catch((e) => setErr((e as Error).message)); };
  const block = (code: string) => {
    switch (code) {
      case "todo": { const list = d.todo || []; const [top, ...rest] = list; const shown = rest.slice(0, 11); return (
        <div key={code} data-block={code} className="wp-card wp-todo">
          <div className="wp-head"><h2>Что сделать {list.length > 0 && <span className="muted">· {list.length}</span>}{list.some((x) => x.overdue) && <span className="badge bad" style={{ marginLeft: 6 }}>{list.filter((x) => x.overdue).length} просроч.</span>}</h2><Link to="/tasks" className="muted">все задачи →</Link></div>
          {!top && <div className="muted" style={{ fontSize: 13 }}>Сейчас ничего не ждёт вашего действия.</div>}
          {top && (
            <div className={`wp-todo-top tone-${top.tone}`}>
              <div style={{ minWidth: 0 }}><div className="wp-todo-when">{top.when}</div><div className="wp-todo-title">{top.title}</div><div className="muted" style={{ fontSize: 13 }}>{top.sub}</div></div>
              <div className="row" style={{ gap: 6, flex: "0 0 auto" }}>
                {top.can_close && top.task_id && <button className="btn ghost" onClick={() => closeTask(top.task_id!, top.title)}>Выполнено</button>}
                <button className="btn" onClick={() => nav(top.url)}>{top.action}</button></div>
            </div>)}
          {shown.length > 0 && <ul className="wp-todo-list">{shown.map((x, i) => (
            <li key={i}>
              <i className={`wp-todo-dot tone-${x.tone}`} />
              <Link to={x.url} style={{ flex: 1, minWidth: 0 }}><div className="wp-todo-t">{x.title}</div><small className="muted">{x.sub}</small></Link>
              <span className={`wp-todo-w tone-${x.tone}`}>{x.when}</span>
              {x.can_close && x.task_id ? <button className="btn ghost wp-todo-done" title="Отметить выполненной" aria-label={`Выполнено: ${x.title}`} onClick={() => closeTask(x.task_id!, x.title)}>✓</button> : <span className="wp-todo-done" />}
            </li>))}</ul>}
          {rest.length > shown.length && <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>ещё {rest.length - shown.length} — в «Мои задачи» и в списке сделок</div>}
        </div>); }
      case "focus": return d.focus && (
        <div key={code} data-block={code} className="wp-card wp-focus" style={{ borderColor: TONE_DOT[d.focus.tone] || "#141413" }}>
          <div className="wp-h" style={{ color: "var(--accent)" }}>Главное сейчас</div>
          <div style={{ fontSize: 20, fontWeight: 700, lineHeight: 1.2, marginTop: 6 }}>{d.focus.title}</div>
          <div style={{ color: "var(--muted)", marginTop: 6 }}>{d.focus.text}</div>
          <div className="row" style={{ marginTop: 14, gap: 8 }}><button className="btn" onClick={() => nav(d.focus!.url)}>{d.focus.action}</button></div>
        </div>);
      case "briefing": return d.briefing && <div key={code} data-block={code}><BriefingBlock initial={d.briefing} /></div>;
      case "today": return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Сегодня</h2><Link to="/tasks" className="muted">неделя →</Link></div>
          <div className="wp-week">{d.today.week.map((w) => (
            <div key={w.date} className={`wp-day ${w.today ? "cur" : ""}`}><span className="wd">{w.wd}</span><span className="n">{w.day}</span>
              <span className="dots">{w.tones.slice(0, 3).map((t) => <i key={t} style={{ background: TONE_DOT[t] }} />)}{w.count === 0 && <i style={{ background: "transparent" }} />}</span></div>))}</div>
          {d.today.events.length === 0 && <div className="muted" style={{ fontSize: 13 }}>Событий на сегодня нет — сроки по сделкам и задачам появятся здесь.</div>}
          <div className="wp-list">{d.today.events.map((e, i) => (
            <Link key={i} to={e.url} className="wp-ev" style={{ background: TONE_BG[e.tone] || "#fafafa", borderLeftColor: TONE_DOT[e.tone] }}>
              <span className="t">{e.time || (e.kind === "task" ? "задача" : e.kind === "kp" ? "срок" : "")}</span><span><b>{e.title}</b><small>{e.sub}</small></span></Link>))}</div>
        </div>);
      case "tasks": return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Задачи и поручения <span className="muted">· {d.tasks_total}</span>{d.tasks_overdue > 0 && <span className="badge bad" style={{ marginLeft: 6 }}>{d.tasks_overdue} просроч.</span>}</h2><Link to="/tasks" className="muted">все →</Link></div>
          {d.tasks.length === 0 && <div className="muted" style={{ fontSize: 13 }}>Открытых задач нет.</div>}
          <ul className="wp-tasks">{d.tasks.map((t) => (
            <li key={t.id}>{t.can_close ? <input type="checkbox" aria-label="Выполнено" onChange={async () => { if ((await askConfirm(`Закрыть задачу «${t.title}»?`))) done(t); }} /> : <span className="badge">В сделке</span>}
              <Link to={t.url || `/deals/${t.deal_id}`} style={{ flex: 1, minWidth: 0 }}><div style={{ fontWeight: 500 }}>{t.title}{t.as_deputy && <span className="badge" style={{ marginLeft: 6, fontSize: 10 }}>замещение</span>}</div>
                <small style={{ color: t.overdue ? "var(--bad)" : "var(--muted)" }}>{t.overdue ? `просрочено ${-t.days_left} дн.` : t.days_left === 0 ? "сегодня" : t.days_left === 1 ? "завтра" : dShort(t.due)} · {t.deal_number} {t.client_name}</small></Link>
              {t.priority !== "normal" && <span className={`badge ${t.priority === "urgent" ? "bad" : "warn"}`}>{t.priority === "urgent" ? "срочно" : "важно"}</span>}</li>))}</ul>
        </div>);
      case "deals": return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Сделки — требуют действия</h2><Link to="/deals" className="muted">все сделки →</Link></div>
          {d.deals.length === 0 && <div className="muted" style={{ fontSize: 13 }}>Сделок, ждущих действия, нет.</div>}
          {d.deals.length > 0 && <div style={{ overflowX: "auto" }}><table className="wp-table">
            <thead><tr><th>Сделка</th><th>Клиент</th><th>Статус</th>{d.fin && <th className="num">Сумма</th>}<th>Что сделать</th></tr></thead>
            <tbody>{d.deals.map((r) => (
              <tr key={r.id} onClick={() => nav(r.url || `/deals/${r.id}`)}>
                <td><b>{r.number}</b>{r.exec && <div className="muted" style={{ fontSize: 11 }}>этапы {r.exec.done}/{r.exec.total}{r.exec.delay > 0 ? ` · +${r.exec.delay} дн.` : ""}</div>}</td>
                <td>{r.client_name}<div className="muted" style={{ fontSize: 11 }}>{r.equipment}</div></td>
                <td><span className="badge" style={{ fontSize: 11 }}>{r.status_title}</span></td>
                {d.fin && <td className="num">{r.price_rub ? money(r.price_rub) : "—"}</td>}
                <td style={{ color: TONE_FG[r.tone] || "var(--ink)" }}>{r.action || <span className="muted">—</span>}</td></tr>))}</tbody></table></div>}
        </div>);
      case "approvals": return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Ждут моего решения {d.approvals.length > 0 && <span style={{ color: "var(--accent)" }}>· {d.approvals.length}</span>}</h2></div>
          {d.approvals.length === 0 && <div className="muted" style={{ fontSize: 13 }}>Ничего не ждёт — всё согласовано.</div>}
          <div className="wp-list">{d.approvals.map((a, i) => (
            <div key={i} className="wp-appr"><div style={{ minWidth: 0 }}><div style={{ fontWeight: 600 }}>{a.title}</div><small className="muted">{a.sub}{a.waiting_since ? ` · ждёт ${ago(a.waiting_since)}` : ""}</small></div>
              <button className="btn ghost" onClick={() => nav(a.url)}>Рассмотреть</button></div>))}</div>
        </div>);
      case "attention": return d.attention.length > 0 ? (
        <div key={code} data-block={code} className="wp-card" style={{ borderColor: "#f3b4b4" }}>
          <div className="wp-head"><h2 style={{ color: "var(--bad)" }}>Требует вмешательства</h2></div>
          <div className="wp-list">{d.attention.map((a, i) => <Link key={i} to={a.url} className="wp-att"><b>{a.title}</b><small className="muted">{a.sub}</small></Link>)}</div>
        </div>) : null;
      case "money": return d.money && (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Денежный поток, 8 недель</h2><Link to={d.money.url || "/summary?kind=money"} className="muted">подробно →</Link></div>
          <div className="row muted" style={{ fontSize: 12, gap: 14, marginBottom: 8 }}><span>дебиторка просрочена: <b style={{ color: d.money.receivable_count ? "var(--bad)" : "inherit" }}>{d.money.receivable_count ? `${money(d.money.receivable_sum)} ₽ · ${d.money.receivable_count}` : "нет"}</b></span>
            {d.money.min_cum == null ? <span>прогнозный остаток: <b style={{ color: "var(--warn)" }}>остаток счетов не подтверждён</b></span>
              : <span>минимум прогнозного остатка: <b style={{ color: d.money.min_cum < 0 ? "var(--bad)" : "inherit" }}>{money(d.money.min_cum)} ₽ · {d.money.min_week}</b></span>}</div>
          <Bars curve={d.money.curve} />
        </div>);
      case "funnel": { const mx = Math.max(1, ...d.funnel.map((f) => f.count)); return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Воронка квартала</h2><span className="muted" style={{ fontSize: 12 }}>{d.user.role === "manager" ? "по моим сделкам" : "по всем сделкам"}</span></div>
          <div className="wp-funnel">{d.funnel.map((f) => <div key={f.code}><b>{f.count}</b><div className="bar" style={{ height: `${Math.max(6, Math.round(80 * f.count / mx))}px`, background: f.code === "won" ? "#86efac" : f.code === "approval" ? "#fdba74" : "#d4d4d8" }} /><small>{f.title}{f.parts ? <span className="muted"> · ЗЧ {f.parts}</span> : null}</small></div>)}</div>
        </div>); }
      case "team": return d.team.length > 0 ? (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Команда · нагрузка</h2></div>
          <div className="wp-list" style={{ gap: 6 }}>{d.team.map((t) => (
            <div key={t.name} className="wp-team"><span>{t.name}</span><div className="track"><div style={{ width: `${Math.round(t.share * 100)}%`, background: t.overdue ? "#fca5a5" : "#a1a1aa" }} /></div><small className="muted">{t.open + t.exec} сд.{t.overdue ? ` · ${t.overdue} проср.` : ""}</small></div>))}</div>
        </div>) : null;
      case "notifications": return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Уведомления</h2></div>
          {d.notifications.length === 0 && <div className="muted" style={{ fontSize: 13 }}>Новых уведомлений нет.</div>}
          <div className="wp-list" style={{ gap: 8 }}>{d.notifications.slice(0, 6).map((n) => (
            <div key={n.id} className="wp-note" onClick={() => n.deal_id && nav(`/deals/${n.deal_id}`)} style={{ cursor: n.deal_id ? "pointer" : "default", opacity: n.read ? .7 : 1 }}>
              <i style={{ background: n.read ? "#d4d4d8" : "#ff3131" }} /><div><div style={{ fontSize: 13 }}>{n.text}</div><small className="muted">{ago(n.at)}</small></div></div>))}</div>
        </div>);
      case "deadlines": return (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Ближайшие сроки</h2></div>
          {d.upcoming.length === 0 && <div className="muted" style={{ fontSize: 13 }}>В ближайшие две недели сроков нет.</div>}
          <div className="wp-list" style={{ gap: 6 }}>{d.upcoming.map((e, i) => <Link key={i} to={e.url} className="wp-dl"><span>{e.title}<small className="muted">{e.sub}</small></span><b style={{ color: TONE_FG[e.tone] }}>{dShort(e.on)}</b></Link>)}</div>
        </div>);
      case "legal": return d.legal && (
        <div key={code} data-block={code} className="wp-card">
          <div className="wp-head"><h2>Юридический блок</h2><Link to="/legal" className="muted">открыть →</Link></div>
          <div className="wp-grid2" style={{ marginBottom: 8 }}>
            <Link to="/legal?tab=contracts" className="wp-mini"><b style={{ color: d.legal.contracts_visas ? "var(--warn)" : "inherit" }}>{d.legal.contracts_visas}</b><small>договоров ждут вашей визы</small></Link>
            <Link to="/legal?tab=contracts" className="wp-mini"><b>{d.legal.contracts_review}</b><small>на согласовании · {d.legal.contracts_signing} на подписи</small></Link>
            <Link to="/legal?tab=contracts" className="wp-mini"><b style={{ color: d.legal.contracts_expiring ? "var(--warn)" : "inherit" }}>{d.legal.contracts_expiring}</b><small>договоров истекает в 30 дней</small></Link>
            <Link to="/legal?tab=contracts" className="wp-mini"><b style={{ color: d.legal.contracts_no_scan ? "var(--bad)" : "inherit" }}>{d.legal.contracts_no_scan}</b><small>договоров без скана</small></Link>
          </div>
          <div className="wp-grid2" style={{ marginBottom: 8 }}>
            <Link to="/legal?tab=claims" className="wp-mini"><b style={{ color: d.legal.claims_signing ? "var(--warn)" : "inherit" }}>{d.legal.claims_open ?? 0}</b><small>претензий в работе · {d.legal.claims_signing ?? 0} на подписи</small></Link>
            <Link to="/legal?tab=claims" className="wp-mini"><b style={{ color: d.legal.claims_answer_overdue ? "var(--bad)" : "inherit" }}>{d.legal.claims_answer_overdue ?? 0}</b><small>истёк срок ответа</small></Link>
          </div>
          <div className="wp-grid2">
            <Link to="/legal?tab=contracts" className="wp-mini"><b style={{ color: d.legal.lawyer_review ? "var(--warn)" : "inherit" }}>{d.legal.lawyer_review}</b><small>на проверке юриста</small></Link>
            <Link to="/legal?tab=contracts" className="wp-mini"><b>{d.legal.commercial_review}</b><small>коммерческое согласование</small></Link>
            <Link to="/legal?tab=poa" className="wp-mini"><b style={{ color: d.legal.poa_expiring ? "var(--warn)" : "inherit" }}>{d.legal.poa_expiring}</b><small>доверенностей истекает</small></Link>
            <Link to="/legal?tab=poa" className="wp-mini"><b>{d.legal.poa_no_scan}</b><small>без подписанного скана</small></Link>
          </div>
        </div>);
      case "quick": return (
        <div key={code} data-block={code} className="wp-card wp-dark">
          <div className="wp-head"><h2>Быстрые действия</h2></div>
          <div className="wp-grid2">{d.quick.map((q) => <button key={q.url} className="wp-qa" onClick={() => nav(q.url)}>{q.title}</button>)}</div>
        </div>);
      default: return null;
    }
  };

  const kpiRow = visibleAll.includes("kpis") && (
    <section className="wp-kpis">{d.kpis.map((k) => (
      <button key={k.title} type="button" className={`wp-kpi ${view.enabled ? k.tone : ""} ${k.url ? "link" : ""}`} title={k.url ? "открыть" : undefined}
        onClick={() => { if (!k.url) return; if (k.url.startsWith("#")) {
          const b = k.url.slice(1);
          const el = rootRef.current?.querySelector<HTMLElement>(`[data-block="${b}"]`);
          if (el) { el.scrollIntoView({ behavior: "smooth", block: "start" }); el.classList.add("wp-flash"); setTimeout(() => el.classList.remove("wp-flash"), 1600); }
          else nav(`/?w=${groupOf(b)}#${b}`);          // на уровне входов блока нет — открыть его направление
        } else nav(k.url); }}>
        <small>{k.title}</small><b style={{ color: TONE_FG[k.tone] && k.tone ? TONE_FG[k.tone] : "inherit" }}>{k.value}</b><span className="muted">{k.sub}</span></button>))}</section>);
  const quickRest = visibleAll.includes("quick") ? d.quick.slice(1) : [];
  const head = (
    <header className="wp-top">
      <div><h1>{view.enabled ? d.user.role_title : `${d.user.greeting}, ${d.user.first_name || d.user.name}`}</h1><div className="muted" style={{ fontSize: 13 }}>{d.date.text} · {view.enabled ? d.user.name : d.user.role_title} · {d.today.events.length} событий сегодня{d.tasks_overdue ? ` · ${d.tasks_overdue} задач просрочено` : ""}</div></div>
      <div className="row" style={{ gap: 8, flexWrap: "wrap", justifyContent: "flex-end" }}>
        {onPult && <div className="wp-exec-switch" role="group" aria-label="Вид рабочего места"><button className="cur" aria-pressed="true">{view.enabled ? "Мои блоки" : "Обычный вид"}</button><button onClick={onPult}>Пульт</button></div>}
        <button className="btn ghost" onClick={() => nav("/support?new=1&from=/")} title="Обращение в поддержку внутри CRM">Сообщить о проблеме</button>
        {level === "entries" && <ActionMenu label="Быстрые действия" items={quickRest} onPick={(u) => nav(u)} />}
        {d.quick[0] && <button className="btn add" onClick={() => nav(d.quick[0].url)}>{d.quick[0].title}</button>}
      </div>
    </header>);
  // «хвосты» одной строкой (D-149 — ЗГД, D-252 — юрист, ФД, логист): ссылки на существующие списки
  const tailsRow = d.tails ? (
    <div className="wp-tails" aria-label="Хвосты">
      <b>Закрыть хвосты:</b>
      {d.tails.some((t) => t.value > 0)
        ? d.tails.filter((t) => t.value > 0).map((t) => <Link key={t.key} to={t.url}><b>{t.value}</b> {t.title}</Link>)
        : <span className="muted">нет — всё закрыто</span>}
    </div>) : null;
  // переключатель направлений второго уровня: из любого направления — в соседнее, в полный вид и назад к входам
  const groupsShown = WP_GROUPS.filter((g) => g.blocks.some((b) => visibleAll.includes(b)));
  const views = (
    <div className="lv-views" role="navigation" aria-label="Направления рабочего места">
      <Link to="/">Входы</Link>
      {groupsShown.map((g) => <Link key={g.key} to={`/?w=${g.key}`} className={w === g.key ? "cur" : ""} aria-current={w === g.key ? "page" : undefined}>{g.title}</Link>)}
      <Link to="/?w=all" className={w === "all" ? "cur" : ""} aria-current={w === "all" ? "page" : undefined}>Все блоки</Link>
      <Link to="/settings?s=workplace">Настроить блоки</Link>
    </div>);

  if (level !== "entries") {
    return (
      <div className="wp" ref={rootRef}>
        {<Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: level === "all" ? "Все блоки" : group!.title }]} />}
        {head}
        {tailsRow}
        {views}
        {me.roles.some((r) => r.code === "gd") && level === "all" && <DownloadRequests />}
        {level === "all" && kpiRow}
        {level === "group" && visible.length === 0 && <div className="card muted">Блоки этого направления скрыты в настройках рабочего места или недоступны для роли. <Link to="/settings?s=workplace">Настроить блоки</Link></div>}
        <section className="wp-cols">
          <div className="wp-col">{cols[0].map(block)}</div>
          <div className="wp-col">{cols[1].map(block)}</div>
        </section>
      </div>);
  }

  // ---------------- уровень входов
  const on = (b: string) => visibleAll.includes(b);
  const perm = (g: string) => (me.perms?.[g] ?? 0) >= 1;
  const entries: Entry[] = [];
  const mainEntries: Entry[] = [];
  // D-181, D-205, D-296: реестра сделок нет у инженера, бухгалтеров, специалиста по гарантии и делопроизводителя (как в меню RoleNav)
  const onlyEngineer = me.roles.length > 0 && me.roles.every((x) => ["engineer", "payroll", "warranty", "accountant", "clerk"].includes(x.code));
  const hasRole = (c: string) => me.roles.some((x) => x.code === c);
  if (!onlyEngineer) {   // «Сделки» и «Задачи» — главные входы у всех (как пункты меню); счётчики — только из видимых блоков
    const dl = on("deals") ? d.deals : [];
    const first = dl.find((r) => r.tone === "bad") || dl[0];
    const inWork = d.funnel.filter((f) => f.code !== "won" && f.code !== "lost").reduce((a, f) => a + f.count, 0);
    mainEntries.push({ key: "deals", title: "Сделки", to: "/deals", big: true,
      stats: [
        ...(on("deals") ? [{ value: dl.length, label: "требуют действия", tone: (dl.some((r) => r.tone === "bad") ? "bad" : "") as "bad" | "", to: "/?w=deals#deals" }] : []),
        ...(on("approvals") ? [{ value: d.approvals.length, label: "ждут моего решения", tone: (d.approvals.length ? "warn" : "") as "warn" | "", to: "/?w=deals#approvals" }] : []),
        ...(on("funnel") ? [{ value: inWork, label: "в воронке квартала", to: "/?w=deals#funnel" }] : []),
        ...(on("team") && d.team.some((t) => t.overdue) ? [{ value: d.team.reduce((a, t) => a + t.overdue, 0), label: "просрочено в команде", tone: "bad" as const, to: "/?w=deals#team" }] : []),
      ],
      hint: ["deals", "approvals", "funnel", "team"].some(on) ? undefined : "реестр сделок и заявок на запчасти, карточки, расчёты и исполнение",
      top: on("approvals") && d.approvals[0] ? { label: <b>{d.approvals[0].title}</b>, sub: `ждёт решения · ${d.approvals[0].sub}`, to: d.approvals[0].url, tone: "warn" }
        : first ? { label: <b>{first.number} · {first.client_name}</b>, sub: first.action || first.status_title, to: first.url || `/deals/${first.id}`, tone: first.tone } : null,
      links: [{ label: "Все данные направления", to: "/?w=deals" }, { label: "Реестр сделок", to: "/deals" }],
      ...{ icon: "deals" as const } });
  }
      const todo = on("todo") ? d.todo || [] : [];
    const td0 = todo[0];
    const t0 = on("tasks") ? (d.tasks.find((t) => t.overdue) || d.tasks[0]) : undefined;
    const dl0 = on("deadlines") ? d.upcoming[0] : undefined;
    mainEntries.push({ key: "tasks", title: "Задачи", to: "/tasks", big: true,
      hint: ["todo", "tasks", "today", "deadlines"].some(on) ? undefined : "задачи и поручения по сделкам, сроки",
      stats: [
        ...(on("todo") ? [{ value: todo.length, label: "что сделать", to: "/?w=tasks#todo" }, ...(todo.some((x) => x.overdue) ? [{ value: todo.filter((x) => x.overdue).length, label: "просрочено", tone: "bad" as const, to: "/?w=tasks#todo" }] : [])] : []),
        ...(on("tasks") ? [{ value: d.tasks_total, label: "открыто", to: "/tasks" }, { value: d.tasks_overdue, label: "просрочено", tone: (d.tasks_overdue ? "bad" : "") as "bad" | "", to: "/tasks" }] : []),
        ...(on("today") ? [{ value: d.today.events.length, label: "событий сегодня", to: "/?w=tasks#today" }] : []),
        ...(on("deadlines") ? [{ value: d.upcoming.length, label: "сроков за 2 недели", to: "/?w=tasks#deadlines" }] : []),
      ],
      top: td0 ? { label: <b>{td0.title}</b>, sub: `${td0.when} · ${td0.sub}`, to: td0.url, tone: td0.tone }
        : t0 ? { label: <b>{t0.title}</b>, sub: `${t0.overdue ? `просрочено ${-t0.days_left} дн.` : t0.days_left === 0 ? "сегодня" : t0.days_left === 1 ? "завтра" : dShort(t0.due)} · ${t0.deal_number} ${t0.client_name}`, to: t0.url || `/deals/${t0.deal_id}`, tone: t0.overdue ? "bad" : "" }
        : dl0 ? { label: <b>{dl0.title}</b>, sub: `${dShort(dl0.on)} · ${dl0.sub}`, to: dl0.url, tone: dl0.tone } : null,
      links: [{ label: "Все данные направления", to: "/?w=tasks" }, { label: "Задачи", to: "/tasks" }],
      ...{ icon: "assign" as const } });
     // D-116: одна и та же сделка не показывается и в «Сделках», и в «Задачах» — в «Сделках» берётся следующая
    const [de, te] = mainEntries;
    if (de?.top && te?.top && de.top.to.split("?")[0] === te.top.to.split("?")[0]) {
      const other = (on("deals") ? d.deals : []).find((r) => (r.url || `/deals/${r.id}`).split("?")[0] !== te.top!.to.split("?")[0]);
      de.top = other ? { label: <b>{other.number} · {other.client_name}</b>, sub: other.action || other.status_title, to: other.url || `/deals/${other.id}`, tone: other.tone } : null;
    }
     // D-226: новый вид — до трёх дел в «Сделках» и «Задачах» сразу (тот же порядок, без повторов между блоками)
    const key = (u: string) => u.split("?")[0];
    const used = new Set([de?.top, te?.top].filter(Boolean).map((t) => key(t!.to)));
    if (te?.top) {
      const todo = on("todo") ? d.todo || [] : [];
      te.more = (todo.length ? todo.map((x) => ({ label: <b>{x.title}</b>, sub: `${x.when} · ${x.sub}`, to: x.url, tone: x.tone }))
        : (on("tasks") ? d.tasks : []).map((t) => ({ label: <b>{t.title}</b>, sub: `${t.overdue ? `просрочено ${-t.days_left} дн.` : t.days_left === 0 ? "сегодня" : t.days_left === 1 ? "завтра" : dShort(t.due)} · ${t.deal_number} ${t.client_name}`, to: t.url || `/deals/${t.deal_id}`, tone: t.overdue ? "bad" : "" })))
        .filter((x) => x.label && !used.has(key(x.to)) && x.to !== te.top!.to).slice(0, 2);
      te.more.forEach((x) => used.add(key(x.to)));
    }
    if (de?.top) {
      de.more = (on("deals") ? d.deals : []).map((r) => ({ label: <b>{r.number} · {r.client_name}</b>, sub: r.action || r.status_title, to: r.url || `/deals/${r.id}`, tone: r.tone }))
        .filter((x) => !used.has(key(x.to))).slice(0, 2);
    }
  if (on("attention") || on("notifications") || on("briefing") || on("focus")) {
    const unread = d.notifications.filter((n) => !n.read).length;
    const att0 = on("attention") ? d.attention[0] : undefined;
    entries.push({ key: "attention", title: "Внимание и уведомления", to: "/?w=attention",
      attention: on("attention") && d.attention.length ? `${d.attention.length} требует вмешательства` : undefined,
      stats: [
        ...(on("briefing") && d.briefing ? [{ value: d.briefing.items.length, label: "приоритетов дня", to: "/?w=attention#briefing" }] : []),
        ...(on("notifications") ? [{ value: unread, label: "новых уведомлений", tone: (unread ? "warn" : "") as "warn" | "", to: "/?w=attention#notifications" }] : []),
      ],
      top: att0 ? { label: <b>{att0.title}</b>, sub: att0.sub, to: att0.url, tone: "bad" } : null,
      links: [{ label: "Сводка дня, внимание и уведомления", to: "/?w=attention" }] });
  }
  if (on("money") && d.money) {
    entries.push({ key: "money", title: "Деньги", to: perm("finance_section") ? "/finance" : (d.money.url || "/summary?kind=money"),
      stats: [
        { value: d.money.receivable_count ? `${money(d.money.receivable_sum)} ₽` : "нет", label: `дебиторка просрочена${d.money.receivable_count ? ` · ${d.money.receivable_count}` : ""}`, tone: d.money.receivable_count ? "bad" : "" },
        { value: d.money.min_cum == null ? "не подтв." : `${money(d.money.min_cum)} ₽`, label: d.money.min_cum == null ? "остаток счетов" : `минимум остатка · ${d.money.min_week}`, tone: d.money.min_cum == null ? "warn" : d.money.min_cum < 0 ? "bad" : "" },
      ],
      links: [{ label: "Денежный поток, 8 недель", to: "/?w=money" }, { label: "Подробно", to: d.money.url || "/summary?kind=money" }] });
  }
  if (on("legal") && d.legal) {
    const L = d.legal;
    entries.push({ key: "legal", title: "Юридический блок", to: "/legal",
      stats: [
        { value: L.contracts_visas, label: "ждут вашей визы", tone: L.contracts_visas ? "warn" : "", to: "/legal?tab=contracts" },
        { value: L.contracts_no_scan, label: "договоров без скана", tone: L.contracts_no_scan ? "warn" : "", to: "/legal?tab=contracts" },
        { value: L.claims_open ?? 0, label: "претензий в работе", to: "/legal?tab=claims" },
        ...(L.claims_answer_overdue ? [{ value: L.claims_answer_overdue, label: "истёк срок ответа", tone: "bad" as const, to: "/legal?tab=claims" }] : []),
      ],
      links: [{ label: "Все юридические показатели", to: "/?w=legal" }] });
  }
  // остальные направления по ролям — те же правила видимости, что и в меню
  if (perm("finance_section") && !entries.some((e) => e.key === "money")) entries.push({ key: "finance", title: "Финансы", to: "/finance", hint: "обзор, платёжный календарь, дебиторка и кредиторка, ликвидность" });

  // D-296: рабочий список роли — свой раздел вместо «Сделок» (шаблон рабочего места ТЗ)
  if (hasRole("engineer")) entries.push({ key: "service", title: "Мои наряды", to: "/service?tab=orders", hint: "заказ-наряды: начать, отметить работы, закрыть с подписью клиента" });
  if (hasRole("warranty")) entries.push({ key: "fleet", title: "Парк и гарантия", to: "/fleet", hint: "машины клиентов, гарантийные дела, претензии заводу" });
  if (hasRole("clerk")) entries.push({ key: "office", title: "Документооборот", to: "/office?t=control", hint: "входящие и исходящие, приказы, сроки исполнения и ознакомление" });
  if (hasRole("payroll")) entries.push({ key: "hr", title: "Персонал", to: "/hr", hint: "сотрудники, приёмы и увольнения, приказы" });
  // вход без видимых данных (блоки направления скрыты в настройках) — с пояснением, что внутри
  const HINTS: Record<string, string> = { deals: "реестр сделок и заявок на запчасти, карточки, расчёты и исполнение", tasks: "задачи и поручения по сделкам, сроки" };
  mainEntries.forEach((e) => { if (!e.stats?.length && !e.top) e.hint = HINTS[e.key]; });
  const { items, primary: allPrimary } = navItems(me);
  const selected = me.roles.find(r => r.code === profile);
  const primary = selected ? navItems({ ...me, roles: [selected] }).primary : allPrimary;
  const links = [...primary].flatMap(key => items.filter(i => i.key === key && key !== "work"));
  const homeBlock = ["todo", "tasks", "today", "deadlines"].find(on);
  const roleFocus = view.enabled && (
    <div className="bh-columns">
      <div className="bh-rail">
        {on("focus") && d.focus && block("focus")}
        <ActionQueue key={me.id} meId={me.id} />
        {homeBlock && homeBlock !== "todo" && block(homeBlock)}
        <RecentActivity limit={5} />
      </div>
      <section className="card bh-depts">
        <h2>Мои разделы</h2>
        {me.roles.length > 1 && <label className="f">Быстрые переходы для роли
          <select value={selected?.code || ""} onChange={e => setProfile(e.target.value)}>
            <option value="">Все мои роли</option>
            {me.roles.map(r => <option key={r.code} value={r.code}>{r.title}</option>)}
          </select>
        </label>}
        {links.map(i => <Link key={i.key} to={i.to}><Icon k={i.key} /><span>{i.label}</span><b aria-hidden="true">→</b></Link>)}
        {view.openAssistant && <button type="button" className="btn bh-assistant" onClick={view.openAssistant}>Открыть ИИ-помощника</button>}
      </section>
    </div>);
  const narrow = typeof window !== "undefined" && window.matchMedia?.("(max-width: 760px)").matches;   // телефон: «Задачи» (что сделать) — первыми
  return (
    <div className="wp" ref={rootRef}>
      {err && <div className="alert error" role="alert">{err}</div>}
      {head}
      {tailsRow}
      {me.roles.some((r) => r.code === "gd") && <DownloadRequests />}
      <NewsStrip me={me} />
      {kpiRow}
      {roleFocus}
      {!view.enabled && on("focus") && d.focus && (
        <div className="lv-alert" style={{ borderLeftColor: TONE_DOT[d.focus.tone] || "var(--accent)" }}>
          <div style={{ minWidth: 0 }}><div className="wp-h" style={{ color: "var(--accent)" }}>Главное сейчас</div><div className="t">{d.focus.title}</div><div className="muted" style={{ fontSize: 13 }}>{d.focus.text}</div></div>
          <button className="btn" onClick={() => nav(d.focus!.url)}>{d.focus.action}</button>
        </div>)}
      {mainEntries.length > 0 && <EntryGrid className="main" entries={narrow ? [...mainEntries].sort((a) => (a.key === "tasks" ? -1 : 0)) : mainEntries} />}
      {entries.length > 0 && <EntryGrid entries={entries} />}
      {!view.enabled && <RecentActivity limit={6} />}
      <div className="lv-views"><Link to="/?w=all">Все блоки рабочего места в полном виде</Link><Link to="/settings?s=workplace">Настроить блоки</Link></div>
    </div>
  );
}

function Bars({ curve }: { curve: { label: string; in: number; out: number; net: number; cum: number | null }[] }) {
  const mx = Math.max(1, ...curve.map((c) => Math.max(c.in, c.out)));
  return (
    <div>
      <div className="wp-bars">{curve.map((c) => (
        <div key={c.label} title={`поступления ${money(c.in)} · платежи ${money(c.out)} · прогнозный остаток ${c.cum == null ? "не подтверждён" : money(c.cum)}`}>
          <small style={{ color: c.net < 0 ? "var(--bad)" : "var(--ok)" }}>{c.in || c.out ? (c.net >= 0 ? "+" : "−") + money(Math.abs(c.net)) : ""}</small>
          <div className="pair"><div style={{ height: `${Math.round(70 * c.in / mx)}px`, background: "#15803d" }} /><div style={{ height: `${Math.round(70 * c.out / mx)}px`, background: "#ff3131", opacity: .85 }} /></div>
          <small className="muted">{c.label}</small></div>))}</div>
      <div className="row muted" style={{ fontSize: 11, gap: 12, marginTop: 6 }}><span><i className="wp-sw" style={{ background: "#15803d" }} />поступления</span><span><i className="wp-sw" style={{ background: "#ff3131" }} />платежи</span><span>RUB · договоры, заказы, партии, прогноз расчёта</span></div>
    </div>);
}

/** Блок «Рабочее место» в Настройках: видимость и порядок блоков главной страницы; для ЗГД — закрепление блоков по ролям. */
export function WorkplaceSettings() {
  const [d, setD] = useState<Data | null>(null);
  const [saved, setSaved] = useState("");
  const [err, setErr] = useState("");
  const load = (fresh = false) => api.get<Data>(workplaceUrl("/api/workplace", fresh)).then(setD).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); }, []);
  if (!d) return err ? <ErrorState hint={err} onRetry={() => { setErr(""); load(); }} /> : <Loading />;
  return (
    <>
      {saved && <div className="alert ok">{saved}</div>}
      <Setup key={d.layout.order.join(",") + d.layout.hidden.join(",")} d={d} onSaved={() => { setSaved("Раскладка главной страницы сохранена"); load(true); }} />
    </>);
}

function Setup({ d, onClose, onSaved }: { d: Data; onClose?: () => void; onSaved: () => void }) {
  const [order, setOrder] = useState(d.layout.order);
  const [hidden, setHidden] = useState(d.layout.hidden);
  const [role, setRole] = useState(d.user.role);
  const [req, setReq] = useState<Record<string, string[]>>({ ...d.layout.role_required, [d.user.role]: d.layout.required });
  const [msg, setMsg] = useState("");
  const titles = d.layout.all_blocks;
  const move = (b: string, dir: -1 | 1) => { const i = order.indexOf(b); const j = i + dir; if (j < 0 || j >= order.length) return; const n = [...order]; [n[i], n[j]] = [n[j], n[i]]; setOrder(n); };
  const save = () => api.put("/api/workplace/layout", { order, hidden }).then(onSaved).catch((e) => setMsg((e as Error).message));
  const saveRole = () => api.put("/api/workplace/role-blocks", { role, required: req[role] || [] }).then(() => setMsg(`Обязательные блоки для роли «${d.layout.roles[role]}» сохранены`)).catch((e) => setMsg((e as Error).message));
  return (
    <div className="wp-card" style={{ marginBottom: 14 }}>
      <div className="wp-head"><h2>Главная страница — блоки</h2>{onClose && <button className="btn ghost" onClick={onClose}>✕</button>}</div>
      <p className="muted" style={{ fontSize: 12, margin: "0 0 10px" }}>Набор блоков зависит от роли. Здесь можно скрыть ненужные и задать порядок — он учитывается при раскладке по колонкам («Сегодня» всегда слева сверху, «Главное сейчас» — в центре).</p>
      {msg && <div className="alert info">{msg}</div>}
      <div className="wp-setup">
        <div>
          <b style={{ fontSize: 13 }}>Мои блоки — порядок и видимость</b>
          <ul>{order.map((b) => { const locked = d.layout.required.includes(b); return (
            <li key={b}><label className="row" style={{ gap: 8, flex: 1 }}><input type="checkbox" checked={!hidden.includes(b)} disabled={locked} onChange={(e) => setHidden(e.target.checked ? hidden.filter((x) => x !== b) : [...hidden, b])} />{titles[b]}{locked && <span className="badge" style={{ fontSize: 10 }}>закреплён ЗГД</span>}</label>
              <span className="row" style={{ gap: 2 }}><button className="btn ghost" style={{ padding: "0 8px" }} onClick={() => move(b, -1)} aria-label="выше">↑</button><button className="btn ghost" style={{ padding: "0 8px" }} onClick={() => move(b, 1)} aria-label="ниже">↓</button></span></li>); })}</ul>
          <div className="row" style={{ gap: 8, marginTop: 8 }}><button className="btn" onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => { setOrder(d.layout.available.map((a) => a.code)); setHidden([]); }}>По умолчанию</button></div>
        </div>
        {d.layout.can_lock && (
          <div>
            <b style={{ fontSize: 13 }}>Обязательные блоки по ролям (ЗГД)</b>
            <label className="f" style={{ marginTop: 6 }}><span>Роль</span><select value={role} onChange={(e) => setRole(e.target.value)}>{Object.entries(d.layout.roles).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <ul>{(d.layout.role_blocks[role] || []).map((b) => (
              <li key={b}><label className="row" style={{ gap: 8 }}><input type="checkbox" checked={(req[role] || []).includes(b)} onChange={(e) => setReq({ ...req, [role]: e.target.checked ? [...(req[role] || []), b] : (req[role] || []).filter((x) => x !== b) })} />{titles[b]}</label></li>))}</ul>
            <button className="btn" onClick={saveRole}>Закрепить для роли</button>
            <p className="muted" style={{ fontSize: 12 }}>Закреплённые блоки сотрудники этой роли скрыть не смогут; порядок остаётся на их усмотрение.</p>
          </div>)}
      </div>
    </div>);
}


/** D-141: после обновления — одна строка «Обновление от …» со ссылкой на «Что изменилось»; закрывается крестиком или переходом. */
function NewsStrip({ me }: { me: Me }) {
  const [show, setShow] = useState(() => seenNews(me.id) < LATEST);
  if (!show) return null;
  const n = NEWS[0];
  return (
    <div className="news-strip" role="status">
      <span><b>Обновление от {new Date(n.date).toLocaleDateString("ru-RU", { day: "numeric", month: "long" })}:</b> {n.lead}</span>
      <Link to="/whats-new" onClick={() => markNewsSeen(me.id)}>Что изменилось →</Link>
      <button type="button" className="news-x" aria-label="Скрыть" onClick={() => { markNewsSeen(me.id); setShow(false); }}>✕</button>
    </div>
  );
}
