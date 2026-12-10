import { useEffect, useState } from "react";
import { api } from "../api";

/** Этап B: напоминания о сроке в карточке задачи или поручения — стандартный график (по личным настройкам),
 *  свои напоминания сотрудника и «не напоминать мне по этой задаче». */
type Std = { kind: string; title: string; at: string; enabled: boolean; sent: boolean };
type Custom = { id: string; at: string | null; note: string; sent: boolean };
type Resp = { std: Std[]; custom: Custom[]; off: boolean };

const fmt = (iso: string | null) => (iso ? new Date(iso).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "");
const tomorrow9 = () => {
  const d = new Date(Date.now() + 3 * 3600e3);   // дата по Москве
  d.setUTCDate(d.getUTCDate() + 1);
  return `${d.toISOString().slice(0, 10)}T09:00`;
};

export default function ReminderBox({ kind, id, dueKey }: { kind: "work_task" | "assignment"; id: string; dueKey: string }) {
  const [r, setR] = useState<Resp | null>(null);
  const [at, setAt] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const base = `/api/notifications/reminders/${kind}/${id}`;
  useEffect(() => { api.get<Resp>(base).then(setR).catch(() => setR(null)); }, [base, dueKey]);
  const add = (body: Record<string, unknown>) => {
    setErr("");
    api.post<Resp>(base, { ...body, note }).then((x) => { setR(x); setAt(""); setNote(""); }).catch((e) => setErr((e as Error).message));
  };
  if (!r) return null;
  const pending = r.custom.filter((x) => !x.sent);
  return (
    <section className="rm-box" aria-label="Напоминания о сроке">
      <h3>Напоминания</h3>
      {r.std.length > 0 && <ul className="rm-std">{r.std.map((s) => (
        <li key={s.kind} className={!s.enabled || r.off ? "off" : s.sent ? "sent" : ""}>
          <span>{s.title}</span> <span className="muted">{fmt(s.at)}</span>
          {s.sent ? <span className="muted"> · отправлено</span> : !s.enabled ? <span className="muted"> · отключено в настройках</span> : null}
        </li>))}</ul>}
      <label className="rm-off"><input type="checkbox" checked={r.off} onChange={(e) => api.put<Resp>(`${base}/off`, { off: e.target.checked }).then(setR).catch((x) => setErr((x as Error).message))} />
        не напоминать мне по сроку (свои напоминания остаются)</label>
      {pending.length > 0 && <ul className="rm-custom">{pending.map((x) => (
        <li key={x.id}><b>{fmt(x.at)}</b>{x.note && <span> — {x.note}</span>}
          <button type="button" className="btn ghost" aria-label="Удалить напоминание" onClick={() => api.del<Resp>(`${base}/${x.id}`).then(setR).catch((e) => setErr((e as Error).message))}>×</button></li>))}</ul>}
      <div className="rm-add">
        <input placeholder="о чём напомнить (необязательно)" value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} />
        <button type="button" className="btn ghost" onClick={() => add({ minutes: 60 })}>через 1 ч</button>
        <button type="button" className="btn ghost" onClick={() => add({ at: tomorrow9() })}>завтра в 9:00</button>
        {r.std.length > 0 && <button type="button" className="btn ghost" onClick={() => add({ before_minutes: 30 })}>за 30 мин до срока</button>}
        <input type="datetime-local" aria-label="Время напоминания" value={at} onChange={(e) => setAt(e.target.value)} />
        <button type="button" className="btn" disabled={!at} onClick={() => add({ at })}>Напомнить</button>
      </div>
      {err && <div className="alert error">{err}</div>}
    </section>);
}
