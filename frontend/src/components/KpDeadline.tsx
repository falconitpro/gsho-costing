/** Срок, до которого клиент принимает наше КП: дата, время (МСК), площадка и номер закупки; правка — до результата сделки. */
import { useState } from "react";
import { api, fmtDate } from "../api";
import { Countdown } from "./DealsTable";

type D = { id: string; kp_due: string | null; kp_due_time?: string; tender_platform?: string; tender_number?: string; status: string };

export default function KpDeadline({ deal, canEdit, onSaved }: { deal: D; canEdit: boolean; onSaved: () => void }) {
  const [edit, setEdit] = useState(false);
  const [v, setV] = useState({ kp_due: deal.kp_due || "", kp_due_time: deal.kp_due_time || "", tender_platform: deal.tender_platform || "", tender_number: deal.tender_number || "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const tail = [deal.tender_platform, deal.tender_number && `№ ${deal.tender_number}`].filter(Boolean).join(" · ");
  const save = async () => {
    setBusy(true); setErr("");
    try {
      await api.patch(`/api/deals/${deal.id}/kp-deadline`, { ...v, kp_due: v.kp_due || null, kp_due_time: v.kp_due ? v.kp_due_time : "" });
      setEdit(false); onSaved();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  if (!edit) return <span className="kpd">
    {" · "}приём КП до {deal.kp_due ? <b>{fmtDate(deal.kp_due)}{deal.kp_due_time ? ` ${deal.kp_due_time} МСК` : ""}</b> : "не указан"}
    {deal.kp_due && deal.status !== "kp_sent" && <> <Countdown on={deal.kp_due} /></>}{tail && <> · {tail}</>}
    {canEdit && <button type="button" className="btn ghost kpd-edit" onClick={() => { setV({ kp_due: deal.kp_due || "", kp_due_time: deal.kp_due_time || "", tender_platform: deal.tender_platform || "", tender_number: deal.tender_number || "" }); setEdit(true); }}
      title="клиент перенёс срок или изменились условия подачи">изменить</button>}</span>;
  return <div className="kpd-form card">
    <label className="f">Приём КП до<input type="date" value={v.kp_due} onChange={(e) => setV({ ...v, kp_due: e.target.value })} /></label>
    <label className="f">Время, МСК<input type="time" value={v.kp_due_time} disabled={!v.kp_due} onChange={(e) => setV({ ...v, kp_due_time: e.target.value })} /></label>
    <label className="f">Площадка закупки<input value={v.tender_platform} onChange={(e) => setV({ ...v, tender_platform: e.target.value })} /></label>
    <label className="f">№ закупки<input value={v.tender_number} onChange={(e) => setV({ ...v, tender_number: e.target.value })} /></label>
    <div className="row kpd-acts"><button type="button" className="btn primary" disabled={busy} onClick={save}>Сохранить</button>
      <button type="button" className="btn ghost" onClick={() => setEdit(false)}>Отмена</button>{err && <span className="alert error">{err}</span>}</div>
  </div>;
}
