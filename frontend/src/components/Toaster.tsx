import { useEffect, useState } from "react";
import { dismissToast, subscribeToasts, toast, type Toast } from "../toast";

/** D-224: область сообщений нового вида — внизу справа (на телефоне — внизу по центру), читается экранным диктором. */
export default function Toaster() {
  const [items, setItems] = useState<Toast[]>([]);
  useEffect(() => subscribeToasts(setItems), []);
  const undo = async (t: Toast) => {
    dismissToast(t.id);
    try { await t.undo?.(); toast("Отменено"); } catch (e) { toast(`Не удалось отменить: ${(e as Error).message}`, { tone: "err" }); }
  };
  return (
    <div className="tst-area" role="status" aria-live="polite">
      {items.map((t) => (
        <div key={t.id} className={`tst${t.tone === "err" ? " err" : ""}`}>
          <span className="tst-text">{t.text}</span>
          {t.undo && <button type="button" className="tst-undo" onClick={() => undo(t)}>Отменить</button>}
          <button type="button" className="tst-x" aria-label="Закрыть сообщение" onClick={() => dismissToast(t.id)}>×</button>
        </div>))}
    </div>);
}
