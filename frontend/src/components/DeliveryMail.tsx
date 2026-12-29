import { useEffect, useState, type ClipboardEvent } from "react";
import { api } from "../api";
import { Loading } from "./States";

// Логистика, этап 6б: даты вех из писем и вставленных сообщений. ИИ предлагает — применяет логист.

export type MailItem = { id: string; at: string; label: string; subject: string; body: string; state: string; files: { id: string; name: string; url: string }[] };
export type MailList = { items: MailItem[]; open: number; trips: { key: string; label: string }[]; id?: string };
type Sug = { key: string; title: string; kind: "fact" | "forecast"; date: string; quote: string; basis: string; ambiguous: boolean; stale: boolean;
  trip: string; trip_by: string; trip_sure: boolean; current: string | null; pick: boolean };
type Parsed = { items: Sug[]; dropped: number; recognized: string };
type Applied = { trips: unknown[]; mail: MailList; applied: number; errors: string[] };

const BASIS: Record<string, string> = { relative: "дата посчитана от даты сообщения", letter: "дата не названа, взята дата сообщения", none: "даты нет в цитате" };
const ru = (d: string) => d.split("-").reverse().join(".");
const notes = (s: Sug, many: boolean) => [BASIS[s.basis], s.ambiguous && "день и месяц можно прочитать по-разному", s.stale && "прогноз уже прошёл",
  many && (!s.trip ? "рейс не определён" : !s.trip_sure && `рейс определён по номеру ${s.trip_by} в другом месте сообщения`),
  s.current && `сейчас в CRM ${ru(s.current)}`].filter(Boolean).join("; ");

function Message({ m }: { m: MailItem }) {
  return (<>
    <b>{m.label}</b>
    {m.subject && <span>{m.subject}</span>}
    {m.body && (m.body.length > 220 ? <details><summary>{m.body.slice(0, 200)}…</summary><div className="dlv-mail-t">{m.body}</div></details> : <div className="dlv-mail-t">{m.body}</div>)}
    {m.files.length > 0 && <span className="dlv-m-a">{m.files.map((f) => <a key={f.id} href={f.url} target="_blank" rel="noreferrer">{f.name}</a>)}</span>}
  </>);
}

function Letter({ m, base, trips, onState, onApplied }: { m: MailItem; base: string; trips: MailList["trips"]; onState: (l: MailList) => void; onApplied: (r: Applied) => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState<Parsed | null>(null);
  const url = `${base}/mail/${m.id}`;
  const many = trips.length > 1;
  const call = <T,>(p: Promise<T>, ok: (r: T) => void) => { setBusy(true); setErr(""); p.then(ok).catch((e: unknown) => setErr((e as Error).message)).finally(() => setBusy(false)); };
  const set = (i: number, v: Partial<Sug>) => res && setRes({ ...res, items: res.items.map((x, j) => (j === i ? { ...x, ...v } : x)) });
  const chosen = res?.items.filter((x) => x.pick && x.trip && x.date) || [];
  const apply = () => call(api.post<Applied>(`${url}/apply`, { items: chosen.map((x) => ({ trip: x.trip, key: x.key, kind: x.kind, on: x.date, quote: x.quote })) }), (r) => {
    if (r.errors.length) setErr(`Записано дат: ${r.applied}. Не записано: ${r.errors.join("; ")}`);
    onApplied(r);
  });
  return (<div className="dlv-sect dlv-mail">
    <Message m={m} />
    {res && res.recognized && <details><summary>Текст со снимка</summary><div className="dlv-mail-t">{res.recognized}</div></details>}
    {res && res.items.length === 0 && <p className="muted">Новых дат вех в сообщении нет.</p>}
    {res && res.items.map((s, i) => (<div key={`${s.key}${s.kind}${i}`} className="dlv-ai dlv-sug">
      <label className="dlv-chk"><input type="checkbox" checked={s.pick && !!s.trip} disabled={!s.trip} onChange={(e) => set(i, { pick: e.target.checked })} />
        <b>{s.title}</b><span>{s.kind === "fact" ? "факт" : "прогноз"}</span></label>
      <input type="date" aria-label={`${s.title}: дата`} value={s.date} onChange={(e) => set(i, { date: e.target.value })} />
      {many && <select aria-label={`${s.title}: рейс`} value={s.trip} onChange={(e) => set(i, { trip: e.target.value })}>
        <option value="">Выберите рейс</option>{trips.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}</select>}
      <div className="dlv-wide">«{s.quote}»</div>
      {notes(s, many) && <div className="dlv-wide muted">{notes(s, many)}</div>}
    </div>))}
    {err && <p className="dlv-late">{err}</p>}
    <div className="dlv-m-a">
      {m.state ? <button className="btn ghost" disabled={busy} onClick={() => call(api.post<MailList>(`${url}/state`, { skip: false }), onState)}>Вернуть</button> : (<>
        {res && res.items.length > 0 ? <button className="btn" disabled={busy || !chosen.length} onClick={apply}>Применить выбранное ({chosen.length})</button>
          : <button className={res ? "btn ghost" : "btn"} disabled={busy} onClick={() => call(api.post<Parsed>(`${url}/parse`, {}), setRes)}>{busy ? "Читаю сообщение…" : res ? "Разобрать ещё раз" : "Разобрать"}</button>}
        <button className="btn ghost" disabled={busy} onClick={() => call(api.post<MailList>(`${url}/state`, { skip: true }), onState)}>Не относится</button></>)}
    </div>
  </div>);
}

function Paste({ base, onSaved }: { base: string; onSaved: (l: MailList) => void }) {
  const [f, setF] = useState({ source: "wechat", sender: "", on: "", text: "" });
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const add = (fs: File[]) => setFiles((x) => [...x, ...fs]);
  const paste = (e: ClipboardEvent) => { const fs = Array.from(e.clipboardData.files); if (fs.length) { e.preventDefault(); add(fs); } };
  const save = () => {
    setBusy(true); setErr("");
    const { on, ...rest } = f;
    api.uploadMany<MailList>(`${base}/mail`, files, on ? { ...rest, on } : rest).then(onSaved).catch((e: unknown) => { setErr((e as Error).message); setBusy(false); });
  };
  return (<div className="dlv-sect">
    <div className="dlv-form">
      <label className="dlv-f">Источник<select value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })}>
        <option value="wechat">WeChat</option><option value="phone">Телефон</option><option value="other">Другое</option></select></label>
      <label className="dlv-f">От кого<input value={f.sender} maxLength={200} onChange={(e) => setF({ ...f, sender: e.target.value })} /></label>
      <label className="dlv-f">Дата сообщения<input type="date" value={f.on} onChange={(e) => setF({ ...f, on: e.target.value })} /></label>
    </div>
    <p className="muted">Без даты сообщение считается сегодняшним: от неё считаются «завтра» и «в пятницу».</p>
    <textarea rows={6} aria-label="Текст сообщения" placeholder="Текст сообщения или запись разговора. Снимок экрана можно вставить сюда же." value={f.text} onPaste={paste}
      onChange={(e) => setF({ ...f, text: e.target.value })} />
    <div className="dlv-m-a"><label className="dlv-link">Приложить снимок<input type="file" accept=".png,.jpg,.jpeg,.webp" multiple hidden
      onChange={(e) => { add(Array.from(e.target.files || [])); e.target.value = ""; }} /></label>
      {files.map((x, i) => <span key={i}>{x.name}<button className="dlv-x" aria-label={`Убрать ${x.name}`} onClick={() => setFiles(files.filter((_, j) => j !== i))}>×</button></span>)}</div>
    {err && <p className="dlv-late">{err}</p>}
    <div className="dlv-m-a"><button className="btn" disabled={busy || (!f.text.trim() && !files.length)} onClick={save}>Сохранить сообщение</button></div>
  </div>);
}

export default function DeliveryMail({ base, at, mail, setMail, onTrips, onClose }: { base: string; at: string; mail: MailList; setMail: (l: MailList) => void;
  onTrips: (trips: unknown[], ok: string) => void; onClose: () => void }) {
  const [form, setForm] = useState(at === "new");
  const [old, setOld] = useState(false);
  const [one, setOne] = useState<MailItem | null>(null);
  const [err, setErr] = useState("");
  const single = at !== "new" && at !== "list";
  useEffect(() => { if (single) api.get<MailItem>(`${base}/mail/${at}`).then(setOne).catch((e: unknown) => setErr((e as Error).message)); }, [at]);
  const done = mail.items.length - mail.open;
  const rows = mail.items.filter((x) => old || !x.state);
  const applied = (r: Applied) => { setMail(r.mail); onTrips(r.trips, r.errors.length ? "" : `Записано дат: ${r.applied}`); if (!r.errors.length && !r.mail.open) onClose(); };
  return (<div className="dlv-drawer" role="dialog" aria-label="Сообщения о рейсе">
    <div className="dlv-head"><h3>{single ? "Источник даты" : form ? "Новое сообщение" : "Даты вех из сообщений"}</h3><button className="dlv-x" onClick={onClose} aria-label="Закрыть">×</button></div>
    {single ? (err ? <p className="dlv-late">{err}</p> : one ? <div className="dlv-sect dlv-mail"><Message m={one} /></div> : <Loading />)
      : form ? <Paste base={base} onSaved={(l) => { setMail(l); setForm(false); }} /> : (<>
        <p className="muted">ИИ находит даты, в рейс попадает только отмеченное вами.</p>
        {rows.map((m) => <Letter key={m.id} m={m} base={base} trips={mail.trips} onState={setMail} onApplied={applied} />)}
        {!rows.length && <p className="muted">Новых сообщений нет.</p>}
        <div className="dlv-m-a dlv-sect"><button className="dlv-link" onClick={() => setForm(true)}>Вставить сообщение</button>
          {done > 0 && <button className="dlv-link" onClick={() => setOld(!old)}>{old ? "Скрыть разобранные" : `Разобранные: ${done}`}</button>}</div>
      </>)}
  </div>);
}
