import { useEffect, useState } from "react";
import { api, fmtDate, fmtRub } from "../api";
import type { Deal } from "../types";

type DRow = { key: string; stage_id: string; code: string; title: string; kind: string; position_id: string | null; batch_id: string | null;
  plan_on: string | null; forecast_on: string | null; actual_on: string | null; deviation_days: number | null;
  plan_amount: number | null; actual_amount: number | null; currency: string; breach: boolean; date_status?: string; overdue_days?: number; forecast_stale?: boolean };
type Group = { batch_id: string | null; name: string; position_ids: string[]; dates: DRow[] };
type PRow = { position_id: string; name: string; qty: number | null; batch_id: string | null; price_rub: number | null; plan_cost_rub: number | null;
  fact_cost_rub: number | null; forecast_cost_rub: number | null; plan_margin_pct: number | null; forecast_margin_pct: number | null; margin_dev_pp: number | null };
type Totals = { revenue_rub: number | null; forecast_revenue_rub?: number | null; forecast_revenue_source?: string; forecast_revenue_gaps?: string[]; plan_cost_rub: number | null; forecast_cost_rub: number | null; plan_profit_rub: number | null; forecast_profit_rub: number | null;
  plan_margin_pct: number | null; forecast_margin_pct: number | null; margin_dev_pp: number | null; fact_revenue_rub: number | null; fact_cost_rub: number | null; fact_margin_pct: number | null };
type Report = { baseline: { seq: number; created_at: string | null }; thresholds: { date_days: number; margin_pp: number }; groups: Group[]; payments: DRow[];
  money: { positions: PRow[]; totals: Totals } | null; position_names: Record<string, string> };
type Note = { id: string; key: string; kind: string; title: string; plan_value: string; fact_value: string; deviation: number | null; deviation_now: number | null;
  reason: string; status: string; explained_by: string; explained_at: string | null; can_explain: boolean };
type Summary = { money: Totals | null; dates: { delivery_dev_days: number | null; max_delay_days: number | null; late_stages: number };
  deviations: { title: string; kind: string; deviation: number | null; reason: string; status: string }[];
  outcome: { partial: boolean; lost_lines: { name: string; qty: number; reason: string }[] } };
type Resp = { full: boolean; closed: boolean; closing_summary: Summary | null; notes: Note[]; report?: Report | null };

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(2).replace(".", ",")} %`);
const pp = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2).replace(".", ",")} п.п.`);
const days = (v: number | null | undefined) => (v == null ? "—" : v === 0 ? "в срок" : `${v > 0 ? "+" : ""}${v} дн.`);
const devCls = (bad: boolean, v: number | null | undefined) => "badge " + (bad ? "bad" : v ? "warn" : "ok");
function DateDeviation({ x }: { x: DRow }) {
  const late = x.date_status === "overdue" || x.date_status === "completed_late" || x.date_status === "missing_stage";
  const title = x.date_status === "missing_stage" ? "этап не найден" : x.date_status === "no_plan" ? "нет плана" : x.date_status === "overdue" ? `просрочено ${x.overdue_days} дн.` : x.date_status === "pending" ? "ожидается" : days(x.deviation_days);
  return <span className={devCls(x.breach || late, x.deviation_days)} title={x.forecast_stale ? "Прогнозная дата уже прошла, факт не зарегистрирован" : undefined}>{title}</span>;
}
const unit = (n: Note) => (n.kind === "date" ? "дн." : "п.п.");

/** D-322 (этап 6в): план/факт по позициям и группам поставки относительно снимка плана на подписании; причины отклонений; итог. */
export default function PlanVsFact({ deal }: { deal: Deal }) {
  const [r, setR] = useState<Resp | null>(null);
  const [msg, setMsg] = useState("");
  const [txt, setTxt] = useState<Record<string, string>>({});
  const load = () => api.get<Resp>(`/api/deals/${deal.id}/plan-vs-fact`).then(setR).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, [deal.id]);
  if (!r) return msg ? <div className="card"><div className="alert error">{msg}</div></div> : null;
  const rep = r.report;
  if (!r.full && r.notes.length === 0) return null;

  async function explain(n: Note) {
    try { await api.post(`/api/deals/${deal.id}/plan-vs-fact/notes/${n.id}`, { reason: txt[n.id] || "" }); setTxt({ ...txt, [n.id]: "" }); setMsg("Причина записана"); await load(); }
    catch (e) { setMsg((e as Error).message); }
  }
  const thr = rep?.thresholds;
  const T = rep?.money?.totals;
  const cs = r.closing_summary;

  return (
    <div className="card">
      <h2 className="bl-h">План/факт по плану на подписании</h2>
      {thr && <div className="muted bl-note">Сравнение со снимком №{rep!.baseline.seq} от {fmtDate(rep!.baseline.created_at)}. Срок позже плана больше чем на {thr.date_days} дн. или маржа
        отличается больше чем на {String(thr.margin_pp).replace(".", ",")} п.п. — ответственный получает задачу указать причину. Прогноз учитывает уточнённые даты, затраты и текущую выручку без НДС. Маржа по позициям рассчитывается от цены снимка.</div>}
      {msg && <div className="alert info">{msg}</div>}

      {cs && (
        <div className="pvf-sum">
          <h3 className="bl-h3">Итог сделки</h3>
          <div className="bl-kpi">
            <div><span className="l">Маржа по плану</span><b>{pct(cs.money?.plan_margin_pct)}</b></div>
            <div><span className="l">Маржа факт</span><b>{pct(cs.money?.fact_margin_pct)}</b></div>
            <div><span className="l">Отклонение маржи</span><b>{pp(cs.money?.margin_dev_pp)}</b></div>
            <div><span className="l">Поставка к плану</span><b>{days(cs.dates.delivery_dev_days)}</b></div>
            <div><span className="l">Этапов с опозданием</span><b>{cs.dates.late_stages}</b></div>
          </div>
          {cs.deviations.length > 0 && <ul className="pvf-list">{cs.deviations.map((d, i) => <li key={i}><b>{d.title}</b> ({d.kind === "date" ? days(d.deviation) : pp(d.deviation)}): {d.reason || <span className="muted">причина не указана</span>}</li>)}</ul>}
          {cs.outcome.partial && cs.outcome.lost_lines.length > 0 && <div className="muted bl-sub">Не выиграно по запросу клиента: {cs.outcome.lost_lines.map((x) => `${x.name} — ${x.qty} (${x.reason})`).join("; ")}</div>}
        </div>)}

      {T && (
        <div className="bl-kpi">
          <div><span className="l">Маржа по плану</span><b>{pct(T.plan_margin_pct)}</b></div>
          <div><span className="l">Маржа прогноз</span><b>{pct(T.forecast_margin_pct)}</b> <span className={devCls(thr != null && T.margin_dev_pp != null && Math.abs(T.margin_dev_pp) > thr.margin_pp, T.margin_dev_pp)}>{pp(T.margin_dev_pp)}</span></div>
          <div><span className="l">Выручка без НДС: план → прогноз, ₽</span><b>{fmtRub(T.revenue_rub)} → {fmtRub(T.forecast_revenue_rub)}</b>{T.forecast_revenue_source === "baseline" && <span className="muted">по снимку</span>}</div>
          <div><span className="l">Себестоимость план → прогноз, ₽</span><b>{fmtRub(T.plan_cost_rub)} → {fmtRub(T.forecast_cost_rub)}</b></div>
          <div><span className="l">Факт: выручка / расход, ₽</span><b>{T.fact_revenue_rub == null ? "—" : fmtRub(T.fact_revenue_rub)} / {T.fact_cost_rub == null ? "—" : fmtRub(T.fact_cost_rub)}</b></div>
        </div>)}

      {rep?.money && rep.money.positions.length > 0 && (
        <div className="bl-scroll">
          <table className="bl-tbl">
            <thead><tr><th>Позиция</th><th className="num">Себестоимость план, ₽</th><th className="num">Факт, ₽</th><th className="num">Прогноз, ₽</th><th className="num">Маржа план</th><th className="num">Маржа прогноз</th><th className="num">Отклонение</th></tr></thead>
            <tbody>{rep.money.positions.map((p) => (
              <tr key={p.position_id}><td>{p.name}</td><td className="num">{fmtRub(p.plan_cost_rub)}</td><td className="num">{p.fact_cost_rub == null ? <span className="muted">нет</span> : fmtRub(p.fact_cost_rub)}</td>
                <td className="num">{fmtRub(p.forecast_cost_rub)}</td><td className="num">{pct(p.plan_margin_pct)}</td><td className="num">{pct(p.forecast_margin_pct)}</td>
                <td className="num"><span className={devCls(thr != null && p.margin_dev_pp != null && Math.abs(p.margin_dev_pp) > thr.margin_pp, p.margin_dev_pp)}>{pp(p.margin_dev_pp)}</span></td></tr>))}</tbody>
          </table>
        </div>)}

      {rep && rep.groups.map((g) => g.dates.length > 0 && (
        <div key={g.batch_id || g.name} className="pvf-group">
          <h3 className="bl-h3">{g.name}{g.position_ids.length > 0 && <span className="muted bl-sub"> · {g.position_ids.map((id) => rep.position_names[id]).filter(Boolean).join(", ")}</span>}</h3>
          <div className="bl-scroll">
            <table className="bl-tbl">
              <thead><tr><th>Этап</th><th className="num">План</th><th className="num">Прогноз</th><th className="num">Факт</th><th className="num">Отклонение</th></tr></thead>
              <tbody>{g.dates.map((x) => (
                <tr key={x.key}><td>{x.title}</td><td className="num">{x.plan_on ? fmtDate(x.plan_on) : "—"}</td><td className="num">{x.actual_on ? "" : x.forecast_on ? fmtDate(x.forecast_on) : "—"}</td>
                  <td className="num">{x.actual_on ? <b>{fmtDate(x.actual_on)}</b> : ""}</td><td className="num"><DateDeviation x={x} /></td></tr>))}</tbody>
            </table>
          </div>
        </div>))}

      {rep && rep.payments.length > 0 && (
        <div className="pvf-group">
          <h3 className="bl-h3">Платежи</h3>
          <div className="bl-scroll">
            <table className="bl-tbl">
              <thead><tr><th>Платёж</th><th className="num">План</th><th className="num">Сумма план</th><th className="num">Факт</th><th className="num">Сумма факт</th><th className="num">Отклонение</th></tr></thead>
              <tbody>{rep.payments.map((x) => (
                <tr key={x.key}><td>{x.title}</td><td className="num">{x.plan_on ? fmtDate(x.plan_on) : "—"}</td><td className="num">{x.plan_amount != null ? `${fmtRub(x.plan_amount)} ${x.currency}` : "—"}</td>
                  <td className="num">{x.actual_on ? fmtDate(x.actual_on) : x.forecast_on ? <span className="muted">ожид. {fmtDate(x.forecast_on)}</span> : "—"}</td>
                  <td className="num">{x.actual_amount != null ? `${fmtRub(x.actual_amount)} ${x.currency}` : "—"}</td><td className="num"><DateDeviation x={x} /></td></tr>))}</tbody>
            </table>
          </div>
        </div>)}

      {r.notes.length > 0 && (
        <div className="pvf-group">
          <h3 className="bl-h3">Отклонения и причины</h3>
          <div className="pvf-notes">{r.notes.map((n) => (
            <div key={n.id} className={"pvf-note" + (n.status === "open" ? " open" : "")}>
              <div><b>{n.title}</b>{n.deviation_now != null && <> · <span className={"badge " + (n.status === "open" ? "bad" : "warn")}>{n.deviation_now > 0 ? "+" : ""}{String(n.deviation_now).replace(".", ",")} {unit(n)}</span></>}
                {n.kind === "date" && n.plan_value && <span className="muted bl-sub"> план {fmtDate(n.plan_value)} → {fmtDate(n.fact_value)}</span>}</div>
              {n.status === "explained" && <div className="pvf-reason">{n.reason}<span className="muted bl-sub"> — {n.explained_by}, {fmtDate(n.explained_at)}</span></div>}
              {n.can_explain && (n.status === "open" || !n.reason) && (
                <div className="row pvf-form">
                  <input placeholder="причина отклонения" value={txt[n.id] || ""} onChange={(e) => setTxt({ ...txt, [n.id]: e.target.value })} />
                  <button type="button" className="btn" disabled={(txt[n.id] || "").trim().length < 3} onClick={() => explain(n)}>Записать причину</button>
                </div>)}
            </div>))}</div>
        </div>)}
    </div>
  );
}
