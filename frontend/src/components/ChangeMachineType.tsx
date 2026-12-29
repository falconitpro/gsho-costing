import { useEffect, useState } from "react";
import { api, type ApiError } from "../api";
import type { Position } from "../types";
import { toast } from "../toast";
import MachineTypeSelect, { type MType } from "./MachineTypeSelect";
import NewMachineType from "./NewMachineType";

/** D-352: выбрать или сменить тип позиции. После начала техпроработки сервер просит основание и отправляет заявку ЗГД. */
export default function ChangeMachineType({ dealId, position, onDone, onCancel }: { dealId: string; position: Position; onDone: () => void; onCancel: () => void }) {
  const [types, setTypes] = useState<MType[]>([]);
  const [name, setName] = useState("");
  const [reason, setReason] = useState("");
  const [need, setNeed] = useState("");
  const [err, setErr] = useState("");
  const [fresh, setFresh] = useState(false);
  useEffect(() => { api.get<MType[]>("/api/refs/machine-types").then(setTypes).catch((e) => setErr((e as Error).message)); }, []);
  const save = async () => {
    setErr("");
    try {
      const r = await api.post<{ request: { status: string } | null }>(`/api/deals/${dealId}/positions/${position.id}/machine-type`, { machine_type_id: types.find((t) => t.name === name)?.id, reason });
      toast(r.request && r.request.status !== "approved" ? "Отправлено ЗГД. До решения действует прежний тип" : `Тип машины: ${name}`);
      onDone();
    } catch (e) {
      const d = (e as ApiError).detail as { needs_reason?: boolean; started?: string } | undefined;
      if (d?.needs_reason && !need) setNeed(d.started || "работа начата"); else setErr((e as Error).message);
    }
  };
  if (fresh) return <NewMachineType dealId={dealId} positionId={position.id} name={position.type_block ? position.client_type_text || "" : ""} onDone={onDone} onPick={(n) => { setName(n); setFresh(false); }} onCancel={() => setFresh(false)} />;
  return (
    <div className="card mt-new" role="group" aria-label="Тип машины позиции">
      <b>{position.machine_type ? `Сменить тип: ${position.machine_type}` : "Выбрать тип машины"}</b>
      {position.client_type_text && <div className="muted">В ТЗ клиента: «{position.client_type_text}»</div>}
      <label className="f">Тип из каталога<MachineTypeSelect types={types} value={name} onChange={setName} /></label>
      {need && <label className="f">Основание ({need}, решает ЗГД)<textarea rows={2} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} /></label>}
      {err && <div className="alert error">{err}</div>}
      <div className="row"><button type="button" className="btn" disabled={!name || (!!need && reason.trim().length < 5)} onClick={save}>{need ? "Отправить ЗГД" : "Сохранить"}</button>
        <button type="button" className="btn ghost" onClick={() => setFresh(true)}>Предложить новый тип</button>
        <button type="button" className="btn ghost" onClick={onCancel}>Отмена</button></div>
    </div>);
}
