import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { confirmLeave } from "../unsaved";

/** Всплывающие окна о задачах и поручениях (этап A): новая задача, наблюдение, смена срока, выполнение.
 *  Опрос раз в 20 с; окно закрывается, отмечается прочитанным или откладывается — в колокольчике уведомление остаётся. */
type Pop = { id: string; at: string | null; event: string; event_title: string; text: string; url: string | null; deal_number: string; level: string };
type Resp = { total: number; items: Pop[] };

const POLL_MS = 20000;

export default function TaskPopups() {
  const [d, setD] = useState<Resp>({ total: 0, items: [] });
  const [snoozeFor, setSnoozeFor] = useState<string>("");
  const seen = useRef<Set<string>>(new Set());
  const nav = useNavigate();
  const apply = (r: Resp) => {
    setD(r);
    // вкладка свёрнута — дублируем системным уведомлением браузера (если сотрудник разрешил)
    const fresh = r.items.filter((x) => !seen.current.has(x.id));
    fresh.forEach((x) => seen.current.add(x.id));
    if (fresh.length && document.hidden && "Notification" in window && Notification.permission === "granted") {
      fresh.slice(0, 3).forEach((x) => { try { new Notification(x.event_title, { body: x.text, tag: x.id }); } catch { /* браузер запретил */ } });
    }
  };
  const poll = () => api.bg<Resp>("/api/notifications/popups").then(apply).catch(() => undefined);
  useEffect(() => {
    poll();
    const t = setInterval(poll, POLL_MS);
    const vis = () => { if (!document.hidden) poll(); };
    document.addEventListener("visibilitychange", vis);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", vis); };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const act = (ids: string[], action: "close" | "read" | "snooze", minutes = 60) =>
    api.post<Resp>("/api/notifications/popups", { ids, action, minutes }).then(apply).catch(() => undefined);
  const open = async (x: Pop) => {
    await act([x.id], "read");
    if (x.url && (await confirmLeave())) nav(x.url);
  };
  if (!d.items.length) return null;
  const ask = "Notification" in window && Notification.permission === "default";
  return (
    <div className="tp-stack" role="region" aria-label="Новые задачи и поручения">
      {d.items.map((x) => (
        <div key={x.id} className={`tp-card lv-${x.level}`} role="alert">
          <div className="tp-head"><b>{x.event_title}</b>{x.deal_number && <span className="muted"> · {x.deal_number}</span>}
            <button type="button" className="tp-x" title="закрыть окно (уведомление останется в колокольчике)" aria-label="Закрыть" onClick={() => act([x.id], "close")}>×</button></div>
          <div className="tp-text">{x.text}</div>
          <div className="tp-acts">
            {x.url && <button type="button" className="btn" onClick={() => open(x)}>Открыть</button>}
            <button type="button" className="btn ghost" onClick={() => act([x.id], "read")}>Прочитано</button>
            {snoozeFor === x.id
              ? <><button type="button" className="btn ghost" onClick={() => { setSnoozeFor(""); act([x.id], "snooze", 15); }}>15 мин</button>
                <button type="button" className="btn ghost" onClick={() => { setSnoozeFor(""); act([x.id], "snooze", 60); }}>1 час</button></>
              : <button type="button" className="btn ghost" onClick={() => setSnoozeFor(x.id)}>Отложить</button>}
          </div>
        </div>))}
      {(d.total > d.items.length || d.items.length > 1 || ask) && <div className="tp-foot">
        {d.total > d.items.length && <span className="muted">ещё {d.total - d.items.length} в колокольчике</span>}
        {d.items.length > 1 && <button type="button" className="btn ghost" onClick={() => act(d.items.map((x) => x.id), "close")}>Закрыть все</button>}
        {ask && <button type="button" className="btn ghost" title="показывать окна, даже когда вкладка CRM свёрнута" onClick={() => Notification.requestPermission().catch(() => undefined)}>Уведомления браузера</button>}
      </div>}
    </div>);
}
