import { useState } from "react";
import { api } from "../api";

/** D-232: распознавание договора ИИ. ИИ только предлагает: отмеченные поля переносятся в несохранённую правку карточки,
 *  сохраняет человек обычной кнопкой «Сохранить» — с теми же правами и проверками, что при ручном вводе. */
type Proposal = { field: string; title: string; current: unknown; value: unknown; quote: string; verified: boolean; note: string };
type Res = { file: { id: string; name: string }; ocr_pages: number; chars: number; truncated: boolean; proposals: Proposal[]; recognized_text: string };
type FileRow = { id: string; kind: string; name: string };

const TEXT_KINDS = ["signed_scan", "for_signing", "draft", "edo", "other"];
const READABLE = /\.(docx?|pdf|jpe?g|png|tiff?)$/i;

function show(f: string, v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "да" : "нет";
  if (typeof v === "number") return v.toLocaleString("ru-RU");
  if (/_on$|_from$|_to$/.test(f) && typeof v === "string") return new Date(v).toLocaleDateString("ru-RU");
  if (Array.isArray(v)) {
    if (f === "payment_terms") return v.map((r) => `${r.share_pct != null ? r.share_pct + " %" : (r.amount ?? "").toLocaleString?.("ru-RU")} · ${r.offset_days} дн.`).join("; ");
    if (f === "penalties") return v.map((r) => `${r.rate} (${r.rate_kind})${r.cap_value ? `, не более ${r.cap_value}` : ""}`).join("; ");
    if (f === "performance_terms") return v.map((r) => `${r.title || r.code}: ${r.offset_days} дн.`).join("; ");
    return `${v.length} шт.`;
  }
  if (typeof v === "object") return Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k}: ${String(x)}`).join(", ");
  return String(v);
}

export default function ContractRecognize({ id, files, onApply }: { id: string; files: FileRow[]; onApply: (patch: Record<string, unknown>, n: number) => void }) {
  const usable = files.filter((f) => TEXT_KINDS.includes(f.kind) && READABLE.test(f.name));
  const [fileId, setFileId] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState<Res | null>(null);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const run = () => {
    setBusy(true); setErr("");
    api.post<Res>(`/api/legal/contracts/${id}/recognize`, fileId ? { file_id: fileId } : {})
      .then((r) => { setRes(r); setPick(Object.fromEntries(r.proposals.map((p) => [p.field, p.verified]))); })
      .catch((e) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  const apply = () => {
    if (!res) return;
    const chosen = res.proposals.filter((p) => pick[p.field]);
    onApply(Object.fromEntries(chosen.map((p) => [p.field, p.value])), chosen.length);
    setRes(null);
  };
  if (!usable.length) return <div className="alert info cr-box">Распознать договор ИИ: загрузите на вкладке «Документы» проект, редакцию на подпись или скан (DOC, DOCX, PDF, JPG, PNG).</div>;
  return (
    <div className="alert info cr-box">
      <div className="row cr-head">
        <b>Распознать договор (ИИ)</b>
        {usable.length > 1 && <select value={fileId} onChange={(e) => setFileId(e.target.value)}>
          <option value="">последний: {usable[usable.length - 1].name}</option>
          {usable.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
        </select>}
        <button className="btn ghost" disabled={busy} onClick={run}>{busy ? "Читаю договор…" : res ? "Распознать заново" : "Распознать"}</button>
        <span className="muted cr-hint">ИИ предлагает значения с цитатой из договора; в карточку попадёт только то, что вы отметите и сохраните.</span>
      </div>
      {err && <div className="alert error">{err}</div>}
      {res && (
        <div className="cr-res">
          <div className="muted">Файл «{res.file.name}»{res.ocr_pages ? ` — скан, распознано ${res.ocr_pages} стр.: сверьте с оригиналом` : ""}{res.truncated ? " · договор длинный, прочитано начало" : ""}</div>
          {res.proposals.length === 0 ? <div>Новых значений нет — карточка совпадает с договором или условия не найдены.</div> : (
            <table className="table cr-table">
              <thead><tr><th /><th>Поле</th><th>Сейчас</th><th>В договоре</th><th>Цитата</th></tr></thead>
              <tbody>
                {res.proposals.map((p) => (
                  <tr key={p.field} className={p.verified ? "" : "cr-unverified"}>
                    <td><input type="checkbox" checked={!!pick[p.field]} onChange={(e) => setPick({ ...pick, [p.field]: e.target.checked })} /></td>
                    <td>{p.title}{!p.verified && <div className="badge warn">{p.note || "не подтверждено"}</div>}</td>
                    <td className="muted">{show(p.field, p.current)}</td>
                    <td><b>{show(p.field, p.value)}</b></td>
                    <td className="cr-quote">{p.quote ? `«${p.quote}»` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {res.recognized_text && <details><summary>Распознанный текст скана</summary><pre className="cr-text">{res.recognized_text}</pre></details>}
          <div className="row cr-head">
            {res.proposals.length > 0 && <button className="btn" disabled={!Object.values(pick).some(Boolean)} onClick={apply}>Перенести отмеченные в карточку</button>}
            <button className="btn ghost" onClick={() => setRes(null)}>Закрыть</button>
          </div>
        </div>
      )}
    </div>
  );
}
