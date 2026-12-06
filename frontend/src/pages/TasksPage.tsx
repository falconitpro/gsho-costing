import { Crumbs } from "../components/Levels";
import { useEffect, useState } from "react";
import { blockTitle } from "../labels";
import { Link } from "react-router-dom";
import { api, fmtDate } from "../api";
import { STATUS_TITLES, type Task } from "../types";
import { askConfirm, askPrompt } from "../components/Dialogs";
import { MeContext } from "../App";
import { Empty } from "../components/States";
import { useQueryParam } from "../components/Levels";
import WorkTasks from "../components/WorkTasks";

const PAGE = 50;   // D-248: длинные списки — порциями, «Показать ещё»

// Мои задачи: карточками (по умолчанию) или таблицей. Карточки сгруппированы по сроку: просрочено · сегодня · неделя · позже.

type View = "cards" | "table";
const load = <T,>(k: string, d: T): T => { try { return (JSON.parse(localStorage.getItem(k) || "") as T) ?? d; } catch { return d; } };
const save = (k: string, v: unknown) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* нет хранилища */ } };

const GROUPS: { key: string; title: string; test: (t: Task) => boolean }[] = [
  { key: "late", title: "Просрочено", test: (t) => (t.days_left ?? 0) < 0 },
  { key: "today", title: "Сегодня", test: (t) => (t.days_left ?? 0) === 0 },
  { key: "week", title: "На этой неделе", test: (t) => (t.days_left ?? 0) > 0 && (t.days_left ?? 0) <= 7 },
  { key: "later", title: "Позже", test: (t) => (t.days_left ?? 0) > 7 },
];

function DealTasks() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [view, setViewState] = useState<View>(() => load<View>("gsho.tasksView", "cards"));
  const setView = (v: View) => { setViewState(v); save("gsho.tasksView", v); };
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState("");
  const [ok, setOk] = useState(false);
  const reload = () => api.get<Task[]>("/api/tasks/my").then(setTasks).catch((e) => setMsg((e as Error).message));
  useEffect(() => { reload(); }, []);
  const [lim, setLim] = useState<Record<string, number>>({});
  const limOf = (k: string) => lim[k] || PAGE;
  const more = (k: string, n: number) => n > limOf(k) && (
    <div className="tk-more"><button className="btn ghost" onClick={() => setLim({ ...lim, [k]: limOf(k) + PAGE })}>Показать ещё {Math.min(PAGE, n - limOf(k))} из {n - limOf(k)}</button></div>);
  // D-248: ЗГД и администратор — разовая чистка задач, оставшихся от прежних этапов сделки
  const boss = (MeContext.current?.roles || []).some((r) => ["gd", "admin"].includes(r.code));
  const [stale, setStale] = useState<{ total: number; by_block: Record<string, number> } | null>(null);
  useEffect(() => { if (boss) api.get<{ total: number; by_block: Record<string, number> }>("/api/tasks/stale").then(setStale).catch(() => setStale(null)); }, [boss]);
  async function cleanStale() {
    if (!stale || !(await askConfirm(`Закрыть ${stale.total} задач прежних этапов? Сделки уже ушли с этих статусов (КП отправлено, сделка проиграна, визы сброшены и т. п.). В журнале каждой сделки останется запись.`))) return;
    try { const r = await api.post<{ closed: number }>("/api/tasks/stale/close", {}); setMsg(`Закрыто задач прежних этапов: ${r.closed}`); setOk(true); setStale(null); reload(); }
    catch (e) { setMsg((e as Error).message); setOk(false); }
  }
  const shown = tasks.filter((t) => !q || [t.deal_number, t.client_name, t.title, t.equipment].some((x) => (x || "").toLowerCase().includes(q.toLowerCase())));
  async function done(t: Task) {
    const c = (await askPrompt(`Закрыть задачу «${t.title}»? Комментарий (необязательно):`, ""));
    if (c === null) return;
    try { await api.post(`/api/tasks/${t.id}/done`, { comment: c }); setMsg(`Задача закрыта: ${t.title}`); setOk(true); reload(); } catch (e) { setMsg((e as Error).message); setOk(false); }
  }
  const dueText = (t: Task) => {
    const n = t.days_left ?? 0;
    return n < 0 ? `просрочено ${-n} дн.` : n === 0 ? "сегодня" : n === 1 ? "завтра" : `через ${n} дн.`;
  };
  const href = (t: Task) => t.url || `/deals/${t.deal_id}?tab=${t.tab || "main"}`;   // уточнение «Финансов» — свой адрес (D-141)
  // новый вид: срок → задача → что сделать → объект → контекст; «Открыть» и «Выполнено» — вторичные кнопки, красным только просрочка
  const nvCard = (t: Task) => {
    const n = t.days_left ?? 0;
    return (
      <article key={t.id} className={"tk-card" + (n < 0 ? " late" : n === 0 ? " today" : "")}>
        <div className="tk-top"><Link to={href(t)} className="tk-num">{t.deal_number}</Link><span className="tk-due">{fmtDate(t.due)} · <b>{dueText(t)}</b></span></div>
        <div className="tk-title">{t.title}</div>
        {t.hint && <div className="tk-hint">Что сделать: {t.hint}</div>}
        <div className="tk-ctx"><b>{t.client_name}</b>{t.site && <> · {t.site}</>}{t.equipment && <div className="tk-eq">{t.equipment}</div>}</div>
        <div className="tk-foot">
          <span className="tk-tags"><span className="badge">{blockTitle(t.block)}</span>{t.deal_status && <span className="badge">{STATUS_TITLES[t.deal_status] || t.deal_status}</span>}</span>
          <span className="tk-acts"><Link to={href(t)} className="btn ghost">Открыть</Link>
            {t.can_close && <button className="btn ghost" onClick={() => done(t)} title="задача сделана вне системы">✓ Выполнено</button>}</span>
        </div>
      </article>);
  };
  const card = (t: Task) => {
    return nvCard(t);
  };
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Задачи", to: "/tasks" }, { label: "По сделкам" }]} />
      <TasksTabs cur="deals" />
      <div className="row tk-head" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
        <h1 style={{ margin: 0 }}>Мои задачи <span className="muted" style={{ fontSize: 16, fontWeight: 400 }}>{tasks.length}{tasks.some((t) => (t.days_left ?? 0) < 0) && <> · <span style={{ color: "var(--bad)" }}>просрочено {tasks.filter((t) => (t.days_left ?? 0) < 0).length}</span></>}</span></h1>
        <div className="row" style={{ gap: 8 }}>
          <input className="tk-search" placeholder="🔍 сделка, клиент, задача" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 240 }} aria-label="Поиск задач" />
          <div className="tabs" style={{ margin: 0 }}>
            <button className={view === "cards" ? "active" : ""} onClick={() => setView("cards")}>Карточки</button>
            <button className={view === "table" ? "active" : ""} onClick={() => setView("table")}>Таблица</button>
          </div>
        </div>
      </div>
      {msg && <div className={`alert ${ok ? "ok" : "info"}`} role="status">{msg}</div>}
      {stale && stale.total > 0 && (
        <div className="alert info tk-stale" role="status">
          В системе {stale.total} открытых задач, которые остались от прежних этапов сделок ({Object.entries(stale.by_block).map(([b, n]) => `${blockTitle(b)} — ${n}`).join(", ")}). Новые такие задачи закрываются автоматически при смене статуса.
          {" "}<button className="btn ghost" onClick={cleanStale}>Закрыть их</button>
        </div>)}
      {shown.length === 0 && (<Empty title={q ? `По запросу «${q}» задач нет` : "Задач нет"} hint={q ? "Поиск — по номеру сделки, клиенту, задаче и оборудованию." : "Новые задачи появятся здесь, когда сделки дойдут до вашего этапа."}
            action={q ? <button className="btn ghost" onClick={() => setQ("")}>Сбросить поиск</button> : undefined} />)}
      {view === "cards" && GROUPS.map((g) => {
        const items = shown.filter(g.test);
        if (!items.length) return null;
        return (
          <section key={g.key} className={"tk-group " + g.key}>
            <h2>{g.title} <span className="tk-count">{items.length}</span></h2>
            <div className="tk-grid">{items.slice(0, limOf(g.key)).map(card)}</div>
            {more(g.key, items.length)}
          </section>);
      })}
      {view === "table" && shown.length > 0 && (
        <div className="card" style={{ padding: 0, overflowX: "auto" }}>
          <table>
            <thead><tr><th>Сделка</th><th>Клиент</th><th>Задача</th><th>Блок</th><th>Срок</th><th>Статус сделки</th><th /></tr></thead>
            <tbody>
              {shown.slice(0, limOf("table")).map((t) => (
                <tr key={t.id} style={(t.days_left ?? 0) < 0 ? { boxShadow: "inset 3px 0 0 var(--bad)" } : undefined}>
                  <td><Link to={href(t)}>{t.deal_number}</Link></td><td>{t.client_name}{t.site && <div className="muted" style={{ fontSize: 11 }}>{t.site}</div>}</td>
                  <td>{t.title}{t.hint && <div className="muted" style={{ fontSize: 11 }}>{t.hint}</div>}</td><td>{blockTitle(t.block)}</td>
                  <td style={{ whiteSpace: "nowrap" }}>{fmtDate(t.due)} <span style={{ color: (t.days_left ?? 0) < 0 ? "var(--bad)" : "var(--muted)", fontSize: 12 }}>{dueText(t)}</span></td>
                  <td>{t.deal_status ? STATUS_TITLES[t.deal_status] || t.deal_status : "—"}</td>
                  <td>{t.can_close && <button className="btn ghost" style={{ padding: "2px 8px", fontSize: 12 }} onClick={() => done(t)}>Выполнено</button>}</td>
                </tr>))}
            </tbody>
          </table>
          {more("table", shown.length)}
        </div>)}
    </>
  );
}

// D-298: «Задачи» — перенесённый задачник (свои, коллегам, руководителю) и задачи по сделкам — вкладками одного раздела.
function TasksTabs({ cur }: { cur: "work" | "deals" }) {
  const [, setS] = useQueryParam("s");
  return (
    <nav className="tabs wt-tabs" aria-label="Задачи">
      <button className={cur === "work" ? "active" : ""} onClick={() => setS(null, { drop: ["t"] })}>Задачи и поручения</button>
      <button className={cur === "deals" ? "active" : ""} onClick={() => setS("deals", { drop: ["t"] })}>По сделкам</button>
    </nav>);
}

export default function TasksPage() {
  const [s] = useQueryParam("s");
  if (s === "deals") return <DealTasks />;
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Задачи" }]} />
      <h1 className="wt-h1">Задачи</h1>
      <TasksTabs cur="work" />
      <WorkTasks />
    </>);
}
