import { useEffect, useRef, useState } from "react";
import { api } from "../api";

/** D-239: ИИ переносит требования заказчика из ТЗ клиента в таблицу параметров позиции. Ничего не сохраняет:
 *  отмеченное попадает в несохранённую форму, сохраняет человек обычной кнопкой. */
export type SpecRow = { key: string; name: string; unit: string; current: string };
type Prop = { no: number; name: string; unit: string; current: string; value: string; quote: string; verified: boolean; note: string };
type ExtraP = { name: string; unit: string; value: string; quote: string; verified: boolean; note: string };
type Res = { proposals: Prop[]; extra: ExtraP[]; file: string; recognized_pages: number };
type ClientFile = { id: string; name: string; category: string };
const CAT: Record<string, string> = { client_spec: "ТЗ", tender: "тендер", client_other: "файл клиента" };

export default function SpecAi({ dealId, rows, auto, onApply }: {
  dealId: string; rows: SpecRow[]; auto?: boolean;
  onApply: (reqs: { key: string; value: string }[], extra: { name: string; unit: string; value: string }[]) => void;
}) {
  const [files, setFiles] = useState<ClientFile[] | null>(null);
  const [fileId, setFileId] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState<Res | null>(null);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const upRef = useRef<HTMLInputElement>(null);
  const started = useRef(false);
  useEffect(() => { api.get<ClientFile[]>(`/api/deal-spec/deals/${dealId}/files`).then((f) => { setFiles(f); if (f[0]) setFileId(f[0].id); }).catch(() => setFiles([])); }, [dealId]);

  const run = async (upload?: File) => {
    setBusy(true); setErr("");
    const list = rows.map((r, i) => ({ no: i + 1, name_ru: r.name, unit: r.unit, customer_requirement_ru: r.current }));
    try {
      const r = await api.upload<Res>(`/api/deal-spec/deals/${dealId}/requirements`, upload || null, { attachment_id: upload ? "" : fileId, rows: JSON.stringify(list) });
      setRes(r);
      setPick(Object.fromEntries([...r.proposals.map((p) => [`r${p.no}`, p.verified]), ...r.extra.map((x, i) => [`x${i}`, x.verified])]));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  // сделка только что заведена с ТЗ — разбираем сразу, один раз
  useEffect(() => { if (auto && !started.current && files && files.length && rows.length) { started.current = true; void run(); } }, [auto, files, rows.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const apply = () => {
    if (!res) return;
    const reqs = res.proposals.filter((p) => pick[`r${p.no}`]).map((p) => ({ key: rows[p.no - 1]?.key, value: p.value, quote: p.quote, file: res.file })).filter((x) => x.key);
    const extra = res.extra.filter((_, i) => pick[`x${i}`]).map((x) => ({ name: x.name, unit: x.unit, value: x.value, quote: x.quote, file: res.file }));
    onApply(reqs as { key: string; value: string }[], extra);
    setRes(null);
  };
  const n = res ? res.proposals.length + res.extra.length : 0;
  return (
    <div className="alert info cr-box">
      <div className="row cr-head">
        <b>Требования из ТЗ клиента (ИИ)</b>
        {files && files.length > 0 && <select value={fileId} onChange={(e) => setFileId(e.target.value)} aria-label="Файл клиента">
          {files.map((f) => <option key={f.id} value={f.id}>{f.name} · {CAT[f.category] || f.category}</option>)}</select>}
        {files && files.length > 0 && <button type="button" className="btn ghost" disabled={busy || !rows.length} onClick={() => run()}>{busy ? "Читаю ТЗ…" : res ? "Распознать заново" : "Заполнить из ТЗ"}</button>}
        <button type="button" className="btn ghost" disabled={busy} onClick={() => upRef.current?.click()}>{files && files.length ? "Другой файл…" : "Загрузить ТЗ…"}</button>
        <input ref={upRef} type="file" hidden accept=".pdf,.doc,.docx,.xlsx,.xls,.csv,.jpg,.jpeg,.png,.tif,.tiff" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void run(f); }} />
        <span className="muted cr-hint">ИИ переносит требования из ТЗ в столбец «Требование клиента»; в форму попадёт только отмеченное, сохраняете вы.</span>
      </div>
      {err && <div className="alert error">{err}</div>}
      {res && (
        <div className="cr-res">
          <div className="muted">Файл «{res.file}»{res.recognized_pages ? ` — скан, распознано ${res.recognized_pages} стр.: сверьте с оригиналом` : ""}</div>
          {n === 0 ? <div>Новых требований нет — таблица уже совпадает с ТЗ или требования не найдены.</div> : (
            <table className="table cr-table">
              <thead><tr><th /><th>Параметр</th><th>Сейчас</th><th>В ТЗ</th><th>Цитата</th></tr></thead>
              <tbody>
                {res.proposals.map((p) => (
                  <tr key={`r${p.no}`} className={p.verified ? "" : "cr-unverified"}>
                    <td><input type="checkbox" checked={!!pick[`r${p.no}`]} onChange={(e) => setPick({ ...pick, [`r${p.no}`]: e.target.checked })} /></td>
                    <td>{p.name}{p.unit && p.unit !== "—" ? `, ${p.unit}` : ""}{!p.verified && <div className="badge warn">{p.note || "не подтверждено"}</div>}</td>
                    <td className="muted">{p.current || "—"}</td><td><b>{p.value}</b></td>
                    <td className="cr-quote">{p.quote ? `«${p.quote}»` : "—"}</td>
                  </tr>))}
                {res.extra.map((x, i) => (
                  <tr key={`x${i}`} className={x.verified ? "" : "cr-unverified"}>
                    <td><input type="checkbox" checked={!!pick[`x${i}`]} onChange={(e) => setPick({ ...pick, [`x${i}`]: e.target.checked })} /></td>
                    <td>{x.name}{x.unit ? `, ${x.unit}` : ""} <span className="badge">новая строка</span>{!x.verified && <div className="badge warn">{x.note || "не подтверждено"}</div>}</td>
                    <td className="muted">—</td><td><b>{x.value}</b></td>
                    <td className="cr-quote">{x.quote ? `«${x.quote}»` : "—"}</td>
                  </tr>))}
              </tbody>
            </table>)}
          <div className="row cr-head">
            {n > 0 && <button type="button" className="btn" disabled={!Object.values(pick).some(Boolean)} onClick={apply}>Перенести отмеченные в таблицу</button>}
            <button type="button" className="btn ghost" onClick={() => setRes(null)}>Закрыть</button>
          </div>
        </div>)}
    </div>
  );
}
