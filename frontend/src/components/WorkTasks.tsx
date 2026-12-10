import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import PeoplePick from "./PeoplePick";
import SecurityModal from "./SecurityModal";
import { Empty, Loading } from "./States";
import { useQueryParam } from "./Levels";
import ReminderBox from "./ReminderBox";

// D-298: раздел «Задачи» — перенос задачника «Задачи и поручения». Видят автор, исполнители и наблюдатели.
// Автор правит всё; исполнитель — статус и срок (перенос — с причиной); наблюдатель — комментарии.

type Deal = { id: string; number: string; client: string } | null;
type WT = {
  id: string; seq: number; title: string; details: string; kind: "own" | "delegated" | "to_me" | "watch";
  author_id: string; author: string; assignee_ids: string[]; assignees: string[]; watcher_ids: string[]; watchers: string[];
  project: string; priority: string; priority_title: string; status: string; status_title: string;
  due_on: string | null; due_time?: string; due_time_eff?: string; first_due_on: string | null; postpone_count: number; overdue: boolean; days_left: number | null;
  completed_at: string | null; created_at: string | null; deal: Deal; comments: number; files: number;
  can_edit: boolean; can_status: boolean; can_delete: boolean; assignment_id?: string | null;
  comment_list?: { id: string; author: string; body: string; at: string | null; mine: boolean }[];
  file_list?: { id: string; name: string; size: number; by: string; at: string | null; can_delete: boolean }[];
};
type Meta = { people: { id: string; name: string }[]; projects: string[]; statuses: Record<string, string>; priorities: Record<string, string>; me: string; can_assign?: boolean };
type View = "today" | "overdue" | "open" | "own" | "delegated" | "to_me" | "watch" | "done";
// D-305: просроченные — только во вкладке «Просроченные» (решение владельца 07.12: «чтобы не отвлекаться»); вкладка красная, если там есть задачи
const VIEWS: [View, string][] = [["today", "Сегодня"], ["overdue", "Просроченные"], ["open", "Все открытые"], ["to_me", "Мне поставили"], ["delegated", "Поставил я"], ["own", "Свои"], ["watch", "Наблюдаю"], ["done", "Выполненные"]];
const OPEN = ["new", "in_progress", "waiting"];
// D-304: «На сегодня» — срок сегодня или раньше, а также новые задачи без срока, поставленные за последние сутки
// (например, из письма на tasks@dobrov.pro) — чтобы не терялись до назначения срока
const isMine = (t: { kind: string }) => t.kind === "own" || t.kind === "to_me";   // D-306: моя ответственность — как счётчик меню
const isToday = (t: { days_left: number | null; status: string; created_at: string | null }) =>
  t.days_left === 0 || (t.days_left === null && t.status === "new" && !!t.created_at && Date.now() - new Date(t.created_at).getTime() < 86400000);
const ddmm = (iso: string | null) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}` : "");
const short = (n: string) => { const p = n.replace(/\(.*\)/, "").trim().split(/\s+/); return p.length > 1 ? `${p[0]} ${p[1][0]}.` : n; };
const addDays = (iso: string | null, n: number) => { const d = iso ? new Date(`${iso}T12:00:00`) : new Date(); let k = n; while (k > 0) { d.setDate(d.getDate() + 1); if (d.getDay() !== 0 && d.getDay() !== 6) k--; } return d.toISOString().slice(0, 10); };

export default function WorkTasks() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [items, setItems] = useState<WT[] | null>(null);
  const [err, setErr] = useState("");
  const [view, setView] = useState<View>("today");
  const [q, setQ] = useState("");
  const [person, setPerson] = useState("");
  const [project, setProject] = useState("");
  const [open, setOpen] = useQueryParam("t");
  const [creating, setCreating] = useState(false);
  const load = () => api.get<{ items: WT[] }>("/api/work-tasks").then((r) => setItems(r.items)).catch((e) => setErr((e as Error).message));
  // D-300: галочка «выполнено» прямо в списке (исполнитель и автор); снять галочку — задача снова «новая»
  const toggleDone = (t: WT) => {
    const status = t.status === "done" ? "new" : "done";
    setItems((xs) => (xs || []).map((x) => (x.id === t.id ? { ...x, status, status_title: status === "done" ? "Выполнена" : "Новая", overdue: false, completed_at: status === "done" ? new Date().toISOString() : null } : x)));
    api.patch(`/api/work-tasks/${t.id}`, { status }).then(load).catch((e) => { setErr((e as Error).message); load(); });
  };
  useEffect(() => { load(); api.get<Meta>("/api/work-tasks/meta").then(setMeta).catch(() => undefined); }, []);

  const list = useMemo(() => {
    const s = q.trim().toLowerCase();
    return (items || []).filter((t) => {
      const isOpen = OPEN.includes(t.status);
      if (view === "done" ? t.status !== "done" : !isOpen) return false;
      if (view === "overdue" ? !t.overdue : view !== "done" && t.overdue) return false;
      if (view === "today" && !isToday(t)) return false;
      if (["own", "delegated", "to_me", "watch"].includes(view) && t.kind !== view) return false;
      if (person && !t.assignee_ids.includes(person) && t.author_id !== person) return false;
      if (project && t.project !== project) return false;
      return !s || `${t.seq} ${t.title} ${t.details} ${t.project} ${t.assignees.join(" ")} ${t.author}`.toLowerCase().includes(s);
    });
  }, [items, view, q, person, project]);
  const counts = useMemo(() => Object.fromEntries(VIEWS.map(([v]) => [v, (items || []).filter((t) => (v === "done" ? t.status === "done" : OPEN.includes(t.status)
    && (v === "overdue" ? t.overdue : !t.overdue && (v === "open" || (v === "today" ? isToday(t) : t.kind === v))))).length])), [items]);
  const lateMine = useMemo(() => (items || []).filter((t) => OPEN.includes(t.status) && t.overdue && isMine(t)).length, [items]);
  const groups = view === "done" ? [["Выполненные", list]] as [string, WT[]][] : view === "overdue" ? ([   // D-306: свои отдельно от чужих — в меню считается только группа «Мои»
    ["Мои", list.filter((t) => isMine(t))], ["Поставил я / наблюдаю", list.filter((t) => !isMine(t))],
  ] as [string, WT[]][]).filter(([, l]) => l.length) : ([
    ["Сегодня", list.filter((t) => t.days_left === 0)],
    ["На неделе", list.filter((t) => t.days_left !== null && t.days_left > 0 && t.days_left <= 7)],
    ["Позже", list.filter((t) => t.days_left !== null && t.days_left > 7)], [view === "today" ? "Новые без срока" : "Без срока", list.filter((t) => t.days_left === null)],
  ] as [string, WT[]][]).filter(([, l]) => l.length);
  const projects = useMemo(() => Array.from(new Set((items || []).map((t) => t.project).filter(Boolean))).sort(), [items]);
  const people = useMemo(() => { const m = new Map<string, string>(); (items || []).forEach((t) => t.assignee_ids.forEach((id, i) => m.set(id, t.assignees[i]))); return [...m].sort((a, b) => a[1].localeCompare(b[1])); }, [items]);

  return (
    <div className="wt">
      <div className="wt-head">
        <div className="wt-views" role="tablist" aria-label="Разделы задач">
          {VIEWS.map(([v, title]) => <button key={v} role="tab" aria-selected={view === v} className={`${view === v ? "cur" : ""}${v === "overdue" && lateMine ? " late" : ""}`} onClick={() => setView(v)}
            title={v === "overdue" && counts[v] ? `Мои: ${lateMine}; поставил я / наблюдаю: ${counts[v] - lateMine}` : undefined}>
            {title}{v === "overdue" ? <>{lateMine ? <em>{lateMine}</em> : null}{counts[v] - lateMine ? <em className="other" aria-label={`${counts[v] - lateMine} у других`}>{lateMine ? "+" : ""}{counts[v] - lateMine}</em> : null}</>
              : counts[v] ? <em>{counts[v]}</em> : null}</button>)}
        </div>
        <button className="btn add" onClick={() => setCreating(true)}>Новая задача</button>
      </div>
      <div className="wt-filters">
        <input type="search" placeholder="Поиск: №, текст, исполнитель" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Поиск задач" />
        <select value={person} onChange={(e) => setPerson(e.target.value)} aria-label="Исполнитель"><option value="">Все исполнители</option>{people.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select>
        <select value={project} onChange={(e) => setProject(e.target.value)} aria-label="Проект"><option value="">Все проекты</option>{projects.map((p) => <option key={p}>{p}</option>)}</select>
      </div>
      {err ? <div className="alert error">{err}</div> : items === null ? <Loading p /> : !list.length ? <Empty title={view === "today" ? "На сегодня задач нет." : view === "overdue" ? "Просроченных задач нет." : "Задач нет."} /> :
        groups.map(([title, l]) => (
          <section key={title} className="wt-group">
            <h3 className={title === "Просрочено" ? "bad" : ""}>{title} <span className="muted">{l.length}</span></h3>
            <ul className="wt-list">{l.map((t) => (
              <li key={t.id} className={`wt-row ${t.overdue ? "late" : ""} ${t.status === "done" ? "done" : ""} p-${t.priority}`}>
                <button type="button" className={`wt-check${t.status === "done" ? " on" : ""}`} disabled={!t.can_status} onClick={() => toggleDone(t)}
                  aria-label={t.status === "done" ? `Вернуть задачу №${t.seq} в работу` : `Отметить задачу №${t.seq} выполненной`} aria-pressed={t.status === "done"}
                  title={t.can_status ? (t.status === "done" ? "Выполнена — снять отметку" : "Отметить выполненной") : "Отмечает исполнитель или автор"}>
                  <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10.5l3.2 3.2L15 7" /></svg></button>
                <button type="button" className="wt-row-main" onClick={() => setOpen(t.id)}>
                  <span className="wt-title"><span className="muted">№{t.seq}</span> {t.title}</span>
                  <span className="wt-sub">
                    {t.kind === "to_me" ? `от ${short(t.author)}` : t.kind === "watch" ? `наблюдаю · от ${short(t.author)}` : t.assignees.length ? `→ ${t.assignees.map(short).join(", ")}` : "своя"}
                    {t.project && <> · {t.project}</>}{t.deal && <> · {t.deal.number}</>}
                    {t.status !== "new" && t.status !== "done" && <> · {t.status_title.toLowerCase()}</>}
                    {t.comments > 0 && <> · комм. {t.comments}</>}{t.files > 0 && <> · файлов {t.files}</>}
                  </span>
                </button>
                <span className={`wt-due ${t.overdue ? "bad" : t.days_left === 0 ? "warn" : ""}`}>
                  {t.status === "done" ? `вып. ${ddmm(t.completed_at)}` : t.due_on ? (t.overdue ? (t.days_left === 0 ? `сегодня ${t.due_time_eff || "17:00"}` : `${ddmm(t.due_on)} · ${-(t.days_left || 0)} дн.`) : `${ddmm(t.due_on)}${t.due_time || t.days_left === 0 ? ` ${t.due_time_eff || "17:00"}` : ""}`) : "—"}
                  {t.postpone_count > 0 && <small> перенос ×{t.postpone_count}</small>}</span>
              </li>))}</ul>
          </section>))}
      {open && meta && <TaskCard id={open} meta={meta} onClose={() => setOpen(null)} onChanged={load} />}
      {creating && meta && <TaskForm meta={meta} onClose={() => setCreating(false)} onDone={(id) => { setCreating(false); load(); setOpen(id); }} />}
    </div>);
}

function DealPick({ value, onChange }: { value: Deal; onChange: (d: Deal) => void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<{ id: string; title: string; sub: string }[]>([]);
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const t = setTimeout(() => api.get<{ groups: { key: string; items: { id: string; title: string; sub: string }[] }[] }>(`/api/search?q=${encodeURIComponent(q)}`)
      .then((r) => setHits(r.groups.find((g) => g.key === "deals")?.items || [])).catch(() => setHits([])), 300);
    return () => clearTimeout(t);
  }, [q]);
  if (value) return <div className="f"><span>Сделка</span><div className="wt-deal"><Link to={`/deals/${value.id}`}>{value.number}</Link>{value.client && <span className="muted"> · {value.client}</span>}
    <button type="button" className="btn ghost" onClick={() => onChange(null)}>отвязать</button></div></div>;
  return (
    <label className="f"><span>Сделка</span><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="номер сделки или клиент" />
      {hits.length > 0 && <ul className="wt-hits">{hits.slice(0, 6).map((h) => <li key={h.id}><button type="button" onClick={() => { onChange({ id: h.id, number: h.title, client: h.sub }); setQ(""); }}>{h.title} <span className="muted">{h.sub}</span></button></li>)}</ul>}</label>);
}

export function TaskForm({ meta, onClose, onDone, initialDeal = null }: { meta: Meta; onClose: () => void; onDone: (id: string) => void; initialDeal?: Deal }) {
  const [f, setF] = useState({ title: "", details: "", assignee_ids: [] as string[], watcher_ids: [] as string[], project: "", priority: "medium", due_on: "", due_time: "" });
  const [deal, setDeal] = useState<Deal>(initialDeal);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const people = meta.people.filter((p) => p.id !== meta.me);
  const save = () => {
    setBusy(true); setErr("");
    api.post<WT>("/api/work-tasks", { ...f, due_on: f.due_on || null, due_time: f.due_on ? f.due_time : "", deal_id: deal?.id || null }).then((t) => onDone(t.id)).catch((e) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  return (
    <SecurityModal title="Новая задача" onClose={onClose} width={640}>
      <div className="wt-form">
        <label className="f"><span>Что сделать</span><input autoFocus value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
        <label className="f"><span>Подробности</span><textarea rows={3} value={f.details} onChange={(e) => setF({ ...f, details: e.target.value })} /></label>
        <PeoplePick label="Исполнители (пусто — своя задача)" people={people} value={f.assignee_ids} onChange={(v) => setF({ ...f, assignee_ids: v })} />
        <div className="wt-form-row">
          <label className="f"><span>Срок</span><input type="date" value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} /></label>
          <label className="f wt-time"><span>Время</span><input type="time" value={f.due_time} disabled={!f.due_on} placeholder="17:00" onChange={(e) => setF({ ...f, due_time: e.target.value })} /></label>
          <label className="f"><span>Приоритет</span><select value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })}>{Object.entries(meta.priorities).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <ProjectPick meta={meta} value={f.project} onChange={(v) => setF({ ...f, project: v })} />
        </div>
        <DealPick value={deal} onChange={setDeal} />
        <PeoplePick label="Наблюдатели" people={meta.people} value={f.watcher_ids} onChange={(v) => setF({ ...f, watcher_ids: v })} hint="видят задачу и могут комментировать" />
        {err && <div className="alert error">{err}</div>}
        <div className="asg-actions"><button className="btn" disabled={busy || !f.title.trim()} onClick={save}>Поставить</button><button className="btn ghost" onClick={onClose}>Отмена</button></div>
        <p className="muted wt-note">Время не указано — срок до 17:00 МСК. Срок на выходной или праздник переносится на рабочий день перед ним. Исполнители и наблюдатели получат окно в CRM и письмо.</p>
      </div>
    </SecurityModal>);
}

function ProjectPick({ meta, value, onChange }: { meta: Meta; value: string; onChange: (v: string) => void }) {
  const [own, setOwn] = useState(false);
  if (own || (value && !meta.projects.includes(value))) return <label className="f"><span>Проект</span><input value={value} onChange={(e) => onChange(e.target.value)} placeholder="новый проект" /></label>;
  return <label className="f"><span>Проект</span><select value={value} onChange={(e) => (e.target.value === "+" ? setOwn(true) : onChange(e.target.value))}>
    <option value="">Без проекта</option>{meta.projects.map((p) => <option key={p}>{p}</option>)}<option value="+">+ новый проект…</option></select></label>;
}

export function TaskCard({ id, meta, onClose, onChanged }: { id: string; meta: Meta; onClose: () => void; onChanged: () => void }) {
  const [t, setT] = useState<WT | null>(null);
  const [err, setErr] = useState("");
  const [text, setText] = useState("");
  const [due, setDue] = useState("");
  const [time, setTime] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [conv, setConv] = useState(false);
  const apply = (r: WT) => { setT(r); setDue(r.due_on || ""); setTime(r.due_time || ""); setReason(""); onChanged(); };
  useEffect(() => { api.get<WT>(`/api/work-tasks/${id}`).then((r) => { setT(r); setDue(r.due_on || ""); setTime(r.due_time || ""); }).catch((e) => setErr((e as Error).message)); }, [id]);
  const patch = (body: Record<string, unknown>) => { setBusy(true); setErr(""); return api.patch<WT>(`/api/work-tasks/${id}`, body).then(apply).catch((e) => setErr((e as Error).message)).finally(() => setBusy(false)); };
  if (!t) return <SecurityModal title="Задача" onClose={onClose} width={720}>{err ? <div className="alert error">{err}</div> : <Loading p />}</SecurityModal>;
  const later = !!(t.due_on && due && `${due} ${time || "17:00"}` > `${t.due_on} ${t.due_time || "17:00"}`);
  const dueChanged = due !== (t.due_on || "") || (!!due && time !== (t.due_time || ""));
  const needReason = later && !t.can_edit;
  const people = meta.people.filter((p) => p.id !== t.author_id);
  return (
    <SecurityModal title={`Задача №${t.seq}`} onClose={onClose} width={720}>
      <div className="wt-card">
        {t.can_edit ? <input className="wt-card-title" defaultValue={t.title} aria-label="Название" onBlur={(e) => e.target.value.trim() && e.target.value !== t.title && patch({ title: e.target.value })} />
          : <h2 className="wt-card-title">{t.title}</h2>}
        <div className="muted wt-card-meta">поставил(а) {t.author}{t.created_at ? ` ${ddmm(t.created_at.slice(0, 10))}` : ""}{t.assignees.length ? ` · исполнители: ${t.assignees.join(", ")}` : " · своя задача"}
          {t.first_due_on && t.first_due_on !== t.due_on ? ` · исходный срок ${ddmm(t.first_due_on)}, переносов ${t.postpone_count}` : ""}</div>
        {t.assignment_id && <div className="alert info">Задача переведена в поручение — дальше работа и приёмка результата там. <Link to={`/assignments?open=${t.assignment_id}`}>Открыть поручение</Link></div>}
        {meta.can_assign && !t.assignment_id && OPEN.includes(t.status) && (conv
          ? <ToAssignment t={t} meta={meta} onCancel={() => setConv(false)} />
          : <div className="asg-actions"><button className="btn ghost" onClick={() => setConv(true)}>Сделать поручением</button>
            <span className="muted wt-note">поручение с приёмкой результата и контролем срока</span></div>)}
        {t.can_status && !t.assignment_id && <div className="asg-actions">{t.status !== "done"
          ? <button className="btn" disabled={busy} onClick={() => patch({ status: "done" })}>✓ Выполнено</button>
          : <button className="btn ghost" disabled={busy} onClick={() => patch({ status: "new" })}>Вернуть в работу</button>}</div>}
        <div className="wt-form-row">
          <label className="f"><span>Статус</span><select disabled={!t.can_status || busy} value={t.status} onChange={(e) => patch({ status: e.target.value })}>
            {Object.entries(meta.statuses).filter(([k]) => k !== "cancelled" || t.can_edit).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f"><span>Приоритет</span><select disabled={!t.can_edit || busy} value={t.priority} onChange={(e) => patch({ priority: e.target.value })}>
            {Object.entries(meta.priorities).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          {t.can_edit ? <ProjectPick meta={meta} value={t.project} onChange={(v) => patch({ project: v })} /> : <div className="f"><span>Проект</span><b>{t.project || "—"}</b></div>}
        </div>
        <div className="wt-due-edit">
          <label className="f"><span>Срок</span><input type="date" disabled={!t.can_status} value={due} onChange={(e) => setDue(e.target.value)} /></label>
          <label className="f wt-time"><span>Время</span><input type="time" disabled={!t.can_status || !due} value={time} placeholder="17:00" onChange={(e) => setTime(e.target.value)} /></label>
          {t.can_status && <span className="wt-quick"><button type="button" className="btn ghost" onClick={() => setDue(addDays(t.due_on, 1))}>+1 раб. день</button><button type="button" className="btn ghost" onClick={() => setDue(addDays(t.due_on, 3))}>+3 раб. дня</button></span>}
          {needReason && <label className="f wt-reason"><span>Причина переноса</span><input value={reason} onChange={(e) => setReason(e.target.value)} /></label>}
          {t.can_status && dueChanged && <button className="btn" disabled={busy || (needReason && !reason.trim())} onClick={() => patch({ due_on: due || null, due_time: due ? time : "", postpone_reason: reason })}>Сохранить срок</button>}
        </div>
        {t.can_edit ? <label className="f"><span>Подробности</span><textarea rows={4} defaultValue={t.details} onBlur={(e) => e.target.value !== t.details && patch({ details: e.target.value })} /></label>
          : t.details && <div className="wt-details">{t.details}</div>}
        {t.can_edit && <PeoplePick label="Исполнители" people={people} value={t.assignee_ids} onChange={(v) => patch({ assignee_ids: v })} />}
        {t.can_edit ? <PeoplePick label="Наблюдатели" people={meta.people} value={t.watcher_ids} onChange={(v) => patch({ watcher_ids: v })} />
          : t.watchers.length > 0 && <div className="muted">Наблюдатели: {t.watchers.join(", ")}</div>}
        {t.can_edit ? <DealPick value={t.deal} onChange={(d) => patch({ deal_id: d?.id || null })} /> : t.deal && <div>Сделка: <Link to={`/deals/${t.deal.id}`}>{t.deal.number}</Link></div>}
        {err && <div className="alert error">{err}</div>}
        {t.due_on && ["new", "in_progress", "waiting"].includes(t.status) && <ReminderBox kind="work_task" id={t.id} dueKey={`${t.due_on} ${t.due_time || ""}`} />}

        <h3>Файлы {t.file_list?.length ? <span className="muted">{t.file_list.length}</span> : null}</h3>
        <ul className="wt-files">{(t.file_list || []).map((f) => (
          <li key={f.id}><button type="button" className="linkbtn" onClick={() => api.download(`/api/work-tasks/${t.id}/files/${f.id}`, f.name).catch((e) => setErr((e as Error).message))}>{f.name}</button>
            <span className="muted">{Math.max(1, Math.round(f.size / 1024))} КБ{f.by ? ` · ${short(f.by)}` : ""}</span>
            {f.can_delete && <button type="button" className="btn ghost" onClick={async () => { if (await askConfirm(`Убрать файл «${f.name}»?`)) api.del<WT>(`/api/work-tasks/${t.id}/files/${f.id}`).then(apply).catch((e) => setErr((e as Error).message)); }}>убрать</button>}</li>))}</ul>
        <label className="btn ghost wt-upload">Приложить файлы<input type="file" multiple hidden onChange={(e) => { const fs = Array.from(e.target.files || []); e.target.value = ""; if (fs.length) { setBusy(true); api.uploadMany<WT>(`/api/work-tasks/${t.id}/files`, fs).then(apply).catch((er) => setErr((er as Error).message)).finally(() => setBusy(false)); } }} /></label>

        <h3>Обсуждение {t.comment_list?.length ? <span className="muted">{t.comment_list.length}</span> : null}</h3>
        <ul className="wt-comments">{(t.comment_list || []).map((c) => (
          <li key={c.id}><div className="muted"><b>{c.author}</b> · {c.at ? new Date(c.at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : ""}
            {c.mine && <button type="button" className="linkbtn" onClick={async () => { if (await askConfirm("Удалить комментарий?")) api.del<WT>(`/api/work-tasks/${t.id}/comments/${c.id}`).then(apply).catch((e) => setErr((e as Error).message)); }}>удалить</button>}</div>
            <div className="wt-comment-body">{c.body}</div></li>))}</ul>
        <div className="wt-add-comment"><textarea rows={2} placeholder="Комментарий" value={text} onChange={(e) => setText(e.target.value)} />
          <button className="btn" disabled={!text.trim() || busy} onClick={() => api.post<WT>(`/api/work-tasks/${t.id}/comments`, { body: text }).then((r) => { setText(""); apply(r); }).catch((e) => setErr((e as Error).message))}>Отправить</button></div>
        {t.can_delete && <div className="asg-actions"><button className="btn ghost danger" onClick={async () => { if (await askConfirm(`Удалить задачу №${t.seq}? Комментарии и файлы удалятся вместе с ней.`)) api.del(`/api/work-tasks/${t.id}`).then(() => { onChanged(); onClose(); }).catch((e) => setErr((e as Error).message)); }}>Удалить задачу</button></div>}
      </div>
    </SecurityModal>);
}

// D-302: «Сделать поручением» — поручение создаёт ЗГД (правила поручений: ожидаемый результат обязателен, срок не в прошлом)
function ToAssignment({ t, meta, onCancel }: { t: WT; meta: Meta; onCancel: () => void }) {
  const nav = useNavigate();
  const today = new Date().toISOString().slice(0, 10);
  const [f, setF] = useState({ assignee_id: t.assignee_ids[0] || "", due_on: t.due_on && t.due_on >= today ? t.due_on : addDays(null, 3), expected_result: "", priority: t.priority === "critical" ? "critical" : t.priority === "high" ? "high" : "normal" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const save = () => {
    setBusy(true); setErr("");
    api.post<{ url: string }>(`/api/work-tasks/${t.id}/to-assignment`, f).then((r) => nav(r.url)).catch((e) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  return (
    <div className="wt-conv card">
      <h3>Поручение из задачи №{t.seq}</h3>
      <div className="wt-form-row">
        <label className="f"><span>Исполнитель</span><select value={f.assignee_id} onChange={(e) => setF({ ...f, assignee_id: e.target.value })}>
          <option value="">— выберите —</option>{meta.people.filter((p) => p.id !== meta.me).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label className="f"><span>Срок</span><input type="date" min={today} value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} /></label>
        <label className="f"><span>Приоритет</span><select value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })}>
          <option value="normal">Обычный</option><option value="high">Высокий</option><option value="critical">Критично</option></select></label>
      </div>
      <label className="f"><span>Ожидаемый результат — по нему принимается выполнение</span><textarea rows={2} value={f.expected_result} onChange={(e) => setF({ ...f, expected_result: e.target.value })} /></label>
      <p className="muted wt-note">Описание и файлы задачи перейдут в поручение, обсуждение останется в задаче (ссылка из поручения). Задача закроется с отметкой.</p>
      {err && <div className="alert error">{err}</div>}
      <div className="asg-actions"><button className="btn" disabled={busy || !f.assignee_id || !f.expected_result.trim() || !f.due_on} onClick={save}>Создать поручение</button>
        <button className="btn ghost" onClick={onCancel}>Отмена</button></div>
    </div>);
}

// D-302: задачи по сделке — блок в карточке сделки. Задачи процесса сделки (расчёт, согласования, контракт) остаются
// системными шагами и закрываются сами; здесь — обычные задачи, поставленные по этой сделке.
export function DealWorkTasks({ deal }: { deal: { id: string; number: string; client?: { name?: string } | null } }) {
  const [items, setItems] = useState<WT[] | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const load = () => api.get<{ items: WT[] }>(`/api/work-tasks?deal_id=${deal.id}`).then((r) => setItems(r.items)).catch(() => setItems([]));
  useEffect(() => { load(); api.get<Meta>("/api/work-tasks/meta").then(setMeta).catch(() => undefined); }, [deal.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (t: WT) => api.patch(`/api/work-tasks/${t.id}`, { status: t.status === "done" ? "new" : "done" }).then(load).catch(() => load());
  const openN = (items || []).filter((t) => OPEN.includes(t.status)).length;
  return (
    <section className="card wt-deal-block">
      <div className="wp-exec-h"><h2>Задачи по сделке {openN > 0 && <span className="wp-exec-count">{openN}</span>}</h2>
        <button className="btn add" onClick={() => setCreating(true)} disabled={!meta}>Задача по сделке</button></div>
      {items === null ? <Loading p /> : !items.length ? <p className="muted">Задач по этой сделке нет. Задачи процесса (расчёт, согласования, контракт) — в блоках сделки и в «Задачи» → «По сделкам».</p> :
        <ul className="wt-list">{items.map((t) => (
          <li key={t.id} className={`wt-row ${t.overdue ? "late" : ""} ${t.status === "done" ? "done" : ""}`}>
            <button type="button" className={`wt-check${t.status === "done" ? " on" : ""}`} disabled={!t.can_status} onClick={() => toggle(t)} aria-pressed={t.status === "done"}
              aria-label={t.status === "done" ? `Вернуть задачу №${t.seq} в работу` : `Отметить задачу №${t.seq} выполненной`}><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10.5l3.2 3.2L15 7" /></svg></button>
            <button type="button" className="wt-row-main" onClick={() => setOpen(t.id)}><span className="wt-title"><span className="muted">№{t.seq}</span> {t.title}</span>
              <span className="wt-sub">{t.assignees.length ? `→ ${t.assignees.map(short).join(", ")}` : short(t.author)}</span></button>
            <span className={`wt-due ${t.overdue ? "bad" : ""}`}>{t.status === "done" ? "выполнена" : ddmm(t.due_on) || "—"}</span>
          </li>))}</ul>}
      {open && meta && <TaskCard id={open} meta={meta} onClose={() => setOpen(null)} onChanged={load} />}
      {creating && meta && <TaskForm meta={meta} initialDeal={{ id: deal.id, number: deal.number, client: deal.client?.name || "" }} onClose={() => setCreating(false)} onDone={() => { setCreating(false); load(); }} />}
    </section>);
}
