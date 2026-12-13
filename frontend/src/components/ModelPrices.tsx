import { useKpPeople } from "./useKpPeople";
import { useState } from "react";
import { api, designation } from "../api";
import type { Position } from "../types";

type Discount = { kind: "amount" | "percent"; value: string };
type Item = { unit: string; count: number; discount: Discount };
export type PricePlan = { prices: Record<string, Item>; discount: Discount };
type Row = { position_id: string; qty: number; unit: number; amount: number; profit_unit: number; margin_unit: number };
type Result = { needs_reason: boolean; rate: number; rows: Row[]; amount: number; margin: number; profit: number; quote?: {revision: number; extras: number; net: number; gross: number; vat_pct: number; profit: number | null; margin: number | null; multiple: boolean}; models: Record<string, { margin: number; profit: number; cost: number }> };
const zero = (): Discount => ({ kind: "percent", value: "0" });
const fmt = (n: number) => n.toLocaleString("ru-RU", {maximumFractionDigits: 2});

function DiscountInput({d, change, cur}: {d: Discount; change: (v: Discount) => void; cur: string}) {
  return <><input aria-label="Величина скидки" type="number" min="0" step="0.01" value={d.value} onChange={e => change({...d, value: e.target.value})}/>
    <select aria-label="Тип скидки" value={d.kind} onChange={e => change({...d, kind: e.target.value as Discount["kind"]})}><option value="percent">%</option><option value="amount">{cur}</option></select></>;
}

export default function ModelPrices({dealId, vid, positions, currency, saved, revised, reload}: {
  dealId: string; vid: string; positions: Position[]; currency: string; saved?: PricePlan; revised: boolean; reload: () => void;
}) {
  const {people, fields, valid} = useKpPeople(dealId + vid);
  const [plan, setPlan] = useState<PricePlan>(() => ({discount: saved?.discount || zero(), prices: Object.fromEntries(positions.map(p => [p.id, saved?.prices[p.id] || {unit:"", count:p.qty, discount:zero()}]))}));
  const [result, setResult] = useState<Result | null>(null), [msg, setMsg] = useState(""), [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const edit = (p: PricePlan) => {setPlan(p); setResult(null); setMsg("");};
  const change = (id: string, patch: Partial<Item>) => edit({...plan, prices:{...plan.prices, [id]:{...plan.prices[id], ...patch}}});
  async function run(save: boolean) {
    setBusy(true); setMsg("");
    try {
      const guard = save && result?.quote ? `&expected_revision=${result.quote.revision}` : "";
      const r = await api.post<Result & {no?: number}>(`/api/deals/${dealId}/variants/${vid}/model-prices?preview=${!save}${guard}`, {...plan, reason, people: revised ? people : undefined});
      if (save) {setMsg(r.no ? `Создана редакция КП № ${r.no}. Клиенту не отправлена.` : "Цены по моделям сохранены"); setResult(null); reload();}
      else setResult(r);
    } catch (e) {setMsg((e as Error).message); setResult(null);} finally {setBusy(false);}
  }
  return <section className="card model-prices"><h3>Цены и скидки по моделям</h3>
    <p>Цена клиенту за одну машину без НДС, {currency}. Все строки входят в одно КП.</p>
    <fieldset disabled={busy}><table><thead><tr><th>Модель</th><th>Шт.</th><th>Цена за 1 шт.</th><th>Скидка модели</th></tr></thead><tbody>
      {positions.map(p => {const r = plan.prices[p.id]; return <tr key={p.id}><td>{designation(p)}</td><td>{p.qty}</td>
        <td><input aria-label={`Цена ${designation(p)}`} type="number" min="0.01" step="0.01" value={r.unit} onChange={e => change(p.id,{unit:e.target.value})}/></td>
        <td><details><summary>{Number(r.discount.value) ? `${r.discount.value} ${r.discount.kind === "percent" ? "%" : currency} × ${r.count} шт.` : "Без скидки"}</summary>
          <DiscountInput d={r.discount} cur={currency + "/шт."} change={discount => change(p.id,{discount})}/>
          <label> На сколько машин <input type="number" min="1" max={p.qty} value={r.count} onChange={e => change(p.id,{count:Number(e.target.value)})}/></label>
        </details></td></tr>;})}</tbody></table>
    <details><summary>Скидка на всё предложение {Number(plan.discount.value) ? `· ${plan.discount.value} ${plan.discount.kind === "percent" ? "%" : currency}` : ""}</summary>
      <DiscountInput d={plan.discount} cur={currency} change={discount => edit({...plan,discount})}/>
      <p>После скидок моделей: одинаковый процент с каждой цены или равная денежная сумма на каждую машину. Остаток округляется до сотых.</p>
    </details><button className="btn secondary" onClick={() => run(false)}>Рассчитать и проверить</button></fieldset>
    {result && <><table><thead><tr><th>Модель</th><th>Шт.</th><th>Цена/шт.</th><th>Сумма</th><th>Прибыль/шт., ₽</th><th>Маржа/шт.</th></tr></thead><tbody>
      {result.rows.map((r,i) => {const p = positions.find(x => x.id === r.position_id)!;
        return <tr key={i}><td>{designation(p)}</td><td>{r.qty}</td><td>{fmt(r.unit)}</td><td>{fmt(r.amount)}</td><td>{fmt(r.profit_unit)}</td><td>{fmt(r.margin_unit)}%</td></tr>;})}</tbody></table>
      <p>Оборудование после скидок: {fmt(result.amount)} {currency} без НДС · прибыль {fmt(result.profit)} ₽ · маржа {fmt(result.margin)}%.</p>
      {result.quote && <div>
        <p>Дополнительные услуги: {fmt(result.quote.extras)} {currency} без НДС.</p>
        <p><b>{result.quote.multiple ? "Итого по выбранному варианту" : "Итого по КП"}: {fmt(result.quote.net)} {currency} без НДС · {fmt(result.quote.gross)} {currency} с НДС {fmt(result.quote.vat_pct)}%.</b></p>
        <p>Прибыль редакции{result.quote.multiple ? " (все варианты)" : ""}: {result.quote.profit == null ? "—" : fmt(result.quote.profit) + " ₽"} · маржа {result.quote.margin == null ? "—" : fmt(result.quote.margin) + "%"}.</p>
      </div>}
      <details><summary>Итог по каждой модели</summary><table><thead><tr><th>Модель</th><th>Себестоимость, ₽</th><th>Прибыль, ₽</th><th>Маржа</th></tr></thead><tbody>
      {positions.map(p => {const e = result.models[p.id]; return <tr key={p.id}><td>{designation(p)}</td><td>{fmt(e.cost)}</td><td>{fmt(e.profit)}</td><td>{fmt(e.margin)}%</td></tr>;})}</tbody></table></details>
      {result.needs_reason && <label>Причина цены ниже порога или убытка <input value={reason} onChange={e => setReason(e.target.value)}/></label>}
      {revised && fields}
      <button className="btn" disabled={busy || (revised && !valid) || (result.needs_reason && !reason.trim())} onClick={() => run(true)}>{revised ? "Выпустить редакцию КП без отправки" : "Сохранить цены моделей"}</button></>}
    {msg && <p role="status">{msg}</p>}
  </section>;
}
