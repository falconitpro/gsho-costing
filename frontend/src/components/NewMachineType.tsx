import { useEffect, useState } from "react";
import { api, type ApiError } from "../api";
import { toast } from "../toast";

type Similar = { id: string; name: string; code: string; status: string };
type Made = { id: string; name: string; status: string; type_id: string };

/** D-352: нужного типа нет в каталоге — заявка ЗГД: раздел, название, назначение, обоснование и файл ТЗ (в сделке). */
export default function NewMachineType({ dealId, positionId, itemId, name = "", onDone, onPick, onCancel }: { dealId?: string; positionId?: string; itemId?: string; name?: string;
  onDone: (r: Made) => void; onPick?: (name: string) => void; onCancel: () => void }) {
  const [secs, setSecs] = useState<{ id: string; code: string; name: string; archived?: boolean }[]>([]);
  const [f, setF] = useState({ section_id: "", name, purpose: "", justification: "" });
  const [file, setFile] = useState<File | null>(null);
  const [att, setAtt] = useState("");
  const [near, setNear] = useState<Similar[]>([]);
  const [asked, setAsked] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.get<typeof secs>("/api/refs/machine-sections").then((r) => setSecs(r.filter((s) => !s.archived))).catch(() => setSecs([])); }, []);
  useEffect(() => {
    setAsked(false);
    const n = f.name.trim();
    if (n.length < 2) { setNear([]); return; }
    let live = true;
    const t = setTimeout(() => api.get<Similar[]>(`/api/machine-type-requests/similar?name=${encodeURIComponent(n)}`).then((r) => { if (live) setNear(r); }).catch(() => undefined), 300);
    return () => { live = false; clearTimeout(t); };
  }, [f.name]);
  const ready = f.section_id && f.name.trim() && f.purpose.trim() && f.justification.trim();
  const send = async () => {
    setBusy(true); setErr("");
    try {
      let attachment_id = att;
      if (file && dealId && !att) {
        attachment_id = (await api.upload<{ id: string }>(`/api/deals/${dealId}/documents`, file, { category: "client_spec", comment: "к заявке на новый тип машины" })).id;
        setAtt(attachment_id);
      }
      const r = await api.post<Made>("/api/machine-type-requests", { ...f, deal_id: dealId || null, position_id: positionId || null, item_id: itemId || null, attachment_id: attachment_id || null, confirm_new: asked });
      toast(r.status === "approved" ? `Тип «${r.name}» утверждён` : `Тип «${r.name}» отправлен ЗГД на утверждение`);
      onDone(r);
    } catch (e) {
      const d = (e as ApiError).detail as { similar?: Similar[] } | undefined;
      if (d?.similar) { setNear(d.similar); setAsked(true); setErr("Проверьте похожие типы. Если ни один не подходит, отправьте ещё раз."); }
      else setErr((e as Error).message);
    } finally { setBusy(false); }
  };
  const upd = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="card mt-new" role="group" aria-label="Новый тип машины">
      <b>Новый тип машины — на утверждение ЗГД</b>
      <div className="grid cols-2">
        <label className="f">Раздел<select value={f.section_id} onChange={upd("section_id")}><option value="">— выберите —</option>{secs.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
        <label className="f">Название<input value={f.name} onChange={upd("name")} /></label>
        <label className="f">Назначение<textarea rows={2} value={f.purpose} placeholder="что делает машина" onChange={upd("purpose")} /></label>
        <label className="f">Обоснование<textarea rows={2} value={f.justification} placeholder="почему не подходят типы каталога" onChange={upd("justification")} /></label>
        {dealId && <label className="f">Файл ТЗ (необязательно)<input type="file" onChange={(e) => { setFile(e.target.files?.[0] || null); setAtt(""); }} /></label>}
      </div>
      {near.length > 0 && <p className="muted">Похожие в каталоге: {near.map((x, i) => <span key={x.id}>{i > 0 && ", "}{onPick ? <button type="button" className="link-btn" onClick={() => onPick(x.name)}>{x.name}</button> : x.name}{x.status === "pending" && " (на утверждении)"}</span>)}</p>}
      {err && <div className="alert error">{err}</div>}
      <div className="row"><button type="button" className="btn" disabled={!ready || busy} onClick={send}>{asked ? "Похожие не подходят, отправить" : "Отправить ЗГД"}</button>
        <button type="button" className="btn ghost" onClick={onCancel}>Отмена</button></div>
    </div>);
}
