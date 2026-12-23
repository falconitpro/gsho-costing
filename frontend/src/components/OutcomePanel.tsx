import { useEffect, useState } from "react";
import { api } from "../api";
import { managesDeal, type Deal, type Me } from "../types";
import WinnerPicker, { emptyWinner, winnerBody, winnerOk, winnerText, type Winner, type WinnerRefs, type WinnerSaved } from "./WinnerPicker";

type Line = { name: string; qty: number; reason_code: string; competitor: string; competitor_price: string; currency: string; request_item_id?: string | null; position_id?: string | null; winner: Winner };
type Scope = { reasons: Record<string, Record<string, string>>; gaps: { request_item_id: string; position_id: string | null; name: string; qty: number; requested: number; in_kp: number }[];
  lost_lines: (Omit<Line, "competitor_price" | "winner"> & { id: string; reason_title: string; reason: string; competitor_price: number | null; winner?: WinnerSaved })[]; can_price: boolean;
  winner?: WinnerSaved } & WinnerRefs;
const TITLES: Record<string, string> = { won: "Выиграна", lost: "Проиграна", cancelled: "Отменена" };
type Choice = { id:string; hash:string; no:number; variant:string; name:string; total:number; currency:string };

/** Результат сделки: явные кнопки «Выиграна / Проиграна / Отменена» для менеджера сделки, КД и ЗГД.
 *  «Выиграна» переводит сделку на стадию «Заключение контракта» с подэтапами; проигранную/отменённую КД или ЗГД могут вернуть в работу. */
export default function OutcomePanel({ deal, me, onDone }: { deal: Deal; me: Me; onDone: (msg: string) => void }) {
  const has = (...r: string[]) => me.roles.some((x) => r.includes(x.code));
  const isMgr = has("manager", "cd") && managesDeal(me, deal);
  const canSet = !deal.archived_at && (isMgr || has("cd", "gd"));
  const [open, setOpen] = useState<"" | "won" | "lost" | "cancelled" | "reopen">("");
  const [reason, setReason] = useState("");
  const [picked, setPicked] = useState<string[]>([]);   // коды причин из справочника (D-320), можно несколько
  const fullReason = [...picked, reason.trim()].filter(Boolean).join("; ");
  const [variant, setVariant] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [handover,setHandover] = useState<{enabled:boolean;options:Choice[]}|null>(null);
  const [choice,setChoice] = useState("");
  const [basis,setBasis] = useState("");
  const [full,setFull] = useState(false);
  const [scope, setScope] = useState<Scope | null>(null);
  const chosen=handover?.options.find(x=>x.id+":"+x.variant===choice);
  const selectedVariant = open === "won" ? chosen?.variant || variant : "";
  const [partial, setPartial] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const [win, setWin] = useState<Winner>(emptyWinner());   // D-329: кто выиграл торги при проигрыше
  useEffect(() => {
    let live = true;
    if (open === "won") setScope(null);
    const query = selectedVariant ? "?variant_id=" + encodeURIComponent(selectedVariant) : "";
    if (open && open !== "reopen" || deal.outcome_partial || deal.status === "lost") api.get<Scope>(`/api/deals/${deal.id}/outcome-scope${query}`).then((r) => {
      if (!live) return;
      setScope(r);
      if (open === "won") {
        setPartial(r.gaps.length > 0);
        setLines(r.gaps.map((g) => ({ name: g.name, qty: g.qty, reason_code: "", competitor: "", competitor_price: "", currency: "CNY", request_item_id: g.request_item_id, position_id: g.position_id, winner: emptyWinner() })));
      }
    }).catch(() => { if (live) setScope(null); });
    return () => { live = false; };
  }, [deal.id, open, deal.outcome_partial, deal.status, selectedVariant]);
  const num = (v: string) => (v.trim() ? Number(v.replace(",", ".").replace(/\s/g, "")) : null);
  const linesOk = !partial || (lines.length > 0 && lines.every((l) => l.name.trim() && l.qty > 0 && l.reason_code && (!l.winner.mode || winnerOk(l.winner))));
  const winOk = open !== "lost" || !win.mode || winnerOk(win);   // D-330: победитель при проигрыше — необязательно
  const setLine = (i: number, patch: Partial<Line>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  useEffect(() => {
    let live=true;
    if(open==="won"){
      setHandover(null);setChoice("");setFull(false);setBasis("");setErr("");
      api.get<{enabled:boolean;options:Choice[]}>(`/api/deals/${deal.id}/handover-options`).then(r=>{if(live)setHandover(r)}).catch(e=>{if(live)setErr(e.message)});
    }
    return ()=>{live=false};
  },[deal.id,open]);
  const ready = deal.status === "kp_sent";   // D-098: решение клиента — после отправки КП
  const closed = ["lost", "cancelled"].includes(deal.status);
  if (deal.outcome === "won" && deal.outcome_partial && !ready && !closed) return scope && scope.lost_lines.length > 0 ? (
    <div className="card oc-lost">
      <h2>Не выиграно по запросу клиента</h2>
      <p className="muted">Частичная победа: договор и исполнение — по выигранным позициям. Строки ниже остаются в сделке для аналитики.</p>
      <table className="no-cards"><thead><tr><th>Что</th><th className="num">Кол-во</th><th>Причина</th><th>Кто выиграл</th></tr></thead>
        <tbody>{scope.lost_lines.map((l) => <tr key={l.id}><td>{l.name}</td><td className="num">{l.qty}</td><td>{l.reason_title}{l.reason ? ` — ${l.reason}` : ""}</td>
          <td>{winnerText(l.winner) || <>{l.competitor || "—"}{l.competitor_price != null && <span className="muted"> · {l.competitor_price.toLocaleString("ru-RU")} {l.currency}</span>}</>}</td></tr>)}</tbody></table>
    </div>) : null;
  if (!canSet || !(ready || (closed && has("cd", "gd")))) return null;

  async function submit() {
    setBusy(true);
    try {
      if (open === "reopen") {
        await api.post(`/api/deals/${deal.id}/reopen`, { reason: reason.trim() });
        onDone("Сделка возвращена на допустимую предыдущую стадию");
      } else {
        const extra = open === "won" ? { partial, lost_lines: partial ? lines.map((l) => ({ ...l, competitor_price: num(l.competitor_price), winner: winnerBody(l.winner) })) : [] }
          : open === "lost" ? { winner: winnerBody(win) } : {};
        const r = await api.post<{ status: string; closed_related: string[] }>(`/api/deals/${deal.id}/outcome`, { outcome: open, codes: picked, reason: reason.trim(), ...extra, won_variant_id: open==="won" ? chosen?.variant || variant || undefined : undefined,
          ...(open==="won" && chosen ? {offer_id:chosen.id,offer_hash:chosen.hash,acceptance_basis:basis,full_scope:full}:{}) });
        onDone(open === "won"
          ? `Сделка выиграна — стадия «Заключение контракта». Следующий шаг: подготовка проекта контракта (вкладка «Контракт и исполнение»).${r.closed_related?.length ? ` Связанные заявки закрыты: ${r.closed_related.join(", ")}.` : ""}`
          : `Результат: ${TITLES[open].toLowerCase()}.`);
      }
      setOpen(""); setReason(""); setPicked([]); setVariant(""); setErr(""); setPartial(false); setLines([]); setWin(emptyWinner());
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0 }}>Результат сделки</h2>
          <div className="muted" style={{ fontSize: 12 }}>
            {ready ? "Отметьте решение клиента. «Выиграна» переводит сделку на стадию «Заключение контракта»: подготовка проекта, согласование с клиентом, внутреннее согласование, подписание клиентом и заводом, затем исполнение."
              : `Сделка ${deal.status === "lost" ? "проиграна" : "отменена"}${deal.outcome_reason ? `: ${deal.outcome_reason}` : ""}.${deal.status === "lost" && scope?.winner?.mode ? ` Кто выиграл: ${winnerText(scope.winner)}.` : ""} КД или ЗГД может вернуть её в работу.`}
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
          {open==="won" && deal.request_group_id && <div className="alert warn" role="alert">Это связанная заявка. При полной победе CRM закроет другие активные заявки этого клиента в рамках запроса как проигранные. При частичной победе они остаются открытыми. Для учебной проверки используйте отдельную базу.</div>}
          {open==="won" && handover?.enabled && <div>
            <label className="f">Принятое клиентом КП и вариант<select value={choice} onChange={e=>setChoice(e.target.value)}><option value="">Выберите редакцию</option>
              {handover.options.map(x=><option key={x.id+":"+x.variant} value={x.id+":"+x.variant}>{x.no ? "Редакция "+x.no : "Исходное КП"} · {x.name} · {x.total.toLocaleString("ru-RU")} {x.currency} с НДС</option>)}</select></label>
            {!handover.options.length && <p>Нет зафиксированного КП. Сформируйте и согласуйте новую редакцию.</p>}
            <label className="f">Основание принятия<input maxLength={1000} placeholder="Письмо или протокол: номер и дата" value={basis} onChange={e=>setBasis(e.target.value)}/></label>
            <label><input type="checkbox" checked={full} onChange={e=>setFull(e.target.checked)}/> Клиент принял весь состав этого КП. При частичной победе КП пересчитывается под выигранные позиции, невыигранное отмечается ниже.</label>
          </div>}
          {open === "won" && !handover?.enabled && deal.has_alternatives && (
            <label className="f" style={{ marginTop: 6 }}>Какое предложение выбрал клиент
              <select value={variant} onChange={(e) => setVariant(e.target.value)}><option value="">— выберите —</option>
                {deal.variants.filter((v) => !v.is_default && v.in_kp).map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>)}
          {open !== "reopen" && <>
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>Причины — можно отметить несколько:</div>
            <div className="row" style={{ flexWrap: "wrap", marginTop: 4 }}>{Object.entries(scope?.reasons[open] || {}).map(([r, title]) => (
              <label key={r} className="row" style={{ border: "1px solid " + (picked.includes(r) ? "var(--accent)" : "var(--line)"), borderRadius: 6, padding: "4px 8px", cursor: "pointer" }}>
                <input type="checkbox" checked={picked.includes(r)} onChange={() => setPicked(picked.includes(r) ? picked.filter((x) => x !== r) : [...picked, r])} /> {title}</label>))}</div></>}
          {open === "won" && scope && <div className="oc-partial">
            <label><input type="checkbox" checked={partial} onChange={(e) => { setPartial(e.target.checked); if (e.target.checked && !lines.length) setLines([{ name: "", qty: 1, reason_code: "", competitor: "", competitor_price: "", currency: "CNY", winner: emptyWinner() }]); }} /> Выиграна частично — часть запроса клиента не выиграна</label>
            {scope.gaps.length > 0 && <div className="alert warn">В КП вошло не всё из запроса клиента: {scope.gaps.map((g) => `${g.name} — ${g.in_kp} из ${g.requested}`).join("; ")}. Укажите причины по невыигранному.</div>}
            {partial && <div className="oc-lines">
              {lines.map((l, i) => <div key={i} className="oc-line">
                <input className="oc-name" placeholder="что не выиграно (вид, модель)" value={l.name} onChange={(e) => setLine(i, { name: e.target.value })} />
                <input className="oc-qty" type="number" min={1} value={l.qty} onChange={(e) => setLine(i, { qty: Number(e.target.value) || 0 })} aria-label="количество" />
                <select value={l.reason_code} onChange={(e) => setLine(i, { reason_code: e.target.value })}><option value="">— причина —</option>
                  {Object.entries(scope.reasons.lost).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
                <button className="linkbtn" onClick={() => setLines(lines.filter((_, j) => j !== i))}>убрать</button>
                <WinnerPicker refs={scope} value={l.winner} onChange={(w) => setLine(i, { winner: w })} compact idp={`oc-w${i}`} />
              </div>)}
              <button className="linkbtn" onClick={() => setLines([...lines, { name: "", qty: 1, reason_code: "", competitor: "", competitor_price: "", currency: "CNY", winner: emptyWinner() }])}>+ строка</button>
            </div>}
          </div>}
          {open === "lost" && scope && <WinnerPicker refs={scope} value={win} onChange={setWin} idp="oc-win" />}
          <div className="row" style={{ marginTop: 6 }}>
            <input placeholder={open === "reopen" ? "почему возвращаем (обязательно)" : "другая причина / комментарий"} value={reason} onChange={(e) => setReason(e.target.value)} style={{ width: 420 }} />
            <button className="btn" disabled={busy || (open !== "reopen" && !scope) || !(open === "reopen" ? reason.trim() : fullReason) || !linesOk || !winOk || (open === "won" && !!scope?.gaps.length && !partial) || (open === "won" && (!handover || (handover.enabled ? !chosen || !full || !basis.trim() : deal.has_alternatives && !variant)))} onClick={submit}>Подтвердить</button>
            <button className="btn ghost" onClick={() => setOpen("")}>Отмена</button>
          </div>
          {err && <div className="alert error">{err}</div>}
        </div>)}
    </div>
  );
}
