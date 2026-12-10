import { useEffect, useState } from "react";
import { api, fmtDate, fmtRub } from "../api";
import type { Deal } from "../types";

type Pos = { position_id: string; name: string; qty: number | null; batch_id: string | null; price_rub: number | null; cost_rub: number | null; profit_rub: number | null; margin_pct: number | null };
type St = { stage_id: string; code: string; title: string; kind: string; position_id: string | null; batch_id: string | null; on: string | null; amount: number | null; currency: string; amount_rub_net: number | null };
type Hist = { id: string; seq: number; reason: string; note: string; backfilled: boolean; created_at: string | null; created_by: string };
type Baseline = {
  id: string; seq: number; reason: string; note: string; backfilled: boolean; created_at: string | null; created_by: string;
  version_no: number | null; variant_name: string; contract_number: string; contract_signed_at: string | null;
  totals: { revenue_rub: number | null; cost_rub: number | null; profit_rub: number | null; margin_pct: number | null };
  positions: Pos[]; batches: { batch_id: string; name: string }[]; stages: St[]; payments: St[];
};
type Resp = { baseline: Baseline | null; history: Hist[]; can_rebase: boolean; hint?: string };

const KEY_DATES = ["production", "readiness", "factory_acceptance", "shipment", "border", "declaration", "delivery", "commissioning"];
const pct = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(2).replace(".", ",")} %`);
const REASON: Record<string, string> = { contract: "подписание контракта", amendment: "допсоглашение" };

/** D-321 (этап 6б): снимок плана на подписании контракта — неизменяемая точка отсчёта план/факта. */
export default function BaselineCard({ deal }: { deal: Deal }) {
  const [r, setR] = useState<Resp | null>(null);
  const [msg, setMsg] = useState("");
  const [note, setNote] = useState("");
  const [open, setOpen] = useState(false);
  const load = () => api.get<Resp>(`/api/deals/${deal.id}/baseline`).then(setR).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, [deal.id]);
  if (!r) return msg ? <div className="card"><div className="alert error">{msg}</div></div> : null;
  const b = r.baseline;
  if (!b) return <div className="card"><h2 className="bl-h">План на подписании контракта</h2><div className="muted">{r.hint}</div></div>;
  const posName = (id: string | null) => b.positions.find((p) => p.position_id === id)?.name || "";
  const batchName = (id: string | null) => b.batches.find((x) => x.batch_id === id)?.name || "";
  const sub = (s: St) => { const n = posName(s.position_id) || batchName(s.batch_id); return n && !s.title.includes(n) ? n : ""; };
  const dates = b.stages.filter((s) => KEY_DATES.includes(s.code));

  async function rebase() {
    try { await api.post(`/api/deals/${deal.id}/baseline`, { note }); setNote(""); setOpen(false); setMsg("Снят новый снимок плана"); await load(); }
    catch (e) { setMsg((e as Error).message); }
  }

  return (
    <div className="card">
      <h2 className="bl-h">План на подписании контракта</h2>
      <div className="muted bl-meta">
        Снимок №{b.seq} от {fmtDate(b.created_at)} · {REASON[b.reason] || b.reason}{b.note ? `: ${b.note}` : ""}
        {b.version_no != null && <> · версия расчёта {b.version_no}</>}{b.variant_name && <> · {b.variant_name}</>}
        {b.contract_number && <> · контракт {b.contract_number}{b.contract_signed_at ? ` от ${fmtDate(b.contract_signed_at)}` : ""}</>}
        {b.backfilled && <> · <span className="badge warn">снят задним числом</span></>}
      </div>
      <div className="muted bl-note">Снимок не меняется. Изменения сроков и затрат после подписания идут в прогноз и сравниваются с этим планом.</div>
      {msg && <div className="alert info">{msg}</div>}

      <div className="bl-kpi">
        <div><span className="l">Выручка, ₽</span><b>{fmtRub(b.totals.revenue_rub)}</b></div>
        <div><span className="l">Себестоимость, ₽</span><b>{fmtRub(b.totals.cost_rub)}</b></div>
        <div><span className="l">Прибыль, ₽</span><b>{fmtRub(b.totals.profit_rub)}</b></div>
        <div><span className="l">Маржа</span><b>{pct(b.totals.margin_pct)}</b></div>
      </div>

      {b.positions.length > 0 && (
        <div className="bl-scroll">
          <table className="bl-tbl">
            <thead><tr><th>Позиция</th><th className="num">Кол-во</th><th className="num">Цена, ₽</th><th className="num">Себестоимость, ₽</th><th className="num">Прибыль, ₽</th><th className="num">Маржа</th></tr></thead>
            <tbody>{b.positions.map((p) => (
              <tr key={p.position_id}><td>{p.name}{p.batch_id && <div className="muted bl-sub">{batchName(p.batch_id)}</div>}</td><td className="num">{p.qty ?? "—"}</td>
                <td className="num">{fmtRub(p.price_rub)}</td><td className="num">{fmtRub(p.cost_rub)}</td><td className="num">{fmtRub(p.profit_rub)}</td><td className="num">{pct(p.margin_pct)}</td></tr>))}</tbody>
          </table>
        </div>)}

      <div className="bl-cols">
        {dates.length > 0 && (
          <div>
            <h3 className="bl-h3">Сроки по плану</h3>
            <table className="bl-tbl">
              <tbody>{dates.map((s) => (
                <tr key={s.stage_id}><td>{s.title}{sub(s) && <div className="muted bl-sub">{sub(s)}</div>}</td><td className="num">{s.on ? fmtDate(s.on) : "—"}</td></tr>))}</tbody>
            </table>
          </div>)}
        {b.payments.length > 0 && (
          <div>
            <h3 className="bl-h3">График платежей по плану</h3>
            <table className="bl-tbl">
              <tbody>{b.payments.map((s) => (
                <tr key={s.stage_id}><td>{s.title}<div className="muted bl-sub">{s.kind === "payment_in" ? "от клиента" : "заводу"}{sub(s) ? ` · ${sub(s)}` : ""}</div></td>
                  <td className="num">{s.on ? fmtDate(s.on) : "—"}</td><td className="num">{s.amount != null ? `${fmtRub(s.amount)} ${s.currency}` : "—"}</td></tr>))}</tbody>
            </table>
          </div>)}
      </div>

      {(r.history.length > 1 || r.can_rebase) && (
        <div className="bl-foot">
          {r.history.length > 1 && <div className="muted bl-sub">Прежние снимки: {r.history.filter((h) => h.id !== b.id).map((h) => `№${h.seq} от ${fmtDate(h.created_at)} (${REASON[h.reason] || h.reason})`).join("; ")}</div>}
          {r.can_rebase && !open && <button type="button" className="btn ghost" onClick={() => setOpen(true)}>Снять новый снимок после допсоглашения</button>}
          {r.can_rebase && open && (
            <div className="row bl-rebase">
              <input placeholder="причина: допсоглашение №, что изменилось" value={note} onChange={(e) => setNote(e.target.value)} />
              <button type="button" className="btn" disabled={note.trim().length < 3} onClick={rebase}>Снять снимок</button>
              <button type="button" className="btn ghost" onClick={() => setOpen(false)}>Отмена</button>
            </div>)}
        </div>)}
    </div>
  );
}
