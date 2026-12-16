import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api, fmtDate, fmtRub } from "../api";

/** D-330: Юридический блок → «Конкуренты». Справочник компаний-конкурентов: ИНН и реквизиты ЕГРЮЛ/ЕГРИП с повторной проверкой,
 *  участие в торгах по клиентам, предложения цены, победы и поражения против нас, разница в цене, марки техники,
 *  тот же ИНН среди клиентов, поставщиков и контрагентов. Цены и разница — только КД и ЗГД; юрист видит компанию без цен. */
type Reg = { name?: string; full_name?: string; kpp?: string; ogrn?: string; address?: string; director?: string; status?: string; okved?: string; registered_on?: string };
type Sum = { deals: number; clients: number; offers: number; wins: number; our_wins: number; open: number; avg_diff_pct?: number | null; equipment: string[]; last_on: string | null };
type Row = Sum & { id: string; name: string; inn: string; status: string; registry_checked_at: string | null };
type Card = { competitor: { id: string; name: string; inn: string; kpp: string; ogrn: string; full_name: string; comment: string; registry: Reg; registry_checked_at: string | null };
  summary: Sum; can_price: boolean; can_edit: boolean;
  by_client: { client_id: string; client: string; deals: number; offers: number; wins: number; our_wins: number }[];
  tenders: { deal_id: string; deal_number: string; client: string; tender_number: string; offers: number; result: string; diff_pct?: number | null }[];
  offers: { deal_id: string; deal_number: string; client: string; on: string; brand: string; model: string; equipment: string; qty: number; source: string;
    amount?: number; currency?: string; vat_included?: boolean; rub_net?: number; our_rub_net?: number | null; diff_pct?: number | null }[];
  wins: { deal_id: string; deal_number: string; client: string; what: string; brand: string; model: string; at: string | null; amount?: number | null; currency?: string; vat_included?: boolean }[];
  related: { kind: string; id: string; name: string; to: string }[] };

const STATUS: Record<string, string> = { ACTIVE: "действующая", LIQUIDATING: "ликвидируется", LIQUIDATED: "ликвидирована", BANKRUPT: "банкротство", REORGANIZING: "реорганизация" };
const pct = (v?: number | null) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toLocaleString("ru-RU")} %`);

export default function LegalCompetitors() {
  const loc = useLocation();
  const nav = useNavigate();
  const id = new URLSearchParams(loc.search).get("id");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [can, setCan] = useState({ price: false, edit: false });
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState("");
  const [form, setForm] = useState<{ name: string; inn: string } | null>(null);
  const load = () => api.get<{ items: Row[]; can_price: boolean; can_edit: boolean }>(`/api/legal/competitors?q=${encodeURIComponent(q)}`)
    .then((r) => { setRows(r.items); setCan({ price: r.can_price, edit: r.can_edit }); }).catch((e) => setMsg((e as Error).message));
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); }, [q]);   // eslint-disable-line react-hooks/exhaustive-deps
  const create = () => form && api.post<{ id: string }>("/api/legal/competitors", form).then((c) => { setForm(null); load(); nav(`/legal?tab=competitors&id=${c.id}`); })
    .catch((e) => setMsg((e as Error).message));
  if (id) return <CompetitorCard id={id} onBack={() => { nav("/legal?tab=competitors"); load(); }} />;
  return (
    <div className="card">
      <div className="row ce-head">
        <div><b>Конкуренты</b><div className="muted ce-hint">Компании, которые участвуют в торгах против нас. Пополняется из «Торгов» в сделках и вручную.{can.price ? "" : " Цены видят КД и ЗГД."}</div></div>
        <div className="row ce-tools"><input className="ce-q" placeholder="название или ИНН" value={q} onChange={(e) => setQ(e.target.value)} />
          {can.edit && <button className="btn add" onClick={() => setForm({ name: "", inn: "" })}>Конкурент</button>}</div>
      </div>
      {msg && <div className="alert error">{msg}</div>}
      {form && <div className="row ce-tools ce-form">
        <input placeholder="название" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <input inputMode="numeric" placeholder="ИНН (необязательно)" value={form.inn} onChange={(e) => setForm({ ...form, inn: e.target.value.replace(/\D/g, "").slice(0, 12) })} />
        <button className="btn" disabled={!form.name.trim() && form.inn.length < 10} onClick={create}>Сохранить</button>
        <button className="btn ghost" onClick={() => setForm(null)}>Отмена</button>
        <span className="muted">Только ИНН — название подтянется из реестра.</span></div>}
      <div className="ce-wrap"><table className="table ce-table">
        <thead><tr><th>Конкурент</th><th>ИНН</th><th>Статус</th><th className="num">Торгов</th><th className="num">Клиентов</th><th className="num">Предложений</th>
          <th className="num">Выиграл</th><th className="num">Выиграли мы</th>{can.price && <th className="num">Наша цена к его</th>}<th>Техника</th><th>Последнее</th></tr></thead>
        <tbody>
          {rows && !rows.length && <tr><td colSpan={can.price ? 11 : 10} className="muted">Конкурентов нет</td></tr>}
          {rows?.map((r) => (
            <tr key={r.id}><td><Link to={`/legal?tab=competitors&id=${r.id}`}><b>{r.name}</b></Link></td><td>{r.inn || "—"}</td>
              <td className={r.status && r.status !== "ACTIVE" ? "ce-bad" : ""}>{STATUS[r.status] || r.status || (r.inn ? "не сверено" : "—")}</td>
              <td className="num">{r.deals}</td><td className="num">{r.clients}</td><td className="num">{r.offers}</td><td className="num">{r.wins || "—"}</td><td className="num">{r.our_wins || "—"}</td>
              {can.price && <td className="num" title="средняя разница нашей цены без НДС к цене конкурента">{pct(r.avg_diff_pct)}</td>}
              <td>{r.equipment.join(", ") || "—"}</td><td>{fmtDate(r.last_on)}</td></tr>))}
        </tbody>
      </table></div>
    </div>);
}

function CompetitorCard({ id, onBack }: { id: string; onBack: () => void }) {
  const [c, setC] = useState<Card | null>(null);
  const [msg, setMsg] = useState("");
  const [edit, setEdit] = useState<{ name: string; inn: string; comment: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api.get<Card>(`/api/legal/competitors/${id}`).then(setC).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, [id]);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = () => edit && api.patch(`/api/legal/competitors/${id}`, edit).then(() => { setEdit(null); setMsg(""); load(); }).catch((e) => setMsg((e as Error).message));
  const recheck = () => { setBusy(true); api.post(`/api/legal/competitors/${id}/registry-check`, {}).then(() => { setMsg(""); load(); }).catch((e) => setMsg((e as Error).message)).finally(() => setBusy(false)); };
  if (!c) return <div className="card">{msg ? <div className="alert error">{msg}</div> : <span className="muted">Загрузка…</span>}</div>;
  const k = c.competitor, s = c.summary, r = k.registry || {}, price = c.can_price;
  return (
    <div className="card">
      <div className="row ce-head">
        <div><button className="linkbtn" onClick={onBack}>← все конкуренты</button><h2 className="ce-title">{k.name}</h2>
          {k.full_name && <div className="muted">{k.full_name}</div>}</div>
        {c.can_edit && !edit && <div className="row ce-tools">
          {k.inn && <button className="btn ghost" disabled={busy} onClick={recheck}>{busy ? "Проверяю…" : "Проверить по ИНН"}</button>}
          <button className="btn ghost" onClick={() => setEdit({ name: k.name, inn: k.inn, comment: k.comment })}>Изменить</button></div>}
      </div>
      {msg && <div className="alert error">{msg}</div>}
      {edit && <div className="row ce-tools ce-form">
        <input placeholder="название" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
        <input inputMode="numeric" placeholder="ИНН" value={edit.inn} onChange={(e) => setEdit({ ...edit, inn: e.target.value.replace(/\D/g, "").slice(0, 12) })} />
        <input className="ce-comment" placeholder="комментарий" value={edit.comment} onChange={(e) => setEdit({ ...edit, comment: e.target.value })} />
        <button className="btn" onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => setEdit(null)}>Отмена</button></div>}
      <div className="ce-grid">
        <div className="cmp-reg">
          <dl>
            <dt>ИНН</dt><dd>{k.inn || "не указан"}</dd>
            {k.kpp && <><dt>КПП</dt><dd>{k.kpp}</dd></>}
            {k.ogrn && <><dt>ОГРН</dt><dd>{k.ogrn}</dd></>}
            <dt>Статус</dt><dd className={r.status && r.status !== "ACTIVE" ? "ce-bad" : ""}>{STATUS[r.status || ""] || r.status || "—"}</dd>
            <dt>Руководитель</dt><dd>{r.director || "—"}</dd>
            <dt>Адрес</dt><dd>{r.address || "—"}</dd>
            <dt>ОКВЭД</dt><dd>{r.okved || "—"}</dd>
            {r.registered_on && <><dt>Регистрация</dt><dd>{fmtDate(r.registered_on)}</dd></>}
            <dt>Сверено</dt><dd>{k.registry_checked_at ? fmtDate(k.registry_checked_at) : "не сверено"}</dd>
            {k.comment && <><dt>Комментарий</dt><dd>{k.comment}</dd></>}
            {c.related.length > 0 && <><dt>Тот же ИНН</dt><dd>{c.related.map((x) => <span key={x.kind + x.id} className="ce-rel">{x.kind}: <Link to={x.to}>{x.name}</Link></span>)}</dd></>}
          </dl>
        </div>
        <div className="ce-stats">
          <div><b>{s.deals}</b><span>торгов</span></div><div><b>{s.clients}</b><span>клиентов</span></div><div><b>{s.offers}</b><span>предложений</span></div>
          <div><b className={s.wins ? "ce-bad" : ""}>{s.wins}</b><span>выиграл у нас</span></div><div><b>{s.our_wins}</b><span>выиграли мы</span></div><div><b>{s.open}</b><span>в работе</span></div>
          {price && <div><b>{pct(s.avg_diff_pct)}</b><span>наша цена к его</span></div>}
        </div>
      </div>
      {s.equipment.length > 0 && <div className="ce-hint">Техника: {s.equipment.join(", ")}</div>}
      <h4>По клиентам</h4>
      <div className="ce-wrap"><table className="table ce-table"><thead><tr><th>Клиент</th><th className="num">Торгов</th><th className="num">Предложений</th><th className="num">Выиграл</th><th className="num">Выиграли мы</th></tr></thead>
        <tbody>{!c.by_client.length && <tr><td colSpan={5} className="muted">Нет</td></tr>}
          {c.by_client.map((b) => <tr key={b.client_id}><td>{b.client}</td><td className="num">{b.deals}</td><td className="num">{b.offers}</td><td className="num">{b.wins || "—"}</td><td className="num">{b.our_wins || "—"}</td></tr>)}</tbody></table></div>
      <h4>Участие в торгах</h4>
      <div className="ce-wrap"><table className="table ce-table"><thead><tr><th>Сделка</th><th>Клиент</th><th>Закупка</th><th className="num">Предложений</th><th>Итог</th>{price && <th className="num">Наша цена к его</th>}</tr></thead>
        <tbody>{!c.tenders.length && <tr><td colSpan={price ? 6 : 5} className="muted">Нет</td></tr>}
          {c.tenders.map((t) => <tr key={t.deal_id}><td><Link to={`/deals/${t.deal_id}`}>{t.deal_number}</Link></td><td>{t.client}</td><td>{t.tender_number || "—"}</td><td className="num">{t.offers}</td>
            <td className={t.result === "конкурент выиграл" ? "ce-bad" : t.result === "выиграли мы" ? "ce-good" : ""}>{t.result}</td>{price && <td className="num">{pct(t.diff_pct)}</td>}</tr>)}</tbody></table></div>
      <h4>Предложения цены</h4>
      <div className="ce-wrap"><table className="table ce-table"><thead><tr><th>Дата</th><th>Сделка</th><th>Клиент</th><th>Техника</th><th className="num">Кол-во</th>
        {price && <><th className="num">Цена как введена</th><th className="num">Руб. без НДС</th><th className="num">Наша, руб. без НДС</th><th className="num">Разница</th></>}<th>Источник</th></tr></thead>
        <tbody>{!c.offers.length && <tr><td colSpan={price ? 10 : 6} className="muted">Нет</td></tr>}
          {c.offers.map((o, i) => <tr key={i}><td>{fmtDate(o.on)}</td><td><Link to={`/deals/${o.deal_id}`}>{o.deal_number}</Link></td><td>{o.client}</td>
            <td>{[o.brand, o.model].filter(Boolean).join(" ") || o.equipment || "—"}</td><td className="num">{o.qty}</td>
            {price && <><td className="num">{fmtRub(o.amount)} {o.currency} {o.vat_included ? "с НДС" : "без НДС"}</td><td className="num">{fmtRub(o.rub_net)}</td>
              <td className="num">{o.our_rub_net == null ? "—" : fmtRub(o.our_rub_net)}</td><td className="num">{pct(o.diff_pct)}</td></>}<td>{o.source || "—"}</td></tr>)}</tbody></table></div>
      <h4>Где выиграл</h4>
      <div className="ce-wrap"><table className="table ce-table"><thead><tr><th>Дата</th><th>Сделка</th><th>Клиент</th><th>Что</th><th>Техника</th>{price && <th className="num">Цена победы</th>}</tr></thead>
        <tbody>{!c.wins.length && <tr><td colSpan={price ? 6 : 5} className="muted">Нет</td></tr>}
          {c.wins.map((w, i) => <tr key={i}><td>{fmtDate(w.at)}</td><td><Link to={`/deals/${w.deal_id}`}>{w.deal_number}</Link></td><td>{w.client}</td><td>{w.what}</td>
            <td>{[w.brand, w.model].filter(Boolean).join(" ") || "—"}</td>{price && <td className="num">{w.amount ? `${fmtRub(w.amount)} ${w.currency || ""} ${w.vat_included ? "с НДС" : "без НДС"}` : "—"}</td>}</tr>)}</tbody></table></div>
    </div>);
}
