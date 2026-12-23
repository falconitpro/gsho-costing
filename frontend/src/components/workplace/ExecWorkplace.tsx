import ActionQueue from "./ActionQueue";
import { useWorkspaceView } from "../WorkspaceView";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, workplaceUrl } from "../../api";
import type { Me } from "../../types";
import SecurityModal from "../SecurityModal";
import AssignmentDialog, { type AsgPrefill } from "./AssignmentDialog";
import DirectionsDialog from "./DirectionsDialog";
import { Loading } from "../States";
import RecentActivity from "./RecentActivity";
import Ico, { type IcoName } from "../Ico";
import BandSlider from "./BandSlider";

// Рабочее место ЗГД, вид «Пульт» (D-153; v2 — D-154 по ТЗ «Berghaus CRM 2.0»).
// Данные — GET /api/workplace/executive. KPI: единица, период, время расчёта, качество данных, расшифровка тем же условием.
// Очередь вмешательства → «Поручить» / «Запросить пояснение» (поручения ЗГД, /assignments). Направления — руководитель из оргструктуры.
// Неизвестное — «нет данных» с причиной, не 0.

type Quality = "confirmed" | "partial" | "stale" | "unavailable" | "unverified";
type Kpi = { key: string; title: string; value: number | string | null; sub: string; url: string; tone: string; data_quality: Quality; quality_note: string; period: string; source: string;
  unit: string; currency: string; calculated_at: string; drilldown: { url: string; list: string | null }; extra: { label: string; value: number }[];
  method: string; reference: { amount: number; text: string; rates: { currency: string; rate: number; on: string }[] } | null };
type Prio = "critical" | "high" | "normal" | "info";
type Esc = { key: string; group: string; priority: Prio; title: string; reason: string; impact: { amount: number; currency: string; rub_ref?: string } | null; owner: string; owner_role: string; head: string; direction: string;
  object_type: string; object_number: string; next_action: string; url: string; due: string | null; days: number; source: string; react_by: string | null;
  assignment: { number: string; status: string; url: string } | null };
type Head = { id: string; name: string; position: string; deputy: { id: string; name: string; temporary: boolean; to: string | null } | null } | null;
type Dir = { key: string; title: string; head: Head; people: string[]; staff_count: number; tone: string; results: string[]; deviations: string[]; url: string; card_url: string; objects?: unknown[] };
type AsgItem = { id: string; number: string; title: string; assignee: string; executor: string; due_on: string; overdue: boolean; status: string; status_title: string; priority: string; priority_title: string };
type Asg = { open: number; overdue: number; today: number; review: number; items: AsgItem[]; url: string; create_url: string; source: string; office: { open: number; overdue: number; url: string } };
type Drill = { title: string; footer?: string; rows: { title: string; url: string; value: string | null; note: string }[] } | null;
type Deadline = { on: string; title: string; sub: string; type: string; who: string; url: string; urgency: "overdue" | "today" | "soon" | "later" };
type SigHist = { key: string; priority: Prio; title: string; object_type: string; object_number: string; direction: string; url: string; first_seen: string; resolved_at: string;
  hours: number; times: number; assignment: { id: string; number: string; status: string } | null };
type Exec = { meta: { generated_at: string; today: string; period: string; timezone: string; quality_titles: Record<Quality, string> }; kpis: Kpi[]; escalations: Esc[];
  directions: Dir[]; assignments: Asg; drill: Record<string, Drill>; can_assign: boolean; deadlines: Deadline[]; decisions?: Decision[] };
type Decision = { key: string; title: string; count: number; url: string; items: { title: string; sub: string; url: string }[] };
type Analytics = { period: string; deals: number; lost: number; conversion_method: string; conversion: { code: string; title: string; count: number; pct: number | null }[];
  service: { open: number; overdue: number; requests_new: number; machine_down: number; url: string; rows: { engineer: string; open: number; in_progress: number; overdue: number }[] };
  warranty?: { total: number; overdue: number; today: number; upcoming: number; undated: number; max_days_late: number; as_of: string };
  postpones?: { hot: { type: string; title: string; person: string; count: number; first_due: string | null; due: string | null; url: string }[]; hot_total: number;
    people: { person: string; month: number; items: number }[]; note: string } };
type Approval = { kind: string; title: string; sub: string; url: string; waiting_since: string | null; tone: string };
type Ev = { on: string; title: string; sub: string; tone: string; url: string };
type Data = {
  user: { name: string; first_name: string; role_title: string; greeting: string };
  date: { iso: string; text: string };
  approvals: Approval[]; upcoming: Ev[]; quick: { title: string; url: string }[];
  tails?: { key: string; title: string; value: number; url: string }[] | null;   // D-256: на пульте — «Закрыть хвосты» с качеством данных
  money: { curve: { week: string; label: string; in: number; out: number; net: number; cum: number | null }[]; min_cum: number | null; min_week: string; balance_status?: string; url?: string } | null;
  legal: Record<string, number> | null;
  executive: Exec;
};

const PRIO: Record<Prio, [string, string]> = { critical: ["Критично", "bad"], high: ["Высокий", "warn"], normal: ["Обычный", "info"], info: ["Информационно", "muted"] };
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit" });
const SIGN: Record<string, string> = { RUB: "₽", CNY: "¥", USD: "$", EUR: "€" };
const money = (v: number, ccy = "RUB") => {
  const s = SIGN[ccy] || ccy;
  if (Math.abs(v) >= 1e6) return `${(v / 1e6).toFixed(1).replace(".", ",")} млн ${s}`;
  if (Math.abs(v) >= 1e3) return `${Math.round(v / 1e3).toLocaleString("ru-RU")} тыс. ${s}`;
  return `${Math.round(v).toLocaleString("ru-RU")} ${s}`;
};
const ddmm = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;

export default function ExecWorkplace({ me, onClassic }: { me: Me; onClassic: () => void }) {
  const view = useWorkspaceView();
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState("");
  const [params, setParams] = useSearchParams();
  const rawTab = params.get("cockpit");
  const tab = rawTab === "ops" || rawTab === "analytics" ? rawTab : "overview";
  const setTab = (next: "overview" | "ops" | "analytics") => setParams(old => {
    const p = new URLSearchParams(old);
    if (next === "overview") p.delete("cockpit"); else p.set("cockpit",next);
    return p;
  });
  const [funnel, setFunnel] = useState<{ code: string; title: string; count: number }[] | null>(null);
  const [prio, setPrio] = useState<"" | Prio>("");
  const [drill, setDrill] = useState<Kpi | null>(null);
  const [asg, setAsg] = useState<AsgPrefill | null>(null);
  const [dirs, setDirs] = useState(false);
  const [hist, setHist] = useState<SigHist[] | null>(null);
  const [an, setAn] = useState<Analytics | null | false>(null);
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const load = (fresh = false) => api.get<Data>(workplaceUrl("/api/workplace/executive", fresh)).then(setD).catch((e: Error) => setErr(String(e?.message || e)));
  useEffect(() => { load(); }, [me.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (tab === "analytics" && funnel === null) api.get<{ funnel?: { code: string; title: string; count: number }[] }>("/api/workplace").then((r) => setFunnel(r.funnel || [])).catch(() => setFunnel([])); }, [tab, funnel]);
  useEffect(() => { if (tab === "analytics" && an === null) api.get<Analytics>("/api/workplace/executive/analytics").then(setAn).catch(() => setAn(false)); }, [tab, an]);
  useEffect(() => { if (tab === "ops" && hist === null) api.get<{ items: SigHist[] }>("/api/management/signals/history").then((r) => setHist(r.items)).catch(() => setHist([])); }, [tab, hist]);
  const esc = useMemo(() => (d?.executive.escalations || []).filter((e) => !prio || e.priority === prio), [d, prio]);
  if (err) return <div className="wp-exec"><div className="card"><b>Пульт не загрузился.</b> <span className="muted">{err}</span> <button className="btn ghost" onClick={onClassic}>Обычный вид</button></div></div>;
  if (!d) return <div className="wp-exec"><div className="wp-exec-kpis">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="wp-exec-kpi wp-exec-skel" />)}</div></div>;
  const x = d.executive;
  const qt = x.meta.quality_titles;
  const counts = { critical: 0, high: 0, normal: 0, info: 0 } as Record<Prio, number>;
  x.escalations.forEach((e) => { counts[e.priority] += 1; });
  const fromEsc = (e: Esc, kind: "task" | "explain"): AsgPrefill => ({
    kind, priority: e.priority === "info" ? "normal" : e.priority, source_url: e.url, source_key: e.key,
    source_title: e.object_number && e.title.includes(e.object_number) ? `${e.object_type}: ${e.title}` : `${e.object_type}${e.object_number ? ` ${e.object_number}` : ""}: ${e.title}`,
    expected_result: kind === "explain" ? "Письменно: причина, что сделано, новый срок устранения" : `Причина сигнала устранена: ${e.reason}`.slice(0, 500),
    title: kind === "explain" ? `Пояснить: ${e.reason}`.slice(0, 250) : `${e.next_action}: ${e.title}`.slice(0, 250) });

  const escRow = (e: Esc) => (
    <li key={e.key} className={`wp-exec-esc ${PRIO[e.priority][1]}`}>
      <span className={`wp-exec-prio ${PRIO[e.priority][1]}`}>{PRIO[e.priority][0]}</span>
      <div className="wp-exec-esc-main">
        <div className="wp-exec-esc-obj">{e.object_type}{e.object_number ? ` ${e.object_number}` : ""}{e.direction ? ` · ${e.direction}` : ""}</div>
        <Link to={e.url} className="wp-exec-esc-title">{e.title}</Link>
        <div className="muted">{e.reason}</div>
        <div className="wp-exec-esc-meta">
          <span>{e.impact ? <><b>{money(e.impact.amount, e.impact.currency)}</b>{e.impact.rub_ref ? <span className="muted"> ({e.impact.rub_ref})</span> : null}</> : <span className="muted">сумма не определена</span>}</span>
          <span>ответственный: {e.owner || "не назначен"}{e.owner_role && e.owner !== "вы" && !e.owner.includes("(") ? ` (${e.owner_role})` : ""}{e.head ? ` · руководитель: ${e.head}` : ""}</span>
          <span>дальше: {e.next_action}</span>
        </div>
        {e.assignment && <div className="wp-exec-esc-asg">поручение <Link to={e.assignment.url}>{e.assignment.number}</Link> · {e.assignment.status}</div>}
      </div>
      <div className="wp-exec-esc-act">
        <Link className="btn ghost" to={e.url}>Открыть</Link>
        {x.can_assign && !e.assignment && <button className="btn ghost" onClick={() => setAsg(fromEsc(e, "task"))}>Поручить</button>}
        {x.can_assign && !e.assignment && <button className="btn ghost" onClick={() => setAsg(fromEsc(e, "explain"))}>Запросить пояснение</button>}
      </div>
    </li>);

  // разные проблемы одного объекта (сделки) — одна группа: первая (самая важная) видна, остальные — по «ещё N» (DEV-07)
  const grouped = (list: Esc[]) => {
    const order: string[] = []; const by: Record<string, Esc[]> = {};
    list.forEach((e) => { const g = e.group || e.key; if (!by[g]) { by[g] = []; order.push(g); } by[g].push(e); });
    return order.map((g) => ({ g, items: by[g] }));
  };
  const groupRows = (list: Esc[], limit?: number) => grouped(list).slice(0, limit).map(({ g, items }) => (
    <li key={g} className="wp-exec-grp">
      <ul className="wp-exec-list">{escRow(items[0])}{opened[g] && items.slice(1).map(escRow)}</ul>
      {items.length > 1 && <button className="wp-exec-more" onClick={() => setOpened({ ...opened, [g]: !opened[g] })}>
        {opened[g] ? "свернуть" : `ещё ${items.length - 1} ${items.length - 1 === 1 ? "проблема" : "проблемы"} по ${items[0].object_type === "сделка" ? "этой сделке" : "этому объекту"}`}</button>}
    </li>));

  const header = (
    <header className="wp-exec-head">
      <div>
        <h1>{view.enabled ? "Пульт управления" : `${d.user.greeting}, ${d.user.first_name || d.user.name}`}</h1>
        <div className="muted">{d.user.role_title} · {d.date.text} · период показателей: {x.meta.period}{<> · <span className="wp-exec-upd">обновлено {hhmm(x.meta.generated_at)} МСК</span> · <button type="button" className="wp-exec-refresh" onClick={() => load(true)} title="Пересчитать показатели сейчас">обновить</button></>}</div>
      </div>
      <div className="wp-exec-head-act">
        <div className="wp-exec-switch" role="group" aria-label="Вид рабочего места">
          <button onClick={onClassic}>{view.enabled ? "Мои блоки" : "Обычный вид"}</button><button className="cur" aria-pressed="true">Пульт</button>
        </div>
        {x.can_assign && <button className="btn add" onClick={() => setAsg({})}>Создать поручение</button>}
      </div>
    </header>);
  // D-256: «Закрыть хвосты» и на пульте — качество данных первым (за него отвечает ЗГД)
  const tailsRow = d.tails && d.tails.some((t) => t.value > 0) ? (
    <div className="wp-tails" aria-label="Закрыть хвосты">
      <b>Закрыть хвосты:</b>
      {d.tails.filter((t) => t.value > 0).map((t) => <Link key={t.key} to={t.url} className={t.key === "data_quality" ? "wp-tails-dq" : undefined}><b>{t.value}</b> {t.title}</Link>)}
    </div>) : null;

  const quick = (
    <section className="wp-exec-quick" aria-label="Быстрые действия">
      {d.quick.map((q) => <Link key={q.url} className="wp-exec-qa" to={q.url}>{q.title}</Link>)}
    </section>);

  const tabs = (
    <nav className="wp-exec-tabs" aria-label="Разделы пульта">
      <button className={tab === "overview" ? "cur" : ""} onClick={() => setTab("overview")}>Обзор</button>
      <button className={tab === "ops" ? "cur" : ""} onClick={() => setTab("ops")}>Все проблемы{x.escalations.length ? ` · ${x.escalations.length}` : ""}</button>
      <Link to="/assignments">Поручения{x.assignments.overdue ? ` · ${x.assignments.overdue}` : ""}</Link>
      {<button className={tab === "analytics" ? "cur" : ""} onClick={() => setTab("analytics")}>Аналитика</button>}
    </nav>);

  const modals = (<>
    {drill && (() => { const dr = drill.drilldown.list ? x.drill[drill.drilldown.list] : null; return (
      <SecurityModal title={dr ? `${dr.title}: ${dr.rows.length}` : drill.title} onClose={() => setDrill(null)} width={680}>
        <div className="wp-exec-method">
          <b>Как считается.</b> {drill.method}
          <div className="muted">Источник: {drill.source}. Период: {drill.period}. Рассчитано в {hhmm(drill.calculated_at)} МСК.{drill.data_quality !== "confirmed" ? ` Качество: ${qt[drill.data_quality]}${drill.quality_note ? ` — ${drill.quality_note}` : ""}.` : ""}</div>
        </div>
        {dr && <ul className="wp-exec-drill">{dr.rows.map((r, i) => (
          <li key={i}><Link to={r.url}>{r.title}</Link><span>{r.value ?? <span className="muted">нет данных</span>}</span>{r.note && <small className="muted">{r.note}</small>}</li>))}
          {!dr.rows.length && <li className="muted">Список пуст.</li>}</ul>}
        {dr?.footer && <p className="muted wp-exec-note">Справочно: {dr.footer}. Курс — последний опубликованный ЦБ РФ не позже сегодняшней даты.</p>}
        <div className="asg-actions"><Link className="btn ghost" to={drill.url}>Открыть реестр →</Link></div>
      </SecurityModal>); })()}
    {asg && <AssignmentDialog prefill={asg} onClose={() => setAsg(null)} onDone={() => { setAsg(null); load(true); }} />}
    {dirs && <DirectionsDialog onClose={() => setDirs(false)} onSaved={() => { setDirs(false); load(true); }} />}
  </>);

  if (tab === "ops") {
    return (
      <div className="wp-exec">
        {header}{tailsRow}{quick}{tabs}
        <section className="card">
          <div className="wp-exec-h"><h2>Требует вмешательства</h2>
            <div className="wp-exec-chips">
              {([["", `все ${x.escalations.length}`], ["critical", `критично ${counts.critical}`], ["high", `высокий ${counts.high}`], ["normal", `обычный ${counts.normal}`], ["info", `информационно ${counts.info}`]] as const).map(([k, t]) => (
                <button key={k} className={prio === k ? "cur" : ""} onClick={() => setPrio(k)}>{t}</button>))}
            </div></div>
          {esc.length ? <ul className="wp-exec-list">{groupRows(esc)}</ul> : <p className="muted">Ничего не требует вмешательства.</p>}
          <p className="muted wp-exec-note">Порядок: приоритет → срок реакции → длительность просрочки. Один источник и правило — одна строка. Сигнал уходит из очереди, когда устранена причина в исходной карточке; поручение по сигналу видно в строке.</p>
        </section>
        <section className="card">
          <div className="wp-exec-h"><h2>Устранено за 30 дней {hist && hist.length > 0 && <span className="muted">{hist.length}</span>}</h2></div>
          {hist === null ? <Loading p /> : hist.length === 0 ? <p className="muted">Пока пусто: история ведётся с этого выпуска.</p> :
            <ul className="wp-exec-drill">{hist.map((h) => (
              <li key={h.key}><span><span className={`wp-exec-prio ${PRIO[h.priority]?.[1] || "info"}`}>{PRIO[h.priority]?.[0] || h.priority}</span> <Link to={h.url}>{h.object_number && h.title.includes(h.object_number) ? h.title : `${h.object_type}${h.object_number ? ` ${h.object_number}` : ""}: ${h.title}`}</Link></span>
                <span className="muted">{h.hours < 48 ? `${Math.max(1, Math.round(h.hours))} ч` : `${Math.round(h.hours / 24)} дн.`}</span>
                <small className="muted">появился {new Date(h.first_seen).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}, устранён {new Date(h.resolved_at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}{h.times > 1 ? ` · возникал ${h.times} раза` : ""}{h.assignment ? ` · поручение ${h.assignment.number}` : ""}</small></li>))}</ul>}
          <p className="muted wp-exec-note">Время устранения — с точностью до часа: журнал обновляется при открытии пульта и фоновым заданием.</p>
        </section>
        {modals}
      </div>);
  }

  const a = x.assignments;
  const mx = Math.max(1, ...(d.money?.curve || []).map((c) => Math.max(c.in, c.out)));

  // ---- D-222: новый вид пульта (согласован владельцем 29.11: «Командный пункт» + аналитика + живая лента) ----
      const initials = (who: string) => who.replace(/\(.*\)/, "").trim().split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "—";
    const icoOf = (e: Esc): IcoName => (e.impact ? "money" : /поручен/i.test(e.object_type) ? "assign" : /договор|претенз/i.test(e.object_type) ? "doc" : e.days > 0 ? "clock" : "alert");
    const groups = grouped(x.escalations);
    const appr = d.approvals[0];
    const waited = (iso: string | null) => (iso ? Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 86400000)) : 0);
    const bandEsc = groups.slice(0, appr ? 9 : 10).map((g) => g.items[0]);   // D-311: лента листается — до 10 карточек вместо 3
    const restGroups = groups.slice(bandEsc.length, bandEsc.length + 5);
    const more = x.escalations.length - bandEsc.length;
    const bandHead = (<><h2>Решить сегодня</h2><span>самое срочное</span>
      {more > 0 && <button type="button" className="wpx-band-more" onClick={() => setTab("ops")}>ещё {more} в «Все проблемы» →</button>}</>);
    const band = (
      <section className="wpx-band" aria-label="Решить сегодня">
        {!appr && !bandEsc.length ? <><div className="wpx-band-h">{bandHead}</div><p className="wpx-band-empty">Срочных решений нет.</p></> :
        <BandSlider label="Решить сегодня: карточки" head={bandHead}>
          {appr && (
            <article className="wpx-dec">
              <div className="wpx-dec-top"><span className="wpx-dec-ico warn"><Ico name="approve" size={20} /></span>
                <div><div className="wpx-dec-kind warn">Виза{appr.waiting_since ? ` · ждёт ${waited(appr.waiting_since)} дн.` : ""}</div><div className="wpx-dec-title">{appr.title}</div></div></div>
              <div className="wpx-dec-sub">{appr.sub}</div>
              <div className="wpx-dec-act"><Link className="wpx-btn primary" to={appr.url}><Ico name="approve" size={16} />Открыть на визу</Link>
                {d.approvals.length > 1 && <span className="wpx-dec-note">и ещё {d.approvals.length - 1}</span>}</div>
            </article>)}
          {bandEsc.map((e) => (
            <article key={e.key} className="wpx-dec">
              <div className="wpx-dec-top"><span className={`wpx-dec-ico ${PRIO[e.priority][1]}`}><Ico name={icoOf(e)} size={20} /></span>
                <div><div className={`wpx-dec-kind ${PRIO[e.priority][1]}`}>{PRIO[e.priority][0]}{e.days > 0 ? ` · просрочено ${e.days} дн.` : ""}</div><div className="wpx-dec-title">{e.title}</div></div></div>
              <div className="wpx-dec-sub">{e.object_number ? `${e.object_number} · ` : ""}{e.impact ? `${money(e.impact.amount, e.impact.currency)}${e.impact.rub_ref ? ` (${e.impact.rub_ref.replace(/ по курсу.*$/, "")})` : ""} · ` : ""}{e.owner || "ответственный не назначен"}</div>
              <div className="wpx-dec-act">
                {x.can_assign && !e.assignment ? <button className="wpx-btn light" onClick={() => setAsg(fromEsc(e, "task"))}><Ico name="send" size={16} />Поручить</button>
                  : e.assignment ? <Link className="wpx-btn light" to={e.assignment.url}><Ico name="assign" size={16} />{e.assignment.number}</Link> : null}
                <Link className="wpx-btn ghost" to={e.url}><Ico name="open" size={16} />Открыть</Link></div>
            </article>))}
        </BandSlider>}
      </section>);
    const overviewKeys = ["revenue_plan", "active", "risk", "receivable", "exec", "won"];
    const indicators = view.enabled && tab === "overview"
      ? overviewKeys.flatMap(key => x.kpis.filter(k => k.key === key)).slice(0, 4)
      : x.kpis;
    const kpiTiles = (
      <section className="wpx-kpis" aria-label="Показатели компании">
        {indicators.map((k) => {
          const empty = k.value === null || k.value === undefined;
          return (
            <button key={k.key} type="button" onClick={() => setDrill(k)} className={`wpx-kpi ${k.tone}`} title={`${k.method}\nИсточник: ${k.source}`} aria-label={`${k.title}: открыть расшифровку`}>
              <small>{view.enabled && <Ico name={k.key === "risk" ? "alert" : k.key === "active" ? "deals" : k.key === "receivable" ? "clock" : "finance"} size={16} />}{k.title}</small>
              <b>{empty ? "нет данных" : k.value}{!empty && k.unit && k.unit !== "%" ? <em> {k.unit}</em> : null}</b>
              <span>{k.sub}</span>
              {k.data_quality !== "confirmed" && <i className={`wp-exec-q ${k.data_quality}`}>{qt[k.data_quality]}</i>}
              <span className="wpx-kpi-foot wp-exec-kpi-foot">{k.period} · {hhmm(k.calculated_at)} МСК</span>
            </button>);
        })}
      </section>);
    const segs: [number, string, string][] = [[a.overdue, "bad", "просрочено"], [Math.max(0, a.open - a.overdue - a.today), "info", "в работе"], [a.today, "warn", "срок сегодня"], [a.review, "ok", "на проверке"]];
    const segTotal = segs.reduce((n, [v]) => n + v, 0);
    const asgCard = (
      <div className="card wpx-asg">
        <div className="wp-exec-h"><h2>Поручения</h2><Link to={a.url + "?scope=control"}>на контроле →</Link></div>
        <div className="wpx-asg-total"><b>{a.open}</b> открыто</div>
        {segTotal > 0 && (() => { let x0 = 0; const parts = segs.filter(([v]) => v > 0); return (
          <svg className="wpx-seg" viewBox="0 0 100 6" preserveAspectRatio="none" role="img" aria-label={segs.map(([v, , t]) => `${t}: ${v}`).join(", ")}>
            {parts.map(([v, c, t], i) => { const w = 100 * v / segTotal; const el = <rect key={t} className={c} x={x0} y="0" width={Math.max(w - (i < parts.length - 1 ? 0.8 : 0), 0.5)} height="6" rx="1.2" />; x0 += w; return el; })}
          </svg>); })()}
        <div className="wpx-asg-nums">{[segs[1], segs[0], segs[2], segs[3]].map(([v, c, t]) => <Link key={t} to={`/assignments?scope=all&status=${({ "просрочено": "overdue", "в работе": "inwork", "срок сегодня": "today", "на проверке": "review" } as Record<string, string>)[t]}`} className={v ? c : ""}><b>{v}</b><small>{t}</small></Link>)}</div>
        <ul className="wp-exec-mini" aria-label="Последние поручения" tabIndex={a.items.length ? 0 : undefined}>{a.items.slice(0, 3).map((i) => (
          <li key={i.id}><Link to={`/assignments?open=${i.id}`}>{i.title}</Link><span className={i.overdue ? "bad" : "muted"}>{i.number} · {i.executor || i.assignee} · до {ddmm(i.due_on)}</span></li>))}</ul>
      </div>);
    const decs = (x.decisions || []).filter((g) => g.count > 0);
    const decTotal = decs.reduce((n, g) => n + g.count, 0);
    const decisionsCard = (
      <div className="card wpx-mydec">
        <div className="wp-exec-h"><h2>Мои решения {decTotal > 0 && <span className="wp-exec-count">{decTotal}</span>}</h2></div>
        <div className="bh-decisions-body" role={view.enabled ? "region" : undefined} aria-label={view.enabled ? "Ожидающие решения" : undefined} tabIndex={view.enabled ? 0 : undefined}>
        {!decs.length ? <p className={view.enabled ? "bh-empty" : "muted"}>{view.enabled && <Ico name="approve" size={22} />}Вашего решения ничего не ждёт.</p> :
          <ul className="wpx-mydec-list">{decs.map((g) => (
            <li key={g.key}><Link to={g.url}><b>{g.count}</b><span>{g.title}</span></Link>
              {g.items[0] && <Link className="muted wpx-mydec-first" to={g.items[0].url}>{g.items[0].title}{g.items[0].sub ? ` · ${g.items[0].sub}` : ""}</Link>}</li>))}</ul>}
        </div>
      </div>);
    const dirStrip = x.directions.length ? (
      <section className="wpx-dirstrip" aria-label="Контроль направлений">
        <h2>Контроль направлений</h2>
        <div className="wpx-dirstrip-row">{x.directions.map((r) => (
          <Link key={r.key} to={r.card_url} className={`wpx-dirchip ${r.tone || "ok"}`} title={[...r.results, ...r.deviations].join(" · ") || "отклонений нет"}>
            <i aria-hidden="true" /><b>{r.title}</b><small>{r.tone === "ok" || !r.tone ? "в норме" : r.objects?.length ? `отклонений: ${r.objects.length}` : "есть отклонения"}</small></Link>))}</div>
      </section>) : null;
    const cmax = Math.max(1, ...(an ? an.conversion.map((c) => c.count) : [1]));
    const convCard = (
      <div className="card wpx-conv">
        <div className="wp-exec-h"><h2>Конверсия по этапам</h2><span className="muted">{an ? `ГШО · ${an.period}` : "12 месяцев"}</span></div>
        {an === null ? <Loading p /> : an === false ? <p className="muted">Не удалось загрузить.</p> : !an.deals ? <p className="muted">Сделок за 12 месяцев нет.</p> : <>
          <ul className="wpx-fbars">{an.conversion.map((c) => (
            <li key={c.code}><span>{c.title}</span><svg viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true"><rect className="track" x="0" y="0" width="100" height="10" rx="2" /><rect className={c.code === "won" ? "ok" : "bar"} x="0" y="0" width={Math.max(2, 100 * c.count / cmax)} height="10" rx="2" /></svg>
              <em>{c.count}{c.pct !== null ? <small> · {c.pct} %</small> : null}</em></li>))}</ul>
          <p className="muted wp-exec-note">{an.conversion_method}{an.lost ? ` Проиграно или отменено: ${an.lost}.` : ""}</p></>}
      </div>);
    const svcCard = (
      <div className="card wpx-svc">
        <div className="wp-exec-h"><h2>Нагрузка сервиса</h2>{an && <Link to={an.service.url}>сервис →</Link>}</div>
        {an === null ? <Loading p /> : an === false ? <p className="muted">Не удалось загрузить.</p> : <>
          <div className="wpx-asg-nums">
            <Link to="/service" className={an.service.open ? "info" : ""}><b>{an.service.open}</b><small>нарядов открыто</small></Link>
            <Link to="/service" className={an.service.overdue ? "bad" : ""}><b>{an.service.overdue}</b><small>план просрочен</small></Link>
            <Link to="/service" className={an.service.requests_new ? "warn" : ""}><b>{an.service.requests_new}</b><small>новых обращений</small></Link>
            <Link to="/service" className={an.service.machine_down ? "bad" : ""}><b>{an.service.machine_down}</b><small>машина стоит</small></Link>
          </div>
          {an.service.rows.length ? <ul className="wp-exec-mini">{an.service.rows.map((r) => (
            <li key={r.engineer}><span>{r.engineer}</span><span className={r.overdue ? "bad" : "muted"}>{r.open} откр. · в работе {r.in_progress}{r.overdue ? ` · просрочено ${r.overdue}` : ""}</span></li>))}</ul>
            : <p className="muted">Открытых нарядов нет.</p>}</>}
      </div>);
    const warranty = an ? an.warranty : undefined;
    const warrantyCard = (
      <div className="card wpx-svc">
        <div className="wp-exec-h"><h2>Претензии к заводам</h2><Link to="/supply?tab=claims">Гарантия →</Link></div>
        {an === null ? <Loading p /> : !warranty ? <p className="muted">Нет данных о сроках ответа.</p> : <>
          <p>Ожидают ответа — <b>{warranty.total}</b> · на {warranty.as_of.split("-").reverse().join(".")} по Москве</p>
          <div className="wpx-asg-nums">
            <Link to="/supply?tab=claims&answer=overdue" className={warranty.overdue ? "bad" : ""}><b>{warranty.overdue}</b><small>просрочено</small></Link>
            <Link to="/supply?tab=claims&answer=today" className={warranty.today ? "warn" : ""}><b>{warranty.today}</b><small>срок сегодня</small></Link>
            <Link to="/supply?tab=claims&answer=upcoming"><b>{warranty.upcoming}</b><small>срок впереди</small></Link>
            <Link to="/supply?tab=claims&answer=undated" className={warranty.undated ? "warn" : ""}><b>{warranty.undated}</b><small>без срока</small></Link>
          </div>
          {warranty.max_days_late > 0 && <p className="wp-exec-note">Наибольшая просрочка — {warranty.max_days_late} дн.</p>}
        </>}
      </div>);
    const pp = an ? an.postpones : undefined;
    const postCard = (   // D-301: переносы сроков — поручения и задачи, которые видит ЗГД
      <div className="card wpx-post">
        <div className="wp-exec-h"><h2>Переносы сроков</h2>{pp && pp.hot_total > 0 && <span className="muted">часто переносимых: {pp.hot_total}</span>}</div>
        {an === null ? <Loading p /> : !pp ? <p className="muted">Не удалось загрузить.</p> : !pp.hot.length && !pp.people.length ? <p className="muted">Переносов нет.</p> : <>
          {pp.hot.length > 0 && <ul className="wp-exec-mini">{pp.hot.map((h) => (
            <li key={h.url}><Link to={h.url}>{h.title}</Link><span className="muted">{h.type.toLowerCase()} · {h.person} · ×{h.count}{h.first_due ? ` · был срок ${h.first_due.slice(8, 10)}.${h.first_due.slice(5, 7)}` : ""}</span></li>))}</ul>}
          {pp.people.length > 0 && <><h3 className="wpx-post-h">По сотрудникам</h3><ul className="wp-exec-mini">{pp.people.map((r) => (
            <li key={r.person}><span>{r.person}</span><span className="muted">за 30 дней: {r.month} · часто переносимых: {r.items}</span></li>))}</ul></>}
          <p className="muted wp-exec-note">{pp.note}</p></>}
      </div>);
    const queue = (
      <section className="card wpx-queue wp-exec-queue">
        <div className="wp-exec-h"><h2>Требует моего вмешательства {x.escalations.length > 0 && <span className="wp-exec-count">{x.escalations.length}</span>}</h2>
          <button className="btn ghost" onClick={() => setTab("ops")}>все проблемы →</button></div>
        {!restGroups.length ? <p className="muted">{x.escalations.length ? "Остальное — в «Решить сегодня» выше." : "Ничего не требует вмешательства."}</p> :
          <ul className="wpx-rows">{restGroups.map(({ g, items }) => { const e = items[0]; return (
            <li key={g}>
              <span className={`wpx-row-ico ${PRIO[e.priority][1]}`}><Ico name={icoOf(e)} size={18} /></span>
              <div className="wpx-row-main"><Link to={e.url}>{e.title}</Link><span className="muted">{e.reason}{items.length > 1 ? ` · ещё ${items.length - 1}` : ""}</span></div>
              <span className="wpx-ava" title={e.owner}>{initials(e.owner)}</span>
              {x.can_assign && !e.assignment ? <button className="wpx-btn outline" onClick={() => setAsg(fromEsc(e, "task"))}><Ico name="send" size={16} />Поручить</button>
                : e.assignment ? <Link className="wpx-btn outline" to={e.assignment.url}>{e.assignment.number}</Link> : <Link className="wpx-btn outline" to={e.url}>Открыть</Link>}
            </li>); })}</ul>}
      </section>);
    const curve = d.money?.curve || [];
    const sIn = curve.reduce((n, c) => n + c.in, 0); const sOut = curve.reduce((n, c) => n + c.out, 0);
    const moneyChart = (
      <div className="card wpx-money">
        <div className="wp-exec-h"><h2>Денежный поток</h2><span className="muted">по неделям</span>{d.money?.url && <Link to={d.money.url}>финансы →</Link>}</div>
        {!d.money ? <p className="muted">Нет доступа к финансам.</p> : !curve.some((c) => c.in || c.out) ? <p className="muted">Поступлений и платежей за 8 недель в «Финансах» нет.</p> : <>
          <svg className="wpx-cash" viewBox={`0 0 ${curve.length * 64} 190`} role="img" aria-label="Поступления вверх и платежи вниз по неделям, рубли">
            <line x1="0" x2={curve.length * 64} y1="96" y2="96" className="wpx-cash-zero" />
            {curve.map((c, i) => { const hi = 82 * c.in / mx; const ho = 64 * c.out / mx; return (
              <g key={c.week}><title>{`${c.label}: поступления ${money(c.in)}, платежи ${money(c.out)}`}</title>
                {c.in > 0 && <rect className="in" x={i * 64 + 18} y={95 - Math.max(hi, 2)} width="28" height={Math.max(hi, 2)} rx="5" />}
                {c.out > 0 && <rect className="out" x={i * 64 + 18} y="97" width="28" height={Math.max(ho, 2)} rx="5" />}
                <text x={i * 64 + 32} y="184" textAnchor="middle">{c.label}</text></g>); })}
            <text x={curve.length * 64 - 96} y="12" textAnchor="end" className="wpx-cash-in">поступления ↑</text>
            <text x={curve.length * 64 - 4} y="12" textAnchor="end" className="wpx-cash-out">платежи ↓</text>
          </svg>
          <p className="wp-exec-note">За 8 недель: поступления {money(sIn)}, платежи {money(sOut)}. {d.money.balance_status === "confirmed" && d.money.min_cum !== null ? `Минимум прогнозного остатка ${money(d.money.min_cum)} — ${d.money.min_week}.` : "Остаток на счетах не подтверждён — прогноз остатка не показывается."}</p>
        </>}
      </div>);
    const fmax = Math.max(1, ...(funnel || []).map((f) => f.count));
    const funnelCard = (
      <div className="card wpx-funnel">
        <div className="wp-exec-h"><h2>Воронка сделок</h2><span className="muted">сделок на этапе сейчас</span><Link to="/board">доска →</Link></div>
        {funnel === null ? <Loading p /> : !funnel.length ? <p className="muted">Нет данных воронки.</p> :
          <ul className="wpx-fbars">{funnel.map((f) => (
            <li key={f.code}><span>{f.title}</span><svg viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true"><rect className="track" x="0" y="0" width="100" height="10" rx="2" /><rect className={f.code === "won" ? "ok" : "bar"} x="0" y="0" width={Math.max(2, 100 * f.count / fmax)} height="10" rx="2" /></svg><em>{f.count}</em></li>))}</ul>}
      </div>);
    const tail = (<>
      <div className="card">
        <div className="wp-exec-h"><h2>Согласования</h2><span className="muted">{d.approvals.length}</span></div>
        <ul className="wp-exec-mini">{d.approvals.slice(0, 4).map((p) => <li key={p.url + p.title}><Link to={p.url}>{p.title}</Link><span className="muted">{p.sub}</span></li>)}
          {!d.approvals.length && <li className="muted">Решений не ждёт.</li>}</ul>
      </div>
      <div className="card">
        <div className="wp-exec-h"><h2>Юридический блок</h2><Link to="/legal">реестр →</Link></div>
        {d.legal ? <ul className="wp-exec-mini">
          <li><Link to="/legal?tab=contracts&flag=no_scan">Без скана</Link><b>{d.legal.contracts_no_scan}</b></li>
          <li><Link to="/legal?tab=contracts">На проверке и подписи</Link><b>{(d.legal.contracts_review || 0) + (d.legal.contracts_signing || 0)}</b></li>
          <li><Link to="/legal?tab=contracts&flag=expiring">Истекают в 30 дней</Link><b>{d.legal.contracts_expiring}</b></li>
          <li><Link to="/legal?tab=claims">Претензии: открыто / срок истёк</Link><b>{d.legal.claims_open ?? 0} / {d.legal.claims_answer_overdue ?? 0}</b></li>
        </ul> : <p className="muted">Нет доступа.</p>}
      </div>
      <div className="card">
        <div className="wp-exec-h"><h2>Ближайшие сроки</h2><span className="muted">14 дней</span></div>
        <ul className="wp-exec-mini">{x.deadlines.slice(0, 5).map((e) => (
          <li key={e.url + e.on + e.title} className={`wp-exec-dl ${e.urgency}`}><Link to={e.url}>{e.title}</Link>
            <span><b className="wp-exec-dl-on">{e.urgency === "overdue" ? `просрочено с ${ddmm(e.on)}` : e.urgency === "today" ? "сегодня" : ddmm(e.on)}</b> · {e.type}{e.who ? ` · ${e.who}` : ""}</span></li>))}
          {!x.deadlines.length && <li className="muted">В ближайшие 14 дней сроков нет.</li>}</ul>
      </div></>);
    const overview = (
      <div className="bh-overview">
        {kpiTiles}
        {/* Одна сетка, парные ряды. Наполнение одной карточки не сдвигает только её колонку. */}
        <section className="bh-exec-grid" aria-label="Управленческий обзор">
          <section className="card bh-queue">
            <div className="bh-title"><h2>Что требует внимания</h2>
              <button type="button" onClick={() => { setPrio(""); setTab("ops"); }}>Все проблемы · {x.escalations.length} →</button>
            </div>
            <div className="bh-panel-scroll" role="region" aria-label="Список проблем" tabIndex={0}>
              {groups.length === 0 && <p className="bh-empty"><Ico name="approve" size={22} />Нет открытых проблем.</p>}
              {groups.slice(0, 5).map(({ g, items }) => {
                const e = items[0];
                return <div key={g} className="bh-line">
                  <span className={`bh-prio ${PRIO[e.priority][1]}`}>{PRIO[e.priority][0]}</span>
                  <Link to={e.url}><strong>{e.title}</strong>
                    <span>{e.reason}{items.length > 1 && ` · ещё ${items.length - 1}`}</span>
                    <span>{[e.owner || e.head, e.react_by ? "до " + ddmm(e.react_by) : "", e.next_action].filter(Boolean).join(" · ")}</span>
                  </Link>
                  {e.assignment ? <Link className="bh-act" to={e.assignment.url}>{e.assignment.number}</Link>
                    : x.can_assign ? <button className="bh-act" onClick={() => setAsg(fromEsc(e, "task"))}>Поручить</button>
                    : <Link className="bh-act" to={e.url}>Открыть</Link>}
                </div>;
              })}
            </div>
          </section>
          <ActionQueue key={me.id} meId={me.id} heading="Мои действия" />
          {decisionsCard}
          {asgCard}
          <section className="card bh-brief">
            <div className="bh-title"><h2>Сводка дня</h2><span className="muted">{hhmm(x.meta.generated_at)} МСК</span></div>
            <div className="bh-brief-body">
              <button onClick={() => { setPrio("critical"); setTab("ops"); }}><span>Критические проблемы</span><strong className={counts.critical ? "bad" : ""}>{counts.critical}</strong></button>
              <Link to="/assignments?scope=all&status=overdue"><span>Просроченные поручения</span><strong className={a.overdue ? "bad" : ""}>{a.overdue}</strong></Link>
              <Link to="/assignments?scope=all&status=today"><span>Поручения на сегодня</span><strong className={a.today ? "warn" : ""}>{a.today}</strong></Link>
            </div>
            {view.openAssistant && <div className="bh-panel-footer"><button className="btn ghost" type="button" onClick={view.openAssistant}>Открыть ИИ-помощника</button></div>}
          </section>
          <section className="card bh-deadlines">
            <div className="bh-title"><h2>Ближайшие сроки</h2><span className="muted">14 дней</span></div>
            <div className="bh-deadline-list bh-panel-scroll" role="region" aria-label="Список ближайших сроков" tabIndex={0}>
              {x.deadlines.slice(0, 5).map((e) => <Link key={e.url + e.on + e.title} to={e.url}>
                <span><strong>{e.title}</strong>{(e.type || e.who) && <small>{[e.type, e.who].filter(Boolean).join(" · ")}</small>}</span>
                <b className={e.urgency === "overdue" ? "bad" : e.urgency === "today" ? "warn" : ""}>{e.urgency === "today" ? "Сегодня" : e.urgency === "overdue" ? `Просрочено · ${ddmm(e.on)}` : ddmm(e.on)}</b>
              </Link>)}
              {!x.deadlines.length && <p className="bh-empty"><Ico name="clock" size={22} />На ближайшие две недели сроков нет.</p>}
            </div>
            <div className="bh-panel-footer"><button type="button" className="btn ghost" onClick={() => setTab("analytics")}>Перейти к аналитике →</button></div>
          </section>
          <section className="card bh-dept-panel">
            <div className="bh-title"><h2>Контроль подразделений</h2>
              {x.can_assign && <button onClick={() => setDirs(true)}>Руководители</button>}
            </div>
            {x.directions.length ? <div className="bh-dept-grid">{x.directions.map(r => <Link key={r.key} to={r.card_url} className={`bh-dept-tile ${r.tone || "ok"}`} title={[...r.results, ...r.deviations].join(" · ")}>
              <strong>{r.title}</strong><span><i aria-hidden="true" />{r.tone === "ok" || !r.tone ? "В норме" : r.objects?.length ? "Отклонений " + r.objects.length : "Проверить"}</span>
            </Link>)}</div> : <p className="muted">Направления не настроены.</p>}
          </section>
        </section>
        {tailsRow}
      </div>);

    if (tab === "analytics") return (
      <div className="wp-exec wpx">
        {header}{tabs}{kpiTiles}
        <section className="wpx-grid2">{funnelCard}{moneyChart}</section>
        <section className="wpx-grid2">{convCard}{svcCard}</section>
        <section className="wpx-grid2">{postCard}{warrantyCard}</section>
        <section className="card">
          <div className="wp-exec-h"><h2>Направления</h2>{x.can_assign && <button className="btn ghost" onClick={() => setDirs(true)}>Руководители</button>}</div>
          <ul className="wpx-dirs">{x.directions.map((r) => (
            <li key={r.key} className={r.tone}><span className="wpx-ava lg" title={r.head?.name || "не назначен"}>{r.head ? initials(r.head.name) : "—"}</span>
              <div><Link to={r.card_url}><b>{r.title}</b></Link> <span className="muted">· {r.head ? r.head.name : "руководитель не назначен"}</span>
                <div className="muted">{[...r.results, ...r.deviations].slice(0, 2).join(" · ") || "отклонений нет"}</div></div></li>))}</ul>
        </section>
        <section className="wpx-grid3">{tail}</section>
        {modals}
      </div>);
    return (
      <div className={view.enabled ? "wp-exec wpx bh-exec-overview" : "wp-exec wpx"}>
        {header}{!view.enabled && tailsRow}{tabs}
        {view.enabled ? overview : <>{band}{kpiTiles}{dirStrip}
        <section className="wpx-grid2 wpx-classic-overview" aria-label="Управленческий обзор">{queue}{decisionsCard}{asgCard}
          <button type="button" className="card wpx-to-an" onClick={() => setTab("analytics")}><Ico name="summary" size={22} /><span><b>Воронка, конверсия, деньги, сервис</b><small>вкладка «Аналитика»</small></span><span aria-hidden="true">→</span></button></section>
        </>}
        <RecentActivity live />
        {modals}
      </div>);
}
