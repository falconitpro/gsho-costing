import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate, fmtRub } from "../api";
import type { Me } from "../types";

/** D-330: Каталог → «Оборудование конкурентов». Марки и модели из цен конкурентов и итогов торгов: сколько раз предлагали,
 *  в скольких сделках, у каких клиентов, сколько раз выиграли. Цены за единицу без НДС, руб. — только КД и ЗГД.
 *  В каталог для КП эти модели не попадают. */
type Row = { key: string; brand: string; model: string; machine_type: string; machine_type_id: string | null; ours: boolean; model_id: string | null;
  offers: number; deals: number; wins: number; clients: string[]; competitors: string[]; last_on: string | null; price_min?: number | null; price_avg?: number | null; price_max?: number | null };
type List = { items: Row[]; unparsed: number; can_price: boolean; types: { id: string; name: string }[] };
type Item = Row & { offers: { deal_id: string; deal_number: string; client: string; competitor: string; competitor_id: string | null; on: string; qty: number; source: string; outcome: string;
  amount?: number; currency?: string; vat_included?: boolean; unit_rub_net?: number }[];
  wins: { deal_id: string; deal_number: string; client: string; what: string; competitor: string; at: string | null; unit_rub_net?: number | null }[] };

const OUT: Record<string, string> = { won: "выиграли мы", lost: "проиграли", cancelled: "отменена", "": "в работе" };
const rub = (v?: number | null) => (v == null ? "—" : fmtRub(v));

export default function CompetitorEquipment({ me }: { me: Me }) {
  const [data, setData] = useState<List | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Item | null>(null);
  const [msg, setMsg] = useState("");
  const canType = me.roles.some((r) => ["cd", "gd", "admin"].includes(r.code));
  const load = () => api.get<List>(`/api/catalog/competitor-equipment?q=${encodeURIComponent(q)}`).then(setData).catch((e) => setMsg((e as Error).message));
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); }, [q]);   // eslint-disable-line react-hooks/exhaustive-deps
  const show = (key: string) => api.get<Item>(`/api/catalog/competitor-equipment/item?key=${encodeURIComponent(key)}`).then(setOpen).catch((e) => setMsg((e as Error).message));
  const setType = (r: Row, tid: string) => r.model_id && api.patch(`/api/catalog/competitor-equipment/${r.model_id}`, { machine_type_id: tid || null })
    .then(() => { load(); if (open?.key === r.key) show(r.key); }).catch((e) => setMsg((e as Error).message));
  const price = !!data?.can_price;
  return (
    <div className="card">
      <div className="row ce-head">
        <div><b>Оборудование конкурентов</b>
          <div className="muted ce-hint">Марки и модели из цен конкурентов и итогов торгов. В каталог для КП не попадают.{price ? " Цены — за единицу, без НДС, руб." : ""}</div></div>
        <input className="ce-q" placeholder="марка, модель, конкурент…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {msg && <div className="alert error">{msg}</div>}
      {!!data?.unparsed && <div className="muted ce-hint">Ещё {data.unparsed} цен конкурентов без марки и модели — их можно дополнить в сделке, вкладка «Торги» → «Конкуренты».</div>}
      <div className="ce-wrap"><table className="table ce-table">
        <thead><tr><th>Марка</th><th>Модель</th><th>Вид</th><th className="num">Предложений</th><th className="num">Сделок</th><th className="num">Побед</th><th>Конкуренты</th>
          {price && <><th className="num">Мин.</th><th className="num">Средняя</th><th className="num">Макс.</th></>}<th>Последнее</th></tr></thead>
        <tbody>
          {data && !data.items.length && <tr><td colSpan={price ? 11 : 8} className="muted">Моделей пока нет — они появляются, когда в сделке указывают марку и модель конкурента.</td></tr>}
          {data?.items.map((r) => (
            <tr key={r.key} className={open?.key === r.key ? "ce-sel" : ""}>
              <td>{r.brand}</td>
              <td><button className="linkbtn" onClick={() => show(r.key)}><b>{r.model}</b></button>{r.ours && <span className="tag ce-ours" title="модель есть в нашем каталоге">наш каталог</span>}</td>
              <td>{canType && r.model_id && !r.ours
                ? <select value={r.machine_type_id || ""} onChange={(e) => setType(r, e.target.value)} aria-label="вид машины"><option value="">{r.machine_type || "—"}</option>
                    {data.types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select>
                : r.machine_type || "—"}</td>
              <td className="num">{r.offers}</td><td className="num">{r.deals}</td><td className="num">{r.wins || "—"}</td>
              <td>{r.competitors.join(", ") || "—"}</td>
              {price && <><td className="num">{rub(r.price_min)}</td><td className="num">{rub(r.price_avg)}</td><td className="num">{rub(r.price_max)}</td></>}
              <td>{fmtDate(r.last_on)}</td></tr>))}
        </tbody>
      </table></div>
      {open && (
        <div className="ce-card">
          <div className="row ce-head"><b>{open.brand} {open.model}{open.machine_type ? ` · ${open.machine_type}` : ""}</b>
            <button className="btn ghost" onClick={() => setOpen(null)}>Закрыть</button></div>
          {price && <div className="muted">Цена за единицу без НДС: мин. {rub(open.price_min)} · средняя {rub(open.price_avg)} · макс. {rub(open.price_max)} руб.</div>}
          <h4>Предложения конкурентов</h4>
          <div className="ce-wrap"><table className="table ce-table"><thead><tr><th>Дата</th><th>Сделка</th><th>Клиент</th><th>Конкурент</th><th className="num">Кол-во</th>{price && <><th className="num">Цена как введена</th><th className="num">За единицу, руб. без НДС</th></>}<th>Итог сделки</th><th>Источник</th></tr></thead>
            <tbody>{!open.offers.length && <tr><td colSpan={price ? 9 : 7} className="muted">Нет</td></tr>}
              {open.offers.map((o, i) => <tr key={i}><td>{fmtDate(o.on)}</td><td><Link to={`/deals/${o.deal_id}`}>{o.deal_number}</Link></td><td>{o.client}</td>
                <td>{o.competitor_id ? <Link to={`/legal?tab=competitors&id=${o.competitor_id}`}>{o.competitor}</Link> : o.competitor || "название неизвестно"}</td><td className="num">{o.qty}</td>
                {price && <><td className="num">{fmtRub(o.amount)} {o.currency} {o.vat_included ? "с НДС" : "без НДС"}</td><td className="num">{rub(o.unit_rub_net)}</td></>}
                <td>{OUT[o.outcome] ?? o.outcome}</td><td>{o.source || "—"}</td></tr>)}</tbody></table></div>
          <h4>Где выиграла</h4>
          <div className="ce-wrap"><table className="table ce-table"><thead><tr><th>Дата</th><th>Сделка</th><th>Клиент</th><th>Что</th><th>Конкурент</th>{price && <th className="num">За единицу, руб. без НДС</th>}</tr></thead>
            <tbody>{!open.wins.length && <tr><td colSpan={price ? 6 : 5} className="muted">Нет</td></tr>}
              {open.wins.map((w, i) => <tr key={i}><td>{fmtDate(w.at)}</td><td><Link to={`/deals/${w.deal_id}`}>{w.deal_number}</Link></td><td>{w.client}</td><td>{w.what}</td><td>{w.competitor}</td>
                {price && <td className="num">{rub(w.unit_rub_net)}</td>}</tr>)}</tbody></table></div>
        </div>)}
    </div>);
}
