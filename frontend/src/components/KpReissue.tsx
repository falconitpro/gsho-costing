import type { KpPeople } from "./useKpPeople";
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import "./KpReissue.css";

type Copy = { id: string; at: string; source: string; old: string; word: string; pdf: string };
type Preview = { thumbnail: string; preview_hash: string; source: string; active: boolean; verified: boolean; pdf: string;
  prices: { name: string; amount: number; currency: string }[] };

export default function KpReissue({ dealId, onDone, people, valid }: {people: KpPeople; valid: boolean; dealId: string; onDone: () => void}) {
  const url = "/api/deals/" + dealId + "/kp/reissue";
  const dialog = useRef<HTMLDialogElement>(null);
  const [copies, setCopies] = useState<Copy[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let live = true;
    api.get<Copy[]>(url+"s").then(rows => { if (live) setCopies(rows); }).catch(() => {
      if (live) setNotice("Не удалось загрузить историю перевыпусков.");
    });
    return () => { live = false; };
  }, [url]);
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.pdf); }, [preview]);

  async function show() {
    setError(""); setNotice(""); setBusy(true);
    dialog.current?.showModal();
    try {
      const data = await api.post<Preview>(url, {people});
      if (!dialog.current?.open) return;
      const bytes = Uint8Array.from(atob(data.pdf), c => c.charCodeAt(0));
      setPreview({...data, pdf: URL.createObjectURL(new Blob([bytes], {type:"application/pdf"}))});
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function save() {
    if (!preview || busy) return;
    setError(""); setBusy(true);
    try {
      const result = await api.post<{history: Copy[]; active: boolean}>(url, {people, preview_hash: preview.preview_hash});
      setCopies(result.history);
      setNotice(result.active ? "Новое КП готово к отправке. Прежний файл сохранён." : "Копия сохранена. Основное КП не изменено.");
      dialog.current?.close(); onDone();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return <>
    <button className="btn secondary" disabled={busy || !valid} onClick={show}>Перевыпустить на новом бланке</button>
    {notice && <span role="status">{notice}</span>}
    {copies.length > 0 && <details className="kp-copies" open={!!notice}>
      <summary>История перевыпусков ({copies.length})</summary>
      {copies.map(c => <div className="row" key={c.id}>
        <span>{new Date(c.at).toLocaleString("ru-RU")} · {c.source}</span>
        <a href={c.old}>Прежний Word</a><a href={c.word}>Новый Word</a><a href={c.pdf}>Новый PDF</a>
      </div>)}
    </details>}
    <dialog ref={dialog} className="kp-reissue" aria-label="Перевыпуск КП" onClose={() => setPreview(null)}
      onCancel={e => { if (busy && preview) e.preventDefault(); }}>
      <header><div><small>КОММЕРЧЕСКОЕ ПРЕДЛОЖЕНИЕ</small><h2>Перевыпуск на новом бланке</h2></div>
        <button className="btn secondary" disabled={busy && !!preview} onClick={() => dialog.current?.close()}>Закрыть</button></header>
      {busy && !preview && <p role="status">Готовим PDF и проверяем условия…</p>}
      {preview && <>
        <div className="kp-review">
          <strong>{preview.source}</strong>
          {preview.prices.map((p,i) => <span key={i}>{p.name}: <b>{p.amount.toLocaleString("ru-RU", {maximumFractionDigits: 2})} {p.currency}</b> без НДС</span>)}
          <a href={preview.pdf} target="_blank" rel="noreferrer">Весь документ · PDF</a>
        </div>
        <p>Контакт: {people.contact} · Подписант: {people.signer}</p>
        <p>{preview.verified ? "Суммы, валюта и основные условия сверены." : "Для старого КП нет снимка условий. Сравните цены и условия с прежним файлом вручную."} Проверьте дату и срок действия.</p>
        {preview.thumbnail ? <div className="kp-first-page"><img alt="Первая страница нового КП" src={"data:image/png;base64,"+preview.thumbnail} /></div>
          : <p>Для проверки откройте полный PDF.</p>}
      </>}
      {error && <p role="alert">{error}</p>}
      {preview && <footer><span>{preview.active ? "Новый файл станет основным." : "Сохранится отдельная копия."} Прежний Word останется в истории. Письмо не отправится.</span>
        <button className="btn" disabled={busy || !!error} onClick={save}>{busy ? "Сохраняем…" : preview.active ? "Перевыпустить КП" : "Сохранить копию"}</button></footer>}
    </dialog>
  </>;
}
