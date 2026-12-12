import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, fmtDate } from "../api";
import { confirmLeave } from "../unsaved";
import Ico from "./Ico";

/** D-217: уведомления в новом виде. Значок считает то, что требует действия (D-101); если среди них есть срочные — значок красный
 *  и срочные идут первыми с меткой «Срочно». «К сведению» — отдельная вкладка. Внизу — дневная сводка на почту (включает сам сотрудник). */
type Level = "urgent" | "action" | "info";
type Item = { id: string; at: string | null; event_title: string; text: string; deal_id: string | null; deal_number: string; url?: string | null; read: boolean; level?: Level; snoozed_until?: string | null };
type Kind = "action" | "info";
type Counts = { unread: number; info?: number; urgent?: number };
// этап B: личные настройки напоминаний о сроках задач и поручений
type Wx = { on: boolean; delay: number; linked: boolean; connected: boolean; delays: number[] };
type Rem = { day: boolean; hour: boolean; due: boolean; overdue: boolean; popups: boolean; sound: boolean; email: boolean; quiet_from: string; quiet_to: string };
const REM_KINDS: [keyof Rem, string][] = [["day", "за день, в 9:00"], ["hour", "за час"], ["due", "в срок"], ["overdue", "при просрочке"]];

// D-248: уведомления одной сделки собираются в группу (порядок — по первому, т. е. самому срочному/свежему уведомлению группы)
const groups = (items: Item[]) => {
  const out: { key: string; items: Item[] }[] = [];
  const at: Record<string, number> = {};
  for (const x of items) {
    const k = x.deal_id ? `d:${x.deal_id}` : `n:${x.id}`;
    if (at[k] === undefined) { at[k] = out.length; out.push({ key: k, items: [] }); }
    out[at[k]].items.push(x);
  }
  return out;
};

export default function NotificationCenter() {
  const [c, setC] = useState<Counts>({ unread: 0 });
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<Item[] | null>(null);
  const [kind, setKind] = useState<Kind>("action");
  const [err, setErr] = useState("");
  const [wide, setWide] = useState<Record<string, boolean>>({});   // D-248: развёрнутые группы по сделке
  const [digest, setDigest] = useState<{ digest: boolean; digest_hour: number; digest_time?: string; email: string; task_email?: boolean; reminders?: Rem; wechat?: Wx } | null>(null);
  const [remOpen, setRemOpen] = useState(false);
  const [wxNote, setWxNote] = useState("");
  const nav = useNavigate();
  const box = useRef<HTMLDivElement>(null);
  const poll = () => api.bg<Counts>("/api/notifications/unread-count").then(setC).catch(() => undefined);
  useEffect(() => { poll(); const t = setInterval(poll, 20000); return () => clearInterval(t); }, []);
  const load = () => {
    setErr("");
    api.get<{ unread: number; info_unread?: number; urgent_unread?: number; items: Item[] }>(`/api/notifications?kind=${kind}&limit=200`)
      .then((r) => { setItems(r.items); setC({ unread: r.unread, info: r.info_unread, urgent: r.urgent_unread }); })
      .catch((x) => setErr((x as Error).message));
  };
  useEffect(() => {
    if (!open) return;
    setItems(null);
    load();
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open, kind]);
  useEffect(() => { if (open && !digest) api.get<NonNullable<typeof digest>>("/api/notifications/settings").then(setDigest).catch(() => undefined); }, [open]);

  const read = (ids?: string[]) => {
    const list = ids || (items || []).filter((x) => !x.read).map((x) => x.id);
    if (!list.length) return;
    api.post<Counts>("/api/notifications/read", { ids: list }).then((r) => {
      setC(r); setItems((items || []).map((x) => (list.includes(x.id) ? { ...x, read: true } : x))); }).catch(() => undefined);
  };
  // «на завтра»: уведомление остаётся непрочитанным и завтра в 9:00 МСК всплывёт окном
  const tomorrow = (x: Item) => api.post<{ total: number }>("/api/notifications/popups", { ids: [x.id], action: "tomorrow" })
    .then(() => { load(); poll(); }).catch((e) => setErr((e as Error).message));
  const go = async (x: Item) => {
    if (!x.read) read([x.id]);
    const to = x.deal_id ? `/deals/${x.deal_id}` : x.url;
    if (!to) return;
    setOpen(false);
    if (await confirmLeave()) nav(to);
  };
  const toggleDigest = (on: boolean) => api.put<NonNullable<typeof digest>>("/api/notifications/settings", { digest: on }).then(setDigest).catch(() => undefined);
  const setRem = (patch: Partial<Rem>) => api.put<NonNullable<typeof digest>>("/api/notifications/settings", { reminders: patch })
    .then((r) => { setDigest(r); window.dispatchEvent(new CustomEvent("gsho:notify-settings", { detail: r.reminders })); }).catch((x) => setErr((x as Error).message));
  const setWx = (patch: Partial<Wx>) => api.put<NonNullable<typeof digest>>("/api/notifications/settings", { wechat: patch }).then(setDigest).catch((x) => setErr((x as Error).message));
  const testWx = () => api.post<{ ok: boolean; error: string }>("/api/notifications/wechat/test", {})
    .then((r) => setWxNote(r.ok ? "Тестовое сообщение отправлено — проверьте WeChat" : r.error)).catch((x) => setWxNote((x as Error).message));
  const toggleTaskEmail = (on: boolean) => api.put<NonNullable<typeof digest>>("/api/notifications/settings", { task_email: on }).then(setDigest).catch(() => undefined);
  const when = (iso: string | null) => (iso ? `${fmtDate(iso)} ${iso.slice(11, 16)}` : "");
  const urgent = c.urgent || 0;
  const row = (x: Item) => {
    const lv = x.level || (kind === "info" ? "info" : "action");
    const clickable = !!(x.deal_id || x.url);
    return (
      <div key={x.id} className={`nc-item lv-${lv}${x.read ? " read" : ""}${clickable ? " link" : ""}`} role={clickable ? "button" : undefined} tabIndex={clickable ? 0 : undefined}
        onClick={() => go(x)} onKeyDown={(e) => { if (e.key === "Enter") go(x); }}>
        <div className="nc-meta">
          {lv === "urgent" && !x.read && <span className="nc-pill urgent">Срочно</span>}
          <span>{when(x.at)} · {x.event_title}{x.deal_number && ` · ${x.deal_number}`}</span>
        </div>
        <div className="nc-text">{x.text}</div>
        {x.snoozed_until
          ? <div className="muted nc-snooze">отложено до {new Date(x.snoozed_until).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })} МСК</div>
          : !x.read && <button type="button" className="linkbtn nc-snooze" title="напомнить завтра в 9:00 МСК" onKeyDown={(e) => e.stopPropagation()} onClick={(e) => { e.stopPropagation(); tomorrow(x); }}>отложить на завтра</button>}
      </div>);
  };
  return (
    <div ref={box} className="nc">
      <button type="button" className={`hm-trigger nc-trigger${urgent ? " urgent" : ""}`} onClick={() => setOpen(!open)} aria-expanded={open}
        title="Уведомления" aria-label={`Уведомления: ждут действия ${c.unread}${urgent ? `, срочных ${urgent}` : ""}`}>
        <Ico name="bell" size={20} />
        {c.unread > 0 && <span className="nc-badge">{c.unread > 99 ? "99+" : c.unread}</span>}
      </button>
      {open && (
        <div className="nc-panel" role="dialog" aria-label="Уведомления">
          <div className="nc-head">
            <b>Уведомления</b>
            {urgent > 0 && <span className="nc-pill urgent">срочных: {urgent}</span>}
            {(items || []).some((x) => !x.read) && <button type="button" className="linkbtn nc-readall" onClick={() => read()}>прочитать все</button>}
          </div>
          <div className="seg nc-tabs" role="tablist" aria-label="Вид уведомлений">
            <button type="button" role="tab" aria-selected={kind === "action"} className={kind === "action" ? "on" : ""} onClick={() => setKind("action")}>Требуют действия{c.unread ? ` · ${c.unread}` : ""}</button>
            <button type="button" role="tab" aria-selected={kind === "info"} className={kind === "info" ? "on" : ""} onClick={() => setKind("info")}>К сведению{c.info ? ` · ${c.info}` : ""}</button>
          </div>
          <div className="nc-list">
            {err && <div className="nc-empty" role="alert">Не удалось загрузить уведомления. <button type="button" className="linkbtn" onClick={load}>Повторить</button></div>}
            {!err && items === null && <div className="nc-empty st-loading" role="status" aria-busy="true">Загрузка…</div>}
            {!err && items?.length === 0 && <div className="nc-empty">{kind === "action" ? "Ничего не ждёт вашего действия. Задачи — в «Мои задачи»." : "За 30 дней сведений нет."}</div>}
            {items && groups(items).map((g) => {
              if (g.items.length === 1) return row(g.items[0]);
              const unread = g.items.filter((x) => !x.read).map((x) => x.id);
              const shownItems = wide[g.key] ? g.items : g.items.slice(0, 2);
              return (
                <div key={g.key} className="nc-group">
                  <div className="nc-ghead"><b>Сделка {g.items[0].deal_number || ""}</b><span className="muted"> · {g.items.length} уведомл.{unread.length ? `, непрочитанных ${unread.length}` : ""}</span>
                    {unread.length > 0 && <button type="button" className="linkbtn" onClick={() => read(unread)}>прочитать по сделке</button>}</div>
                  {shownItems.map(row)}
                  {g.items.length > 2 && <button type="button" className="linkbtn nc-gmore" onClick={() => setWide({ ...wide, [g.key]: !wide[g.key] })}>{wide[g.key] ? "свернуть" : `ещё ${g.items.length - 2}`}</button>}
                </div>);
            })}
          </div>
          {digest && (
            <label className="nc-digest">
              <input type="checkbox" checked={digest.digest} onChange={(e) => toggleDigest(e.target.checked)} />
              <span>Утренняя сводка на почту в {digest.digest_time || `${digest.digest_hour}:00`} МСК — что ждёт действия, срочное первым{digest.email ? ` (${digest.email})` : ""}</span>
            </label>
            )}
          {digest && (
            <label className="nc-digest">
              <input type="checkbox" checked={digest.task_email !== false} onChange={(e) => toggleTaskEmail(e.target.checked)} />
              <span>Дублировать на почту новые задачи и поручения, смену срока и выполнение{digest.email ? ` (${digest.email})` : ""}</span>
            </label>
          )}
          {digest?.reminders && (
            <div className="nc-rem">
              <button type="button" className="linkbtn" aria-expanded={remOpen} onClick={() => setRemOpen(!remOpen)}>Напоминания о сроках задач и поручений {remOpen ? "▴" : "▾"}</button>
              {remOpen && (() => { const r = digest.reminders!; return <div className="nc-rem-body">
                <div className="nc-rem-row">{REM_KINDS.map(([k, t]) => <label key={k}><input type="checkbox" checked={!!r[k]} onChange={(e) => setRem({ [k]: e.target.checked })} /> {t}</label>)}</div>
                <div className="nc-rem-row">
                  <label><input type="checkbox" checked={r.popups} onChange={(e) => setRem({ popups: e.target.checked })} /> всплывающие окна</label>
                  <label><input type="checkbox" checked={r.sound} onChange={(e) => setRem({ sound: e.target.checked })} /> звук</label>
                  <label><input type="checkbox" checked={r.email} onChange={(e) => setRem({ email: e.target.checked })} /> на почту (за день, просрочка, свои)</label></div>
                <div className="nc-rem-row">Тихие часы: с <input type="time" aria-label="Тихие часы с" value={r.quiet_from} onChange={(e) => setRem({ quiet_from: e.target.value })} />
                  до <input type="time" aria-label="Тихие часы до" value={r.quiet_to} onChange={(e) => setRem({ quiet_to: e.target.value })} />
                  {(r.quiet_from || r.quiet_to) && <button type="button" className="linkbtn" onClick={() => setRem({ quiet_from: "", quiet_to: "" })}>убрать</button>}</div>
                <div className="muted">В тихие часы окна откладываются до их окончания. Наблюдателям приходит только просрочка.</div>
                {digest.wechat && (() => { const w = digest.wechat!; return <div className="nc-rem-row nc-wx">
                  <label><input type="checkbox" checked={w.on} onChange={(e) => setWx({ on: e.target.checked })} /> дублировать в WeChat</label>
                  <label>если не прочитано за <select aria-label="Задержка WeChat" value={w.delay} disabled={!w.on} onChange={(e) => setWx({ delay: Number(e.target.value) })}>
                    {w.delays.map((d) => <option key={d} value={d}>{d === 0 ? "сразу" : `${d} мин`}</option>)}</select></label>
                  <button type="button" className="linkbtn" disabled={!w.on} onClick={testWx}>проверить</button>
                  <span className="muted">{!w.connected ? "WeCom ещё не подключён на сервере" : !w.linked ? "в вашей карточке нет WeCom ID — обратитесь к администратору" : "только вид события и срок, без названий и сумм; просрочка — сразу"}</span>
                  {wxNote && <span className="muted">{wxNote}</span>}</div>; })()}
              </div>; })()}
            </div>
          )}
        </div>)}
    </div>
  );
}
