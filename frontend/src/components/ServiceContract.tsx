import { useEffect, useState } from "react";
import { api } from "../api";

/** D-271: сервисные работы — только по договору из реестра договоров юридического блока.
 *  Ставка нормо-часа и сроки реакции — из договора; без договора — только гарантия и «за счёт компании». */
export type Rate = { code: string; title: string; rate: number; currency: string; vat_pct: number | null; note?: string };
export type Sla = { code: string; title: string; reaction_hours: number | null; arrival_hours: number | null; restore_hours: number | null; calendar: string };
export type SContract = { id: string; number: string; cp_number: string; title: string; signed_on: string | null; valid_to: string | null;
  currency: string; rates: Rate[]; sla: Sla[]; url: string };
export type Deadlines = { sla: (Sla & { source: string }) | null; reaction_due: string | null; arrival_due: string | null;
  reaction_overdue: boolean; arrival_overdue: boolean };

const d = (s: string | null) => (s ? new Date(s).toLocaleDateString("ru-RU") : "");
const dtm = (s: string | null) => (s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "");
export const contractTitle = (c: SContract) => `№ ${c.cp_number || c.number}${c.signed_on ? ` от ${d(c.signed_on)}` : ""}${c.title ? ` · ${c.title}` : ""}`;
export const rateTitle = (r: Rate) => `${r.title}: ${r.rate.toLocaleString("ru-RU")} ${r.currency}/н·ч${r.vat_pct === 0 ? " без НДС" : ""}`;
const hrs = (v: number | null) => (v == null ? "—" : `${v} ч`);

/** Действующие договоры клиента (для обращения и наряда). */
export function useClientContracts(clientId: string) {
  const [items, setItems] = useState<SContract[]>([]);
  useEffect(() => {
    if (!clientId) { setItems([]); return; }
    api.get<{ items: SContract[] }>(`/api/service/contracts?client_id=${clientId}`).then((r) => setItems(r.items)).catch(() => setItems([]));
  }, [clientId]);
  return items;
}

/** Сроки обращения: реакция и выезд, просрочка — красным. */
export function DeadlineBadges({ dl }: { dl?: Deadlines | null }) {
  if (!dl || (!dl.reaction_due && !dl.arrival_due)) return null;
  return <span className="sc-dl">
    {dl.reaction_due && <span className={"badge" + (dl.reaction_overdue ? " bad" : "")} title="Срок реакции по договору / справочнику">реакция до {dtm(dl.reaction_due)}</span>}
    {dl.arrival_due && <span className={"badge" + (dl.arrival_overdue ? " bad" : "")} title="Срок выезда">выезд до {dtm(dl.arrival_due)}</span>}
  </span>;
}

/** Блок договора в карточке наряда: договор, ставка, вид оплаты; руководитель сервиса меняет договор и ставку. */
export function OrderContract({ orderId, clientId, billing, billingTitle, contract, rate, canEdit, onChanged }: {
  orderId: string; clientId: string; billing?: string; billingTitle?: string; contract?: SContract | null; rate?: Rate | null; canEdit: boolean;
  onChanged: () => void }) {
  const [ed, setEd] = useState<{ contract_id: string; rate_code: string } | null>(null);
  const [err, setErr] = useState("");
  const list = useClientContracts(ed ? clientId : "");
  const cur = list.find((c) => c.id === ed?.contract_id);
  const save = () => api.put(`/api/service/orders/${orderId}/contract`, { contract_id: ed?.contract_id || null, rate_code: ed?.rate_code || "" })
    .then(() => { setEd(null); setErr(""); onChanged(); }).catch((e) => setErr((e as Error).message));
  const need = billing === "client" && !contract;
  return (
    <div className={"sc-box" + (need ? " sc-need" : "")}>
      <div className="row sc-head"><b>Договор</b><span className="badge">{billingTitle || billing}</span>
        {canEdit && !ed && <button className="btn ghost" onClick={() => setEd({ contract_id: contract?.id || "", rate_code: rate?.code || "" })}>{contract ? "Изменить" : "Выбрать договор"}</button>}</div>
      {contract ? <div><a href={contract.url}>{contractTitle(contract)}</a>{rate && <div className="muted">Ставка: {rateTitle(rate)}</div>}
        {!rate && contract.rates.length > 1 && <div className="sc-warn">В договоре несколько ставок — выберите нужную.</div>}
        {!rate && contract.rates.length === 0 && <div className="sc-warn">В договоре не указана ставка нормо-часа — попросите юриста внести сервисные условия.</div>}</div>
        : <div className={need ? "sc-warn" : "muted"}>{need ? "Работы за счёт клиента выполняются только по договору — смету не отправить, пока договор не выбран." : "без договора (гарантия или за счёт компании)"}</div>}
      {ed && <div className="row sc-edit">
        <select aria-label="Договор" value={ed.contract_id} onChange={(e) => setEd({ contract_id: e.target.value, rate_code: "" })}>
          <option value="">{list.length ? "— выберите договор —" : "у клиента нет действующих договоров"}</option>
          {list.map((c) => <option key={c.id} value={c.id}>{contractTitle(c)}</option>)}</select>
        {cur && cur.rates.length > 0 && <select aria-label="Ставка нормо-часа" value={ed.rate_code} onChange={(e) => setEd({ ...ed, rate_code: e.target.value })}>
          {cur.rates.length > 1 && <option value="">— ставка —</option>}{cur.rates.map((r) => <option key={r.code} value={r.code}>{rateTitle(r)}</option>)}</select>}
        <button className="btn primary" onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => { setEd(null); setErr(""); }}>отмена</button></div>}
      {err && <div className="alert error">{err}</div>}
    </div>);
}

/** Сервисные условия в карточке договора: ставки нормо-часа и категории срока реакции (вносят юрист, ЗГД, КД). */
export function ServiceTermsBlock({ contractId, terms, canEdit, onSaved }: { contractId: string; terms?: { rates: Rate[]; sla: Sla[] }; canEdit: boolean;
  onSaved: () => void }) {
  const [ed, setEd] = useState<{ rates: Rate[]; sla: Sla[] } | null>(null);
  const [err, setErr] = useState("");
  const t = terms || { rates: [], sla: [] };
  const emptyRate: Rate = { code: "", title: "", rate: 0, currency: "RUB", vat_pct: null };
  const emptySla: Sla = { code: "", title: "", reaction_hours: null, arrival_hours: null, restore_hours: null, calendar: "24x7" };
  const num = (v: string) => (v === "" ? null : Number(v));
  const save = () => api.put(`/api/legal/contracts/${contractId}/service-terms`, ed).then(() => { setEd(null); setErr(""); onSaved(); })
    .catch((e) => setErr((e as Error).message));
  return (
    <div className="card sc-terms">
      <div className="section-head"><h3>Сервисные условия</h3>
        {canEdit && !ed && <button className="btn ghost" onClick={() => setEd(structuredClone(t))}>{t.rates.length || t.sla.length ? "Изменить" : "Внести"}</button>}</div>
      <div className="muted">Ставки нормо-часа и сроки реакции из договора — по ним сервис оформляет наряды и сметы.</div>
      {!ed && <>
        {t.rates.length === 0 && t.sla.length === 0 && <div className="muted">Не внесены.</div>}
        {t.rates.map((r) => <div key={r.code}>{rateTitle(r)}{r.note && <span className="muted"> · {r.note}</span>}</div>)}
        {t.sla.map((s) => <div key={s.code}>{s.title}: реакция {hrs(s.reaction_hours)}, выезд {hrs(s.arrival_hours)}, восстановление {hrs(s.restore_hours)}
          <span className="muted"> · {s.calendar === "business" ? "рабочие часы" : "круглосуточно"}</span></div>)}
      </>}
      {ed && <>
        <b>Ставки нормо-часа (без НДС)</b>
        {ed.rates.map((r, i) => <div key={i} className="row sc-row">
          <input aria-label="Название ставки" placeholder="например: дневная смена" value={r.title} onChange={(e) => { const x = [...ed.rates]; x[i] = { ...r, title: e.target.value }; setEd({ ...ed, rates: x }); }} />
          <input aria-label="Ставка" type="number" min={0} placeholder="₽ за н·ч" value={r.rate || ""} onChange={(e) => { const x = [...ed.rates]; x[i] = { ...r, rate: Number(e.target.value) }; setEd({ ...ed, rates: x }); }} />
          <input aria-label="НДС, %" type="number" min={0} placeholder="НДС % (из договора)" value={r.vat_pct ?? ""} onChange={(e) => { const x = [...ed.rates]; x[i] = { ...r, vat_pct: num(e.target.value) }; setEd({ ...ed, rates: x }); }} />
          <button className="btn ghost" aria-label="Убрать ставку" onClick={() => setEd({ ...ed, rates: ed.rates.filter((_, j) => j !== i) })}>×</button></div>)}
        <button className="btn ghost" onClick={() => setEd({ ...ed, rates: [...ed.rates, { ...emptyRate }] })}>+ ставка</button>
        <b>Сроки реакции</b>
        {ed.sla.map((s, i) => <div key={i} className="row sc-row">
          <input aria-label="Категория" placeholder="например: машина стоит" value={s.title} onChange={(e) => { const x = [...ed.sla]; x[i] = { ...s, title: e.target.value }; setEd({ ...ed, sla: x }); }} />
          {(["reaction_hours", "arrival_hours", "restore_hours"] as const).map((k) => (
            <input key={k} type="number" min={0} aria-label={{ reaction_hours: "Реакция, ч", arrival_hours: "Выезд, ч", restore_hours: "Восстановление, ч" }[k]}
              placeholder={{ reaction_hours: "реакция, ч", arrival_hours: "выезд, ч", restore_hours: "восстановл., ч" }[k]} value={s[k] ?? ""}
              onChange={(e) => { const x = [...ed.sla]; x[i] = { ...s, [k]: num(e.target.value) }; setEd({ ...ed, sla: x }); }} />))}
          <select aria-label="Часы" value={s.calendar} onChange={(e) => { const x = [...ed.sla]; x[i] = { ...s, calendar: e.target.value }; setEd({ ...ed, sla: x }); }}>
            <option value="24x7">круглосуточно</option><option value="business">рабочие часы</option></select>
          <button className="btn ghost" aria-label="Убрать категорию" onClick={() => setEd({ ...ed, sla: ed.sla.filter((_, j) => j !== i) })}>×</button></div>)}
        <button className="btn ghost" onClick={() => setEd({ ...ed, sla: [...ed.sla, { ...emptySla }] })}>+ категория</button>
        {err && <div className="alert error">{err}</div>}
        <div className="row"><button className="btn primary" onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => { setEd(null); setErr(""); }}>отмена</button></div>
      </>}
    </div>);
}
