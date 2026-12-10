import { useState } from "react";
import { api, fmtDate } from "../api";

type Contract = { id: string; number: string; cp_name: string; status: string; vat_mode: string; vat_rate: number | null; signed_on: string | null };
type Row = { id: string; name: string; qty: number; per_unit: boolean; supplier: string; line: number | null; designation: string; groups: string[];
  group_label: string; deadline: string | null; contract: Contract | null; contract_id: string | null; vat_rate: number | null; vat_from_contract: boolean;
  site_planned_on: string | null; site_accepted_on: string | null; late_days: number; exception: { basis: string; by_name: string; at: string } | null;
  state: "ok" | "incomplete" | "late" | "exception"; issues: string[] };
export type RfPlan = { rows: Row[]; editable: boolean; can_except: boolean; contracts: Contract[]; vat_rates: number[]; summary: { total: number; ok: number; late: number } };

const STATE: Record<Row["state"], [string, string]> = { ok: ["в порядке", "ok"], incomplete: ["не заполнено", "warn"], late: ["позже машин", "bad"], exception: ["по согласованному условию", "accent"] };

/** Этап 3: доукомплектование в РФ по группам машин принятого КП — договор поставщика, НДС, даты на объекте.
 *  Правило: комплект поставлен и принят на объекте не позже плановой поставки своей группы; иначе — согласованное условие (КД/ЗГД). */
export default function RfAddons({ dealId, plan }: { dealId: string; plan: RfPlan }) {
  const [data, setData] = useState(plan), [msg, setMsg] = useState(""), [busy, setBusy] = useState(false);
  const [basis, setBasis] = useState<Record<string, string>>({});
  const base = `/api/deals/${dealId}/execution/rf-addons`;
  async function run(fn: () => Promise<RfPlan>, ok: string) {
    setBusy(true); setMsg("");
    try { setData(await fn()); setMsg(ok); } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  }
  const patch = (r: Row, body: Record<string, unknown>) => run(() => api.patch<RfPlan>(`${base}/${r.id}`, body), "Сохранено.");
  const setField = (r: Row, k: string, v: string) => patch(r, v === "" ? { clear: [k] } : { [k]: k === "vat_rate" ? Number(v) : v });
  if (!data.rows.length) return null;
  const off = !data.editable || busy;
  return <section className="card"><h2>Доукомплектование в РФ</h2>
    <p className="muted">Комплект поставляется и принимается на объекте не позже плановой поставки своей группы машин. Позже — только по согласованному условию, его вносит КД или ЗГД. Договор с клиентом, КП и платежи здесь не меняются.</p>
    <p>Готово {data.summary.ok} из {data.summary.total}{data.summary.late ? `, позже машин — ${data.summary.late}` : ""}.</p>
    <table>
      <thead><tr><th>Опция</th><th>Группа машин</th><th>Договор поставщика</th><th>НДС</th><th>На объекте: план / принято</th><th>Состояние</th></tr></thead>
      <tbody>{data.rows.map(r => <tr key={r.id}>
        <td><b>{r.name}</b><br /><small className="muted">{r.qty} шт.{r.per_unit ? " на машину" : ""} · строка {r.line ?? "—"} {r.designation}{r.supplier ? ` · ${r.supplier}` : ""}</small></td>
        <td>{r.groups.length > 1
          ? <select aria-label="Группа машин" disabled={off} value={r.group_label} onChange={e => setField(r, "group_label", e.target.value)}>
              <option value="">— выберите —</option>{r.groups.map(g => <option key={g} value={g}>{g}</option>)}</select>
          : (r.group_label || "—")}
          <br /><small className="muted">поставка машин: {r.deadline ? fmtDate(r.deadline) : "не задана"}</small></td>
        <td><select aria-label="Договор поставщика" disabled={off} value={r.contract_id || ""} onChange={e => setField(r, "contract_id", e.target.value)}>
            <option value="">— нет договора —</option>{data.contracts.map(c => <option key={c.id} value={c.id}>№ {c.number} · {c.cp_name}</option>)}</select></td>
        <td><select aria-label="Ставка НДС" disabled={off} value={r.vat_from_contract || r.vat_rate === null ? "" : String(r.vat_rate)} onChange={e => setField(r, "vat_rate", e.target.value)}>
            <option value="">{r.vat_from_contract ? `по договору: ${r.vat_rate} %` : "— не указана —"}</option>{data.vat_rates.map(v => <option key={v} value={v}>{v === 0 ? "без НДС / 0 %" : `${v} %`}</option>)}</select></td>
        <td><input type="date" aria-label="План поставки на объект" disabled={off} value={r.site_planned_on || ""} onChange={e => setField(r, "site_planned_on", e.target.value)} />
          <input type="date" aria-label="Принято на объекте" disabled={off} value={r.site_accepted_on || ""} onChange={e => setField(r, "site_accepted_on", e.target.value)} /></td>
        <td><span className={`badge ${STATE[r.state][1]}`}>{STATE[r.state][0]}</span>
          {r.issues.map(i => <div key={i}><small>{i}</small></div>)}
          {r.exception && <div><small className="muted">Основание: {r.exception.basis} ({r.exception.by_name}, {fmtDate(r.exception.at)})</small>
            {data.can_except && <button className="btn ghost" disabled={busy} onClick={() => run(() => api.del<RfPlan>(`${base}/${r.id}/exception`), "Условие снято.")}>Снять</button>}</div>}
          {r.state === "late" && data.can_except && <div className="row">
            <label className="f">Согласованное условие<input maxLength={500} value={basis[r.id] || ""} onChange={e => setBasis({ ...basis, [r.id]: e.target.value })} placeholder="Документ и пункт, где клиент согласовал срок" /></label>
            <button className="btn secondary" disabled={busy || (basis[r.id] || "").trim().length < 5} onClick={() => run(() => api.post<RfPlan>(`${base}/${r.id}/exception`, { basis: basis[r.id] }), "Условие записано.")}>Записать</button></div>}
        </td></tr>)}</tbody>
    </table>
    {msg && <p role="status">{msg}</p>}
  </section>;
}
