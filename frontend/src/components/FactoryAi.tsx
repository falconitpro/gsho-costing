import { useEffect, useRef, useState } from "react";
import { api } from "../api";

/** ИИ как инструмент: черновик сверки ответа завода с требованиями клиента. Ничего не сохраняет и ничего не отмечает сам:
 *  человек проверяет каждую строку, отмечает нужные, переносит в форму и сохраняет обычной кнопкой. */
export type FactoryRow = { key: string; name: string; unit: string; requirement: string; current: string };
type Prop = { no: number; name: string; requirement: string; status: string; status_ru: string; value: string; quote: string; reason: string; verified: boolean; note: string };
type Res = { proposals: Prop[]; missing: { no: number; name: string; requirement: string }[]; file: string; recognized_pages: number };
type DealFile = { id: string; name: string; category: string };

export default function FactoryAi({ dealId, rows, onApply }: {
  dealId: string; rows: FactoryRow[];
  onApply: (items: { key: string; value: string; comment: string }[]) => void;
}) {
  const [files, setFiles] = useState<DealFile[] | null>(null);
  const [fileId, setFileId] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState<Res | null>(null);
  const [pick, setPick] = useState<Record<number, boolean>>({});
  const upRef = useRef<HTMLInputElement>(null);
  useEffect(() => { api.get<DealFile[]>(`/api/deal-spec/deals/${dealId}/factory-files`).then((f) => { setFiles(f); if (f[0]) setFileId(f[0].id); }).catch(() => setFiles([])); }, [dealId]);
  const withReq = rows.filter((r) => r.requirement.trim());

  const run = async (upload?: File) => {
    setBusy(true); setErr("");
    const list = rows.map((r, i) => ({ no: i + 1, name_ru: r.name, unit: r.unit, requirement: r.requirement }));
    try {
      const r = await api.upload<Res>(`/api/deal-spec/deals/${dealId}/factory-check`, upload || null, { attachment_id: upload ? "" : fileId, rows: JSON.stringify(list) });
      setRes(r); setPick({});   // ничего не отмечено заранее: решение за человеком
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const apply = () => {
    if (!res) return;
    const items = res.proposals.filter((p) => pick[p.no]).map((p) => ({ key: rows[p.no - 1]?.key, value: p.value, quote: p.quote, file: res.file,
      comment: `${p.status_ru[0].toUpperCase()}${p.status_ru.slice(1)}${p.reason ? `: ${p.reason}` : ""}` })).filter((x) => x.key);
    onApply(items as { key: string; value: string; comment: string }[]);
    setRes(null);
  };
  return (
    <div className="alert info cr-box">
      <div className="row cr-head">
        <b>Сверка с ответом завода (черновик ИИ)</b>
        {files && files.length > 0 && <select value={fileId} onChange={(e) => setFileId(e.target.value)} aria-label="Ответ завода">
          {files.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select>}
        {files && files.length > 0 && <button type="button" className="btn ghost" disabled={busy || !withReq.length} onClick={() => run()}>{busy ? "Сверяю…" : res ? "Сверить заново" : "Сверить"}</button>}
        <button type="button" className="btn ghost" disabled={busy || !withReq.length} onClick={() => upRef.current?.click()}>{files && files.length ? "Другой файл…" : "Загрузить ответ завода…"}</button>
        <input ref={upRef} type="file" hidden accept=".pdf,.doc,.docx,.xlsx,.xls,.csv,.eml,.jpg,.jpeg,.png,.tif,.tiff" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void run(f); }} />
        <span className="muted cr-hint">{withReq.length ? "ИИ предлагает значение завода и статус по каждому требованию. Проверку и решение делаете вы: в форму попадут только отмеченные строки, сохраняете вы." : "Сначала заполните столбец «Требование клиента»."}</span>
      </div>
      {err && <div className="alert error">{err}</div>}
      {res && (
        <div className="cr-res">
          <div className="muted">Файл «{res.file}»{res.recognized_pages ? ` — распознано со скана ${res.recognized_pages} стр.: сверьте с оригиналом` : ""}</div>
          {res.missing.length > 0 && <div className="alert warn">ИИ не ответил по {res.missing.length} требованиям — проверьте вручную: {res.missing.map((m) => m.name || `строка ${m.no}`).join("; ")}</div>}
          {res.proposals.length > 0 && (
            <table className="table cr-table">
              <thead><tr><th /><th>Параметр и требование</th><th>Статус (черновик)</th><th>Значение завода</th><th>Цитата из ответа</th></tr></thead>
              <tbody>
                {res.proposals.map((p) => (
                  <tr key={p.no} className={p.verified && p.status !== "ok" ? "" : "cr-unverified"}>
                    <td><input type="checkbox" aria-label={`Перенести: ${p.name}`} checked={!!pick[p.no]} onChange={(e) => setPick({ ...pick, [p.no]: e.target.checked })} /></td>
                    <td>{p.name}<div className="muted">{p.requirement}</div></td>
                    <td><b>{p.status_ru}</b>{p.reason && <div className="muted">{p.reason}</div>}{p.note && <div className="badge warn">{p.note}</div>}</td>
                    <td>{p.value || "—"}{rows[p.no - 1]?.current ? <div className="muted">сейчас: {rows[p.no - 1].current}</div> : null}</td>
                    <td className="cr-quote">{p.quote ? `«${p.quote}»` : "—"}</td>
                  </tr>))}
              </tbody>
            </table>)}
          <div className="row cr-head">
            {res.proposals.length > 0 && <button type="button" className="btn" disabled={!Object.values(pick).some(Boolean)} onClick={apply}>Перенести отмеченные в форму</button>}
            <button type="button" className="btn ghost" onClick={() => setRes(null)}>Закрыть</button>
          </div>
        </div>)}
    </div>
  );
}
