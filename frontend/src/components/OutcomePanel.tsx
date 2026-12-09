import { useEffect, useState } from "react";
import { api } from "../api";
import type { Deal, Me } from "../types";

const REASONS: Record<string, string[]> = {
  won: ["лучшая цена", "лучшие сроки поставки", "технические характеристики", "условия оплаты", "сервис и гарантия", "отношения с клиентом"],
  lost: ["цена выше конкурентов", "сроки поставки", "технические характеристики", "условия оплаты", "клиент выбрал другого поставщика", "нет ответа клиента"],
  cancelled: ["клиент отказался от закупки", "перенос закупки", "изменились требования", "ошибочная заявка", "дубль заявки"],
};
const TITLES: Record<string, string> = { won: "Выиграна", lost: "Проиграна", cancelled: "Отменена" };
type Choice = { id:string; hash:string; no:number; variant:string; name:string; total:number; currency:string };

/** Результат сделки: явные кнопки «Выиграна / Проиграна / Отменена» для менеджера сделки, КД и ЗГД.
 *  «Выиграна» переводит сделку на стадию «Заключение контракта» с подэтапами; проигранную/отменённую КД или ЗГД могут вернуть в работу. */
export default function OutcomePanel({ deal, me, onDone }: { deal: Deal; me: Me; onDone: (msg: string) => void }) {
  const has = (...r: string[]) => me.roles.some((x) => r.includes(x.code));
  const isMgr = has("manager", "cd") && deal.manager_id === me.id;
  const canSet = isMgr || has("cd", "gd");
  const [open, setOpen] = useState<"" | "won" | "lost" | "cancelled" | "reopen">("");
  const [reason, setReason] = useState("");
  const [picked, setPicked] = useState<string[]>([]);   // несколько причин (особенно при выигрыше)
  const fullReason = [...picked, reason.trim()].filter(Boolean).join("; ");
  const [variant, setVariant] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [handover,setHandover] = useState<{enabled:boolean;options:Choice[]}|null>(null);
  const [choice,setChoice] = useState("");
  const [basis,setBasis] = useState("");
  const [full,setFull] = useState(false);
  useEffect(() => {
    let live=true;
    if(open==="won"){
      setHandover(null);setChoice("");setFull(false);setBasis("");setErr("");
      api.get<{enabled:boolean;options:Choice[]}>(`/api/deals/${deal.id}/handover-options`).then(r=>{if(live)setHandover(r)}).catch(e=>{if(live)setErr(e.message)});
    }
    return ()=>{live=false};
  },[deal.id,open]);
  const chosen=handover?.options.find(x=>x.id+":"+x.variant===choice);
  const ready = deal.status === "kp_sent";   // D-098: решение клиента — после отправки КП
  const closed = ["lost", "cancelled"].includes(deal.status);
  if (!canSet || !(ready || (closed && has("cd", "gd")))) return null;

  async function submit() {
    setBusy(true);
    try {
      if (open === "reopen") {
        await api.post(`/api/deals/${deal.id}/reopen`, { reason: reason.trim() });
        onDone("Сделка возвращена в работу (статус «КП отправлено»)");
      } else {
        const r = await api.post<{ status: string; closed_related: string[] }>(`/api/deals/${deal.id}/outcome`, { outcome: open, reason: fullReason, won_variant_id: open==="won" ? chosen?.variant || variant || undefined : undefined,
          ...(open==="won" && chosen ? {offer_id:chosen.id,offer_hash:chosen.hash,acceptance_basis:basis,full_scope:full}:{}) });
        onDone(open === "won"
          ? `Сделка выиграна — стадия «Заключение контракта». Следующий шаг: подготовка проекта контракта (вкладка «Контракт и исполнение»).${r.closed_related?.length ? ` Связанные заявки закрыты: ${r.closed_related.join(", ")}.` : ""}`
          : `Результат: ${TITLES[open].toLowerCase()}.`);
      }
      setOpen(""); setReason(""); setPicked([]); setVariant(""); setErr("");
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0 }}>Результат сделки</h2>
          <div className="muted" style={{ fontSize: 12 }}>
            {ready ? "Отметьте решение клиента. «Выиграна» переводит сделку на стадию «Заключение контракта»: подготовка проекта, согласование с клиентом, внутреннее согласование, подписание клиентом и заводом, затем исполнение."
              : `Сделка ${deal.status === "lost" ? "проиграна" : "отменена"}${deal.outcome_reason ? `: ${deal.outcome_reason}` : ""}. КД или ЗГД может вернуть её в работу.`}
          </div>
        </div>
        <div className="row">
          {ready && <>
            <button className="btn" style={{ background: "var(--ok)", borderColor: "var(--ok)" }} onClick={() => { setOpen("won"); setPicked([]); }}>Выиграна → заключение контракта</button>
            <button className="btn secondary" onClick={() => setOpen("lost")}>Проиграна</button>
            <button className="btn ghost" onClick={() => setOpen("cancelled")}>Отменена</button>
          </>}
          {closed && <button className="btn secondary" onClick={() => setOpen("reopen")}>Вернуть в работу</button>}
        </div>
      </div>
      {open && (
        <div style={{ marginTop: 10, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
          <b>{open === "reopen" ? "Вернуть сделку в работу" : `Результат: ${TITLES[open]}`}</b>
          {open==="won" && deal.request_group_id && <div className="alert warn" role="alert">Это связанная заявка. При победе CRM закроет другие открытые заявки этого запроса как проигранные, в том числе исходную, если она ещё открыта. Для учебной проверки используйте отдельную базу.</div>}
          {open==="won" && handover?.enabled && <div>
            <label className="f">Принятое клиентом КП и вариант<select value={choice} onChange={e=>setChoice(e.target.value)}><option value="">Выберите редакцию</option>
              {handover.options.map(x=><option key={x.id+":"+x.variant} value={x.id+":"+x.variant}>{x.no ? "Редакция "+x.no : "Исходное КП"} · {x.name} · {x.total.toLocaleString("ru-RU")} {x.currency} с НДС</option>)}</select></label>
            {!handover.options.length && <p>Нет зафиксированного КП. Сформируйте и согласуйте новую редакцию.</p>}
            <label className="f">Основание принятия<input maxLength={1000} placeholder="Письмо или протокол: номер и дата" value={basis} onChange={e=>setBasis(e.target.value)}/></label>
            <label><input type="checkbox" checked={full} onChange={e=>setFull(e.target.checked)}/> Клиент принял весь состав. При частичной победе нужно отдельное пересчитанное КП.</label>
          </div>}
          {open === "won" && !handover?.enabled && deal.has_alternatives && (
            <label className="f" style={{ marginTop: 6 }}>Какое предложение выбрал клиент
              <select value={variant} onChange={(e) => setVariant(e.target.value)}><option value="">— выберите —</option>
                {deal.variants.filter((v) => !v.is_default).map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>)}
          {open !== "reopen" && <>
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>Причины — можно отметить несколько:</div>
            <div className="row" style={{ flexWrap: "wrap", marginTop: 4 }}>{REASONS[open].map((r) => (
              <label key={r} className="row" style={{ border: "1px solid " + (picked.includes(r) ? "var(--accent)" : "var(--line)"), borderRadius: 6, padding: "4px 8px", cursor: "pointer" }}>
                <input type="checkbox" checked={picked.includes(r)} onChange={() => setPicked(picked.includes(r) ? picked.filter((x) => x !== r) : [...picked, r])} /> {r}</label>))}</div></>}
          <div className="row" style={{ marginTop: 6 }}>
            <input placeholder={open === "reopen" ? "почему возвращаем (обязательно)" : "другая причина / комментарий"} value={reason} onChange={(e) => setReason(e.target.value)} style={{ width: 420 }} />
            <button className="btn" disabled={busy || !(open === "reopen" ? reason.trim() : fullReason) || (open === "won" && (!handover || (handover.enabled ? !chosen || !full || !basis.trim() : deal.has_alternatives && !variant)))} onClick={submit}>Подтвердить</button>
            <button className="btn ghost" onClick={() => setOpen("")}>Отмена</button>
          </div>
          {err && <div className="alert error">{err}</div>}
        </div>)}
    </div>
  );
}
