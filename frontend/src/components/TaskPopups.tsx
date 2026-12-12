import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { confirmLeave } from "../unsaved";

/** Всплывающие окна о задачах и поручениях (этап A): новая задача, наблюдение, смена срока, выполнение.
 *  Опрос раз в 20 с; окно закрывается, отмечается прочитанным или откладывается — в колокольчике уведомление остаётся. */
type Pop = { id: string; at: string | null; event: string; event_title: string; text: string; url: string | null; deal_number: string; level: string };
type Resp = { total: number; items: Pop[] };

const POLL_MS = 20000;

// короткий тихий сигнал без файла (Web Audio); браузер может не дать звук до первого действия на странице
function beep() {
  try {
    const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    const ctx = new Ctx();
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 880; g.gain.value = 0.06;
    o.connect(g); g.connect(ctx.destination);
    o.start(); o.stop(ctx.currentTime + 0.18);
    o.onended = () => { ctx.close().catch(() => undefined); };
  } catch { /* звук недоступен */ }
}

export default function TaskPopups() {
  const [d, setD] = useState<Resp>({ total: 0, items: [] });
  const [snoozeFor, setSnoozeFor] = useState<string>("");
  const seen = useRef<Set<string>>(new Set());
  const sound = useRef(false);
  const first = useRef(true);   // окна, уже ждавшие при входе, — без звука (звук — по личной настройке)
  const nav = useNavigate();
  const loc = useLocation();
  // «свернуть» — окна не перекрывают экран, остаётся плашка с числом; выбор запоминается (localStorage)
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("gsho.popups") === "collapsed");
  const collapse = (v: boolean) => { setCollapsed(v); localStorage.setItem("gsho.popups", v ? "collapsed" : ""); };
  const apply = (r: Resp) => {
    setD(r);
    // вкладка свёрнута — дублируем системным уведомлением браузера (если сотрудник разрешил)
    const fresh = r.items.filter((x) => !seen.current.has(x.id));
    fresh.forEach((x) => seen.current.add(x.id));
    if (fresh.length && sound.current && !first.current) beep();
    first.current = false;
    if (fresh.length && document.hidden && "Notification" in window && Notification.permission === "granted") {
      fresh.slice(0, 3).forEach((x) => { try { new Notification(x.event_title, { body: x.text, tag: x.id }); } catch { /* браузер запретил */ } });
    }
  };
  const poll = () => api.bg<Resp>("/api/notifications/popups").then(apply).catch(() => undefined);
  useEffect(() => {
    api.bg<{ reminders?: { sound?: boolean } }>("/api/notifications/settings").then((r) => { sound.current = !!r.reminders?.sound; }).catch(() => undefined);
    const upd = (e: Event) => { sound.current = !!(e as CustomEvent<{ sound?: boolean }>).detail?.sound; };
    window.addEventListener("gsho:notify-settings", upd);
    poll();
    const t = setInterval(poll, POLL_MS);
    const vis = () => { if (!document.hidden) poll(); };
    document.addEventListener("visibilitychange", vis);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", vis); window.removeEventListener("gsho:notify-settings", upd); };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const act = (ids: string[], action: "close" | "read" | "snooze" | "tomorrow", minutes = 60) =>
    api.post<Resp>("/api/notifications/popups", { ids, action, minutes }).then(apply).catch(() => undefined);
  const open = async (x: Pop) => {
    await act([x.id], "read");
    if (x.url && (await confirmLeave())) nav(x.url);
  };
  // окно о задаче, которая уже открыта на экране, не нужно — закрываем (в колокольчике остаётся)
  const here = loc.pathname + loc.search;
  useEffect(() => {
    const cur = d.items.filter((x) => x.url && x.url === here).map((x) => x.id);
    if (cur.length) act(cur, "close");
  }, [here, d.items.map((x) => x.id).join()]);   // eslint-disable-line react-hooks/exhaustive-deps
  const shown = d.items.filter((x) => x.url !== here);
  if (!shown.length) return null;
  if (collapsed) return (
    <button type="button" className="tp-pill" title="показать окна о задачах и поручениях" onClick={() => collapse(false)}>
      Новые задачи и сроки: {d.total}</button>);
  const ask = "Notification" in window && Notification.permission === "default";
  return (
    <div className="tp-stack" role="region" aria-label="Новые задачи и поручения">
      {shown.slice(0, 3).map((x) => (
        <div key={x.id} className={`tp-card lv-${x.level}`} role="alert">
          <div className="tp-head"><b>{x.event_title}</b>{x.deal_number && <span className="muted"> · {x.deal_number}</span>}
            <button type="button" className="tp-x" title="закрыть окно (уведомление останется в колокольчике)" aria-label="Закрыть" onClick={() => act([x.id], "close")}>×</button></div>
          <div className="tp-text">{x.text}</div>
          <div className="tp-acts">
            {x.url && <button type="button" className="btn" onClick={() => open(x)}>Открыть</button>}
            <button type="button" className="btn ghost" onClick={() => act([x.id], "read")}>Прочитано</button>
            {snoozeFor === x.id
              ? <><button type="button" className="btn ghost" onClick={() => { setSnoozeFor(""); act([x.id], "snooze", 15); }}>15 мин</button>
                <button type="button" className="btn ghost" onClick={() => { setSnoozeFor(""); act([x.id], "snooze", 60); }}>1 час</button>
                <button type="button" className="btn ghost" title="окно и уведомление вернутся завтра в 9:00 МСК" onClick={() => { setSnoozeFor(""); act([x.id], "tomorrow"); }}>На завтра</button></>
              : <button type="button" className="btn ghost" onClick={() => setSnoozeFor(x.id)}>Отложить</button>}
          </div>
        </div>))}
      {<div className="tp-foot">
        {d.total > Math.min(3, shown.length) && <span className="muted">ещё {d.total - Math.min(3, shown.length)}</span>}
        <button type="button" className="btn ghost" title="окна не будут перекрывать экран; новые — в плашке и колокольчике" onClick={() => collapse(true)}>Свернуть</button>
        {shown.length > 1 && <button type="button" className="btn ghost" title="все окна вернутся завтра в 9:00 МСК" onClick={() => act(shown.map((x) => x.id), "tomorrow")}>Все на завтра</button>}
        {shown.length > 1 && <button type="button" className="btn ghost" onClick={() => act(shown.map((x) => x.id), "close")}>Закрыть все</button>}
        {ask && <button type="button" className="btn ghost" title="показывать окна, даже когда вкладка CRM свёрнута" onClick={() => Notification.requestPermission().catch(() => undefined)}>Уведомления браузера</button>}
      </div>}
    </div>);
}
