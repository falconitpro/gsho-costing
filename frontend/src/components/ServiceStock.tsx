import { useEffect, useState } from "react";
import { api } from "../api";

/** D-273: запчасти наряда по согласованной смете (нужно / в резерве / к списанию / списано), выручка и себестоимость наряда. */
type Item = { line_id: string; part_id: string; article: string; title: string; unit: string; need: number; reserved: number; use: number;
  written_off: number; purchase_price: number | null; purchase_currency: string };
type Data = { items: Item[]; can_edit: boolean;
  cost: { basis?: string; parts: Record<string, number>; parts_missing_price: string[]; hours: number; labor_rate: number | null; labor: number | null };
  revenue: { amount: string; currency: string; due: string | null; due_text: string; active: boolean } | null };
const n = (v: number) => v.toLocaleString("ru-RU", { maximumFractionDigits: 2 });

export default function ServiceStock({ orderId, status }: { orderId: string; status: string }) {
  const [d, setD] = useState<Data | null>(null);
  const [used, setUsed] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const load = () => api.get<Data>(`/api/service/orders/${orderId}/stock`).then((r) => { setD(r); setUsed({}); }).catch(() => setD(null));
  useEffect(() => { load(); }, [orderId, status]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!d) return null;
  const dirty = Object.keys(used).length > 0;
  const save = () => api.put<Data>(`/api/service/orders/${orderId}/parts-used`, { used: Object.fromEntries(d.items.map((x) => [x.line_id, Number(used[x.line_id] ?? x.use)])) })
    .then((r) => { setD(r); setUsed({}); setMsg("Сохранено — спишется при закрытии наряда"); }).catch((e) => setMsg((e as Error).message));
  const parts = Object.entries(d.cost.parts);
  const closed = status === "closed";
  return (
    <div className="ss-card">
      <h3>Запчасти и деньги наряда</h3>
      {d.items.length === 0 ? <div className="muted">Запчастей в согласованной смете нет — резерва и списания не будет.</div> : <>
        <div className="pf-table-wrap"><table className="mp-plan ss-tbl">
          <thead><tr><th>Запчасть</th><th className="num">По смете</th><th className="num">В резерве</th><th className="num">К списанию</th><th className="num">Списано</th></tr></thead>
          <tbody>{d.items.map((x) => <tr key={x.line_id}>
            <td>{x.article && <span className="muted">{x.article} </span>}{x.title}</td>
            <td className="num">{n(x.need)} {x.unit}</td>
            <td className={"num" + (!closed && x.reserved < x.need && !x.written_off ? " ss-short" : "")}>{closed ? "—" : n(x.reserved)}
              {!closed && x.reserved < x.need && !x.written_off && <div className="ss-hint">не хватает {n(x.need - x.reserved)}</div>}</td>
            <td className="num">{d.can_edit ? <input type="number" min={0} step="any" aria-label={`К списанию: ${x.title}`} className="ss-in" value={used[x.line_id] ?? String(x.use)}
              onChange={(e) => setUsed({ ...used, [x.line_id]: e.target.value })} /> : n(x.use)}</td>
            <td className="num">{x.written_off ? n(x.written_off) : "—"}
              {closed && x.written_off < x.use && <div className="ss-hint">не списано {n(x.use - x.written_off)} — не было на складе</div>}</td></tr>)}</tbody></table></div>
        {d.can_edit && <div className="row"><span className="muted">Запчасти спишутся со склада при закрытии наряда. Если использовали меньше или больше, исправьте «К списанию».</span>
          {dirty && <button className="btn primary" onClick={save}>Сохранить</button>}</div>}
      </>}
      {msg && <div className="muted">{msg}</div>}
      <div className="ss-money">
        {closed && <div className="ss-hint">{d.cost.basis === "snapshot" ? "Себестоимость зафиксирована при закрытии." : "Исторического снимка нет: стоимость оценена по текущим справочникам."}</div>}
        <div><b>Себестоимость:</b> запчасти {parts.length ? parts.map(([c, v]) => `${n(v)} ${c}`).join(" + ") : "0"}
          {d.cost.parts_missing_price.length > 0 && <span className="ss-hint"> (нет закупочной цены: {d.cost.parts_missing_price.join(", ")})</span>}
          {" · "}работа {n(d.cost.hours)} ч × {d.cost.labor_rate ? `${n(d.cost.labor_rate)} ₽ = ${n(d.cost.labor || 0)} ₽` : <span className="ss-hint">ставка ФОТ не задана в настройках (раздел «Сервис»)</span>}</div>
        <div><b>Выручка:</b> {d.revenue ? `${n(Number(d.revenue.amount))} ${d.revenue.currency} — ${d.revenue.active ? "ожидаемое поступление в «Финансах»" : "не учитывается"}${d.revenue.due ? `, срок ${new Date(d.revenue.due).toLocaleDateString("ru-RU")}` : ""}`
          : <span className="muted">появится в «Финансах» после закрытия наряда за счёт клиента по договору</span>}</div>
      </div>
    </div>);
}
