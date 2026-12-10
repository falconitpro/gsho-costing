import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, fmtPct, fmtRub } from "../api";
import type { ScenarioResult } from "../types";

/** Примерка цены (D-313): пробные цены клиенту → все показатели сделки. Ничего не сохраняется, пока цену не зафиксировали. */
export type TrialMode = "net" | "gross" | "markup" | "margin";
export interface TrialInput { mode: "amount" | "markup" | "margin"; value: number; currency?: string; vat_included?: boolean; per_unit?: boolean }
export interface TrialResult {
  input: TrialInput; price_rub: number; currency: string; rate: number; unit_amount: number; units: number; vat_pct: number; threshold_pct: number;
  result: Record<"pessimistic" | "base" | "optimistic", ScenarioResult>;
  approval: { commercial: boolean; financial: boolean; general: boolean; reasons: string[] };
  warnings: string[];
}
export interface TrialView { label: string; trial: TrialResult }

const MODES: [TrialMode, string][] = [["net", "сумма без НДС"], ["gross", "сумма с НДС"], ["markup", "наценка, %"], ["margin", "целевая маржа, %"]];
const toInput = (m: TrialMode, v: number, currency: string): TrialInput =>
  m === "markup" || m === "margin" ? { mode: m, value: v } : { mode: "amount", value: v, currency, vat_included: m === "gross", per_unit: true };

export default function PriceTrial({ dealId, vid, current, units, dealCur, dealRate, vatPct, threshold, canFix, viewing, onView, onFixed }: {
  dealId: string; vid: string; current?: ScenarioResult; units: number; dealCur: string; dealRate: number; vatPct: number; threshold: number;
  canFix: boolean; viewing: string | null; onView: (v: TrialView | null) => void; onFixed: () => void;
}) {
  const [mode, setMode] = useState<TrialMode>("net");
  const [values, setValues] = useState<string[]>(["", ""]);
  const [res, setRes] = useState<(TrialResult | null)[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const seq = useRef(0);

  const nums = values.map((v) => Number(String(v).replace(",", ".")));
  const filled = nums.map((n, i) => (values[i] !== "" && Number.isFinite(n) && n > 0 ? i : -1)).filter((i) => i >= 0);
  const key = JSON.stringify([vid, mode, values]);
  useEffect(() => {
    if (!filled.length) { setRes([]); return; }
    const my = ++seq.current;
    const t = window.setTimeout(() => {
      api.post<{ trials: TrialResult[] }>(`/api/deals/${dealId}/price/preview`, { variant_id: vid, trials: filled.map((i) => toInput(mode, nums[i], dealCur)) })
        .then((r) => { if (my !== seq.current) return; const out: (TrialResult | null)[] = values.map(() => null); filled.forEach((i, k) => { out[i] = r.trials[k]; }); setRes(out); setErr(""); })
        .catch((e) => { if (my === seq.current) setErr((e as Error).message); });
    }, 450);
    return () => window.clearTimeout(t);
  }, [key]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { onView(null); setValues(["", ""]); setRes([]); }, [vid]);   // eslint-disable-line react-hooks/exhaustive-deps

  const label = (i: number) => `Цена ${String.fromCharCode(65 + i)}`;
  const inDeal = (rub?: number | null) => (rub == null ? "—" : dealCur !== "RUB" && dealRate ? `${fmtRub(rub / dealRate)} ${dealCur}` : `${fmtRub(rub)} ₽`);
  const per = (rub?: number | null) => (rub == null ? null : rub / units);
  const delta = (a?: number | null, b?: number | null, pp = false) => {
    if (a == null || b == null) return null;
    const d = pp ? a - b : b ? ((a - b) / Math.abs(b)) * 100 : 0;
    if (Math.abs(d) < 0.005) return null;
    return <small className={"pt-delta " + (d > 0 ? "up" : "down")}>{d > 0 ? "+" : "−"}{Math.abs(d).toFixed(1).replace(".", ",")}{pp ? " п.п." : " %"}</small>;
  };
  const visas = (t?: TrialResult | null, cur?: boolean) => {
    if (cur) return "—";
    if (!t) return "";
    const v = ["КД", t.approval.financial && "ФД", t.approval.general && "ЗГД"].filter(Boolean).join(" + ");
    return <span className={"badge " + (t.approval.general ? "bad" : t.approval.financial ? "warn" : "ok")}>{v}</span>;
  };
  const marginCls = (m?: number | null, thr = threshold) => (m == null ? "" : m < 0 ? "bad" : m < thr ? "warn" : "ok");

  async function fix(i: number) {
    const t = res[i];
    if (!t) return;
    setBusy(true);
    try {
      await api.post(`/api/deals/${dealId}/price`, { variant_id: vid, ...t.input });
      onView(null); setValues(["", ""]); setRes([]); setErr(""); onFixed();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  type Row = [string, (s?: ScenarioResult, t?: TrialResult | null, cur?: boolean) => ReactNode];
  const rows: Row[] = [
    [`Цена${units > 1 ? " за 1 шт." : ""} без НДС`, (s) => <><b>{inDeal(per(s?.price_rub))}</b>{s !== current && delta(s?.price_rub, current?.price_rub)}</>],
    [`с НДС ${vatPct} %`, (s) => inDeal(per(s?.price_rub != null ? s.price_rub * (1 + vatPct / 100) : null))],
    ["Маржа (базовый)", (s, t) => <><b className={"pt-m " + marginCls(s?.margin_pct, t?.threshold_pct)}>{fmtPct(s?.margin_pct)}</b>{s !== current && delta(s?.margin_pct, current?.margin_pct, true)}</>],
    ["Маржа: пессим. / оптим.", (_s, t, cur) => {
      const p = cur ? undefined : t?.result.pessimistic, o = cur ? undefined : t?.result.optimistic;
      return cur ? <span className="muted">см. таблицу</span> : <><span className={marginCls(p?.margin_pct, t?.threshold_pct)}>{fmtPct(p?.margin_pct)}</span> / {fmtPct(o?.margin_pct)}</>;
    }],
    [`Прибыль${units > 1 ? ` за ${units} шт.` : ""}`, (s) => <>{inDeal(s?.profit_rub)}{s !== current && delta(s?.profit_rub, current?.profit_rub)}</>],
    ["Наценка", (s) => fmtPct(s?.markup_pct)],
    ["Кассовый разрыв", (s) => <>{inDeal(s?.cash_gap.amount_rub)} <span className="muted">· {s?.cash_gap.days ?? 0} дн.</span></>],
    ["Стоимость денег", (s) => inDeal(s?.items_rub?.finance)],
    ["Кто визирует", (_s, t, cur) => visas(t, cur)],
  ];
  const cols = values.map((_, i) => i);

  return (
    <div className="card pt">
      <div className="row pt-head">
        <b>Примерка цены</b>
        <span className="muted">показатели по пробным ценам; в историю цен и журнал ничего не пишется, пока цену не зафиксировали</span>
      </div>
      <div className="row pt-ctl">
        <select value={mode} onChange={(e) => setMode(e.target.value as TrialMode)}>{MODES.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
        <span className="muted">{mode === "net" || mode === "gross" ? `${dealCur}${units > 1 ? ", за 1 шт." : ""}` : "цена подбирается под показатель"}</span>
      </div>
      {err && <div className="alert error">{err}</div>}
      <div className="pt-scroll">
        <table className="pt-table no-cards">
          <thead><tr><th />
            <th className="pt-cur">Сейчас</th>
            {cols.map((i) => <th key={i} className={viewing === label(i) ? "pt-on" : ""}>
              <div className="pt-colhead">{label(i)}
                {values.length > 1 && <button className="btn ghost pt-x" title="убрать" onClick={() => { const v = values.filter((_, k) => k !== i); setValues(v); setRes(res.filter((_, k) => k !== i)); if (viewing === label(i)) onView(null); }}>×</button>}</div>
              <input type="number" value={values[i]} placeholder={mode === "margin" || mode === "markup" ? "%" : "сумма"} onChange={(e) => { const v = [...values]; v[i] = e.target.value; setValues(v); }} />
            </th>)}
            {values.length < 4 && <th><button className="btn ghost" onClick={() => setValues([...values, ""])} title="добавить пробную цену">+ цена</button></th>}
          </tr></thead>
          <tbody>
            {rows.map(([t, f]) => <tr key={t}><td className="muted">{t}</td><td className="pt-cur">{f(current, null, true)}</td>
              {cols.map((i) => <td key={i} className={viewing === label(i) ? "pt-on" : ""}>{res[i] ? f(res[i]!.result.base, res[i]) : <span className="muted">—</span>}</td>)}
              {values.length < 4 && <td />}</tr>)}
            <tr><td /><td className="pt-cur" />
              {cols.map((i) => <td key={i} className={viewing === label(i) ? "pt-on" : ""}>{res[i] && <div className="pt-act">
                {viewing === label(i)
                  ? <button className="btn ghost" onClick={() => onView(null)}>вернуть текущую</button>
                  : <button className="btn ghost" onClick={() => onView({ label: label(i), trial: res[i]! })} title="все таблицы и графики экрана — по этой цене">показать на экране</button>}
                {canFix && <button className="btn" disabled={busy} onClick={() => fix(i)} title="назначить эту цену — запись в историю цен и журнал">Зафиксировать</button>}
              </div>}</td>)}
              {values.length < 4 && <td />}</tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}
