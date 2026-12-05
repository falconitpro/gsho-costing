import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, fmtRub } from "../api";
import { askConfirm } from "../components/Dialogs";
import { Crumbs } from "../components/Levels";
import SecurityModal from "../components/SecurityModal";
import { ErrorState, Loading } from "../components/States";
import { toast } from "../toast";
import type { Me } from "../types";

/** D-284: «План и бюджет» — план продаж, выручки и поступлений по месяцам и сравнение с фактом (этап 1 финансового планирования).
 *  Права — группа «Финансовое планирование»; утверждает ЗГД. Определения — на сервере (services/finance/plan.py), экран ничего не считает. */

type Span = { plan: string | null; fact: string | null; pct: number | null; deviation: string | null };
type Line = { line: string; title: string; plan: (string | null)[]; fact: (string | null)[]; month: Span; quarter: Span; ytd: Span; year: Span };
type Metric = { title: string; lines: Line[]; total: Omit<Line, "line" | "title">; missing_amount: number; operational: number };
type Version = { id: string; year: number; title: string; kind: string; status: "draft" | "approved" | "archived"; status_title: string; fx_rates: Record<string, string>;
  reason: string; comment: string; created_by: string; approved_by: string; approved_at: string | null; created_at: string | null; based_on_id: string | null };
type Report = { year: number; months: string[]; current_month: number; version: Version | null; plan_state: "approved" | "draft" | "none";
  metrics: Record<string, Metric>; definitions: Record<string, string> };
type Fact = { on: string; amount: string | null; title: string; url: string; note: string; quality: string; line_title: string };
type Sc = { amount: string | null; pct: number | null; gap: string | null };
type FcSpan = { end: string; revenue: { plan: string | null; fact: string | null; cautious: Sc; base: Sc; optimistic: Sc };
  contracting: { plan: string | null; fact: string | null; cautious: Sc; base: Sc; optimistic: Sc } };
type FcRow = { title: string; url: string; amount: string | null; on?: string | null; note?: string; stage_title?: string; weight?: number; weighted?: string | null };
type Forecast = { available: boolean; reason?: string; quarter: FcSpan; year: FcSpan; overdue: FcRow[]; dated: FcRow[]; pipeline: FcRow[];
  portfolio_by_month: { months: (string | null)[]; later: string | null; undated: string | null }; no_price: number; method: string; weights_state: string;
  weights: Record<string, number>; weight_titles: Record<string, string> };
type Meta = { items: Version[]; can_edit: boolean; can_approve: boolean; metrics: Record<string, string>; lines: Record<string, string>; metric_lines: Record<string, string[]>; months: string[] };

const n = (v: string | null | undefined) => (v == null ? null : Number(v));
const mln = (v: string | null | undefined) => { const x = n(v); return x == null ? "—" : `${fmtRub(x / 1e6, 1)} млн`; };
const pctTone = (p: number | null) => (p == null ? "" : p >= 100 ? "ok" : p >= 80 ? "warn" : "bad");

export default function FinancePlanPage({ me }: { me: Me }) {
  const thisYear = new Date().getFullYear();
  const [year, setYear] = useState(thisYear);
  const [sp] = useSearchParams();
  const canSee = (me.perms?.fin_plan ?? 0) >= 1;
  const [view, setView] = useState<"report" | "input" | "explain">(sp.get("view") === "explain" || !canSee ? "explain" : "report");
  const [metric, setMetric] = useState("revenue");
  const [rep, setRep] = useState<Report | null>(null);
  const [err, setErr] = useState("");
  const [stamp, setStamp] = useState(0);
  const [cell, setCell] = useState<{ line?: string; month?: number; title: string } | null>(null);
  useEffect(() => { if (!canSee) return; setRep(null); setErr(""); api.get<Report>(`/api/finance/plan/report?year=${year}`).then(setRep).catch((e) => setErr((e as Error).message)); }, [year, stamp, canSee]);
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "План и бюджет" }]} />
      <div className="fp-head">
        <h1>План и бюджет</h1>
        <div className="seg" role="group" aria-label="Год">
          {[thisYear - 1, thisYear, thisYear + 1].map((y) => <button key={y} type="button" className={y === year ? "on" : ""} onClick={() => setYear(y)}>{y}</button>)}
        </div>
        <div className="tabs fp-tabs">
          {canSee && <button className={view === "report" ? "active" : ""} onClick={() => setView("report")}>План / факт</button>}
          {canSee && <button className={view === "input" ? "active" : ""} onClick={() => setView("input")}>Ввод плана</button>}
          <button className={view === "explain" ? "active" : ""} onClick={() => setView("explain")}>Отклонения и объяснения</button>
        </div>
      </div>
      {err && <ErrorState hint={err} onRetry={() => setStamp((x) => x + 1)} />}
      {view === "report" && (rep ? <ReportView rep={rep} metric={metric} setMetric={setMetric} onCell={setCell} toInput={() => setView("input")} /> : !err && <Loading card />)}
      {view === "report" && rep && (metric === "revenue" || metric === "contracting") && year === thisYear && <ForecastBlock year={year} metric={metric} stamp={stamp} />}
      {view === "input" && canSee && <InputView year={year} onSaved={() => setStamp((x) => x + 1)} />}
      {view === "explain" && <ExplainView year={year} focus={sp.get("id") || ""} />}
      {cell && rep && <FactsModal year={year} metric={metric} metricTitle={rep.metrics[metric].title} cell={cell} onClose={() => setCell(null)} />}
    </>
  );
}

function ReportView({ rep, metric, setMetric, onCell, toInput }: { rep: Report; metric: string; setMetric: (m: string) => void;
  onCell: (c: { line?: string; month?: number; title: string }) => void; toInput: () => void }) {
  const m = rep.metrics[metric];
  const cm = rep.current_month;
  return (
    <div className="card fp-card">
      {rep.plan_state === "none" && <div className="alert warn">План на {rep.year} год не задан — факт показан без сравнения. <button className="linkbtn" onClick={toInput}>Ввести план</button></div>}
      {rep.plan_state === "draft" && <div className="alert warn">План на {rep.year} год — черновик «{rep.version?.title}», ещё не утверждён ЗГД. Сравнение — с черновиком.</div>}
      {rep.plan_state === "approved" && rep.version && <p className="muted fp-note">Утверждённый план: «{rep.version.title}», утвердил {rep.version.approved_by}{rep.version.approved_at ? ` ${new Date(rep.version.approved_at).toLocaleDateString("ru-RU")}` : ""}.</p>}
      <div className="seg fp-metrics" role="group" aria-label="Показатель">
        {Object.entries(rep.metrics).map(([k, x]) => <button key={k} type="button" className={k === metric ? "on" : ""} onClick={() => setMetric(k)}>{x.title}</button>)}
      </div>
      <p className="muted fp-def">{rep.definitions[metric]}</p>
      {(m.operational > 0 || m.missing_amount > 0) && <div className="alert info">
        {m.operational > 0 && <>{metric === "receipts" ? `Временных разнесений: ${m.operational}. ` : `Оперативный факт (по доставке, без УПД): ${m.operational} записей. `}</>}
        {m.missing_amount > 0 && <>Без суммы (нет цены) и в итог не вошли: {m.missing_amount}.</>}</div>}
      <div className="fp-summary">
        {([["month", "Текущий месяц"], ["quarter", "Квартал"], ["ytd", "С начала года"], ["year", "Год"]] as const).map(([k, t]) => {
          const x = m.total[k];
          return <div key={k} className={`fp-sum ${pctTone(x.pct)}`}><small>{t}</small><b>{x.pct != null ? `${fmtRub(x.pct, 0)} %` : mln(x.fact)}</b>
            <span>факт {mln(x.fact)}{x.plan != null ? ` · план ${mln(x.plan)}` : " · план не задан"}</span>
            {x.deviation != null && <span className={Number(x.deviation) < 0 ? "txt-bad" : "fp-ok"}>{Number(x.deviation) < 0 ? "отставание " : "опережение "}{mln(String(Math.abs(Number(x.deviation))))}</span>}</div>;
        })}
      </div>
      <div className="fp-wrap"><table className="tbl fp-tbl">
        <thead><tr><th>Направление</th>{rep.months.map((mo, i) => <th key={mo} className={i + 1 === cm ? "fp-cur" : ""}>{mo}</th>)}<th>Квартал</th><th>Год</th></tr></thead>
        <tbody>
          {[...m.lines, { ...m.total, line: "", title: "Итого" } as Line].map((ln) => (
            <tr key={ln.line || "total"} className={ln.line ? "" : "fp-total"}>
              <td>{ln.title}</td>
              {rep.months.map((mo, i) => {
                const p = n(ln.plan[i]); const f = n(ln.fact[i]); const pct = p && f != null ? Math.round((f / p) * 100) : null;
                return <td key={mo} className={`fp-cell ${i + 1 === cm ? "fp-cur" : ""}`}>
                  {f != null ? <button type="button" className="fp-fact linkbtn" title="Расшифровка факта" onClick={() => onCell({ line: ln.line || undefined, month: i + 1, title: `${ln.title} · ${mo} ${rep.year}` })}>{mln(ln.fact[i])}</button>
                    : <span className="muted">—</span>}
                  <small className="muted">{p != null ? `план ${mln(ln.plan[i])}` : "план —"}</small>
                  {pct != null && <small className={`fp-pct ${pctTone(pct)}`}>{pct} %</small>}
                </td>;
              })}
              <td className="fp-cell"><b>{mln(ln.quarter.fact)}</b><small className="muted">{ln.quarter.plan != null ? `план ${mln(ln.quarter.plan)}` : "план —"}</small>{ln.quarter.pct != null && <small className={`fp-pct ${pctTone(ln.quarter.pct)}`}>{fmtRub(ln.quarter.pct, 0)} %</small>}</td>
              <td className="fp-cell"><b>{mln(ln.ytd.fact)}</b><small className="muted">{ln.year.plan != null ? `план года ${mln(ln.year.plan)}` : "план —"}</small>{ln.year.pct != null && <small className={`fp-pct ${pctTone(ln.year.pct)}`}>{fmtRub(ln.year.pct, 0)} %</small>}</td>
            </tr>))}
        </tbody>
      </table></div>
      <p className="muted fp-def">{rep.definitions.plan} Нажмите на сумму факта — откроется список сделок, отгрузок, нарядов или оплат.</p>
    </div>
  );
}

function FactsModal({ year, metric, metricTitle, cell, onClose }: { year: number; metric: string; metricTitle: string; cell: { line?: string; month?: number; title: string }; onClose: () => void }) {
  const [rows, setRows] = useState<Fact[] | null>(null);
  useEffect(() => {
    const qs = new URLSearchParams({ year: String(year), metric, ...(cell.line ? { line: cell.line } : {}), ...(cell.month ? { month: String(cell.month) } : {}) });
    api.get<{ items: Fact[] }>(`/api/finance/plan/facts?${qs}`).then((r) => setRows(r.items)).catch(() => setRows([]));
  }, [year, metric, cell]);
  return (
    <SecurityModal title={`${metricTitle}: ${cell.title}`} onClose={onClose} width={720}>
      {rows === null ? <Loading /> : rows.length === 0 ? <p className="muted">Записей нет.</p> :
        <ul className="wp-exec-drill">{rows.map((r, i) => (
          <li key={i}><Link to={r.url}>{r.title}</Link><b>{r.amount != null ? `${fmtRub(Number(r.amount), 0)} ₽` : "нет суммы"}</b>
            <span className="muted">{new Date(r.on).toLocaleDateString("ru-RU")} · {r.line_title}{r.note ? ` · ${r.note}` : ""}</span></li>))}</ul>}
    </SecurityModal>
  );
}

function InputView({ year, onSaved }: { year: number; onSaved: () => void }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [vid, setVid] = useState("");
  const [grid, setGrid] = useState<Record<string, Record<string, (string | null)[]>> | null>(null);
  const [ver, setVer] = useState<{ version: Version; can_edit: boolean; can_approve: boolean } | null>(null);
  const [fx, setFx] = useState<Record<string, string>>({});
  const [dirty, setDirty] = useState<Record<string, string | null>>({});
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const loadMeta = (pick?: string) => api.get<Meta>(`/api/finance/plan/versions?year=${year}`).then((r) => {
    setMeta(r);
    const cur = pick || r.items.find((v) => v.status === "draft")?.id || r.items.find((v) => v.status === "approved")?.id || "";
    setVid(cur);
  }).catch((e) => setErr((e as Error).message));
  useEffect(() => { setMeta(null); setVid(""); loadMeta(); }, [year]);
  useEffect(() => {
    setGrid(null); setVer(null); setDirty({});
    if (!vid) return;
    api.get<{ version: Version; grid: Record<string, Record<string, (string | null)[]>>; can_edit: boolean; can_approve: boolean }>(`/api/finance/plan/versions/${vid}`)
      .then((r) => { setGrid(r.grid); setVer(r); setFx(r.version.fx_rates || {}); }).catch((e) => setErr((e as Error).message));
  }, [vid]);
  const totals = useMemo(() => {
    if (!grid) return {} as Record<string, number>;
    const out: Record<string, number> = {};
    for (const [m, lines] of Object.entries(grid)) for (const [ln, vals] of Object.entries(lines))
      out[`${m}|${ln}`] = vals.reduce((a, v, i) => { const d = dirty[`${m}|${ln}|${i + 1}`]; return a + (d !== undefined ? Number(d || 0) : Number(v || 0) / 1e6); }, 0);
    return out;
  }, [grid, dirty]);
  if (!meta) return err ? <ErrorState hint={err} /> : <Loading card />;
  // ввод — в миллионах рублей (как думают о плане); на сервер уходят рубли
  const val = (m: string, ln: string, i: number) => { const k = `${m}|${ln}|${i + 1}`; if (dirty[k] !== undefined) return dirty[k] ?? ""; const v = grid?.[m]?.[ln]?.[i]; return v == null ? "" : String(Math.round(Number(v) / 1e4) / 100); };
  async function create(basedOn?: Version) {
    setErr(""); setBusy(true);
    try {
      const v = await api.post<Version>("/api/finance/plan/versions", { year, title: basedOn ? `${basedOn.title} (пересмотр)` : `План ${year}`, based_on_id: basedOn?.id || null, reason: basedOn ? reason : "" });
      setReason(""); await loadMeta(v.id);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function save() {
    setErr(""); setBusy(true);
    try {
      const cells = Object.entries(dirty).map(([k, v]) => { const [metric, line, month] = k.split("|"); return { metric, line, month: Number(month), amount: v === "" || v == null ? null : (Math.round(Number(v) * 1e8) / 100).toFixed(2) }; });
      const bad = cells.find((c) => c.amount != null && !Number.isFinite(Number(c.amount)));
      if (bad) { setErr("В ячейке не число — исправьте"); setBusy(false); return; }
      await api.put(`/api/finance/plan/versions/${vid}`, { cells, fx_rates: fx });
      toast("План сохранён"); setDirty({}); const r = await api.get<{ version: Version; grid: Record<string, Record<string, (string | null)[]>>; can_edit: boolean; can_approve: boolean }>(`/api/finance/plan/versions/${vid}`);
      setGrid(r.grid); setVer(r); onSaved();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function approve() {
    if (Object.keys(dirty).length) { setErr("Сначала сохраните изменения"); return; }
    if (!(await askConfirm(`Утвердить «${ver?.version.title}»? После утверждения план не меняется — правка только новой версией с причиной. Прежний утверждённый план ${year} года уйдёт в архив.`))) return;
    setBusy(true);
    try { await api.post(`/api/finance/plan/versions/${vid}/approve`); await loadMeta(vid); onSaved(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  const approved = meta.items.find((v) => v.status === "approved");
  const hasDraft = meta.items.some((v) => v.status === "draft");
  return (
    <div className="card fp-card">
      {err && <div className="alert error">{err}</div>}
      <div className="fp-ver">
        <label>Версия плана {year}
          <select value={vid} onChange={(e) => setVid(e.target.value)} disabled={!meta.items.length}>
            {!meta.items.length && <option value="">— версий нет —</option>}
            {meta.items.map((v) => <option key={v.id} value={v.id}>{v.title} · {v.status_title}</option>)}
          </select></label>
        {meta.can_edit && !meta.items.length && <button className="btn" disabled={busy} onClick={() => create()}>Создать план {year}</button>}
        {meta.can_edit && approved && !hasDraft && <span className="fp-new">
          <input placeholder="Причина пересмотра (обязательно)" value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Причина пересмотра" />
          <button className="btn ghost" disabled={busy || !reason.trim()} onClick={() => create(approved)}>Новая версия на основе утверждённой</button></span>}
      </div>
      {ver && <p className="muted fp-note">«{ver.version.title}» — {ver.version.status_title}{ver.version.created_by ? `, создал ${ver.version.created_by}` : ""}
        {ver.version.reason ? `. Причина: ${ver.version.reason}` : ""}{". Суммы — в миллионах рублей; выручка и контрактация — без НДС, поступления — с НДС."}</p>}
      {grid && meta && Object.entries(meta.metric_lines).map(([m, lines]) => (
        <section key={m} className="fp-sec">
          <h3>{meta.metrics[m]}</h3>
          <div className="fp-wrap"><table className="tbl fp-in">
            <thead><tr><th>Направление, млн ₽</th>{meta.months.map((mo) => <th key={mo}>{mo}</th>)}<th>Год</th></tr></thead>
            <tbody>{lines.map((ln) => (
              <tr key={ln}><td>{meta.lines[ln]}</td>
                {meta.months.map((mo, i) => <td key={mo}>
                  <input inputMode="decimal" aria-label={`${meta.metrics[m]}, ${meta.lines[ln]}, ${mo}`} value={val(m, ln, i)} disabled={!ver?.can_edit}
                    onChange={(e) => setDirty((d) => ({ ...d, [`${m}|${ln}|${i + 1}`]: e.target.value.replace(/\s/g, "").replace(",", ".") }))} /></td>)}
                <td className="fp-yr">{fmtRub(totals[`${m}|${ln}`] || 0, 1)}</td></tr>))}
            </tbody></table></div>
        </section>))}
      {grid && <section className="fp-sec"><h3>Бюджетный курс</h3>
        <p className="muted">Курс, по которому пересчитаны валютные планы. Факт считается по курсу ЦБ на дату события; разница — «влияние курса» (следующий этап).</p>
        <div className="fp-fx">{["USD", "EUR", "CNY"].map((c) => <label key={c}>{c}<input inputMode="decimal" value={fx[c] || ""} disabled={!ver?.can_edit}
          onChange={(e) => { setFx((x) => ({ ...x, [c]: e.target.value.replace(",", ".") })); setDirty((d) => ({ ...d })); }} /></label>)}</div></section>}
      {ver && (ver.can_edit || ver.can_approve) && <div className="asg-actions">
        {ver.can_edit && <button className="btn" disabled={busy} onClick={save}>Сохранить</button>}
        {ver.can_approve && <button className="btn ghost" disabled={busy} onClick={approve}>Утвердить план</button>}
        {!ver.can_approve && ver.version.status === "draft" && <span className="muted">Утверждает ЗГД.</span>}</div>}
    </div>
  );
}

/** D-284, этап 3: прогноз выполнения плана — три сценария на конец квартала и года, что влияет на выполнение. */
function ForecastBlock({ year, metric, stamp }: { year: number; metric: "revenue" | "contracting" | string; stamp: number }) {
  const [fc, setFc] = useState<Forecast | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { setFc(null); api.get<Forecast>(`/api/finance/plan/forecast?year=${year}`).then(setFc).catch((e) => setErr((e as Error).message)); }, [year, stamp]);
  if (err) return <div className="card"><div className="alert error">Прогноз: {err}</div></div>;
  if (!fc) return <Loading card />;
  if (!fc.available) return null;
  const key = metric === "contracting" ? "contracting" : "revenue";
  const sc = ([["cautious", "Осторожный"], ["base", "Базовый"], ["optimistic", "Оптимистичный"]] as const);
  return (
    <div className="card fp-card">
      <div className="section-head"><h2>Закроем ли план? — прогноз</h2></div>
      <p className="muted fp-def">{fc.method}</p>
      <div className="fp-fc">
        {([["quarter", "Конец квартала"], ["year", "Конец года"]] as const).map(([sp, t]) => {
          const x = fc[sp][key];
          return <div key={sp} className="fp-fc-col"><h3>{t}</h3>
            <div className="muted fp-note">план {mln(x.plan)} · факт {mln(x.fact)}</div>
            {sc.map(([k, tt]) => <div key={k} className={`fp-fc-row ${pctTone(x[k].pct)}`}><span>{tt}</span><b>{mln(x[k].amount)}</b>
              <span>{x[k].pct != null ? `${fmtRub(x[k].pct, 0)} %` : "план не задан"}{x[k].gap != null && Number(x[k].gap) < 0 ? ` · не хватает ${mln(String(-Number(x[k].gap)))}` : ""}</span></div>)}
          </div>;
        })}
      </div>
      {key === "contracting" && <p className="muted fp-note">Вероятности этапов ({fc.weights_state}): {Object.entries(fc.weights).map(([k, w]) => `${fc.weight_titles[k]} — ${Math.round(w * 100)} %`).join(", ")}.</p>}
      {fc.no_price > 0 && <p className="muted fp-note">Без цены и в прогноз не вошли: {fc.no_price}.</p>}
      {key === "revenue" ? <>
        <FcList title="Просроченные доставки — выручка «зависла»" hint="Дата доставки прошла, факта нет. Отметьте доставку или уточните дату." rows={fc.overdue} />
        <FcList title="Ожидается до конца квартала" hint="Доставки ГШО с плановой или уточнённой датой." rows={fc.dated} />
        <section className="fp-sec"><h3>Портфель по месяцам ожидаемой отгрузки</h3>
          <div className="fp-wrap"><table className="tbl fp-tbl"><thead><tr>{MONTHS_SHORT.map((m) => <th key={m}>{m}</th>)}<th>позже</th><th>без даты</th></tr></thead>
            <tbody><tr>{fc.portfolio_by_month.months.map((v, i) => <td key={i}>{Number(v) ? mln(v) : "—"}</td>)}<td>{Number(fc.portfolio_by_month.later) ? mln(fc.portfolio_by_month.later) : "—"}</td>
              <td>{Number(fc.portfolio_by_month.undated) ? mln(fc.portfolio_by_month.undated) : "—"}</td></tr></tbody></table></div></section>
      </> : <FcList title="Воронка — что дожать" hint="Сделки до подписания, по взвешенной сумме." rows={fc.pipeline} />}
    </div>
  );
}

const MONTHS_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

function FcList({ title, hint, rows }: { title: string; hint: string; rows: FcRow[] }) {
  return (
    <section className="fp-sec"><h3>{title}</h3><p className="muted fp-note">{hint}</p>
      {rows.length === 0 ? <p className="muted">Нет.</p> :
        <ul className="wp-exec-drill">{rows.map((r, i) => <li key={i}><Link to={r.url}>{r.title}</Link>
          <b>{r.weighted != null ? `${mln(r.weighted)} из ${mln(r.amount)}` : mln(r.amount)}</b>
          <span className="muted">{[r.on ? new Date(r.on).toLocaleDateString("ru-RU") : "", r.stage_title ? `${r.stage_title} · ${Math.round((r.weight || 0) * 100)} %` : "", r.note || ""].filter(Boolean).join(" · ")}</span></li>)}</ul>}
    </section>
  );
}

/** D-286: отклонения факта от плана и объяснения ответственных («блок ответов»). */
type Expl = { id: string; month_title: string; metric_title: string; line_title: string; plan: string; fact: string; deviation: string; deviation_pct: number | null;
  factors: Record<string, string>; responsible: string; due_on: string; overdue: boolean; status: string; status_title: string; reason_code: string; reason_title: string;
  comment: string; expected_on: string | null; expected_amount: string | null; measure: string; answered_by: string; reviewed_by: string; review_comment: string;
  can_answer: boolean; can_review: boolean };

function ExplainView({ year, focus }: { year: number; focus: string }) {
  const [d, setD] = useState<{ items: Expl[]; reasons: Record<string, string>; threshold: { pct: number; rub: string; state: string } } | null>(null);
  const [err, setErr] = useState("");
  const load = () => api.get<{ items: Expl[]; reasons: Record<string, string>; threshold: { pct: number; rub: string; state: string } }>(`/api/finance/plan/explanations?year=${year}`)
    .then(setD).catch((e) => setErr((e as Error).message));
  useEffect(() => { setD(null); load(); }, [year]);
  if (err) return <ErrorState hint={err} />;
  if (!d) return <Loading card />;
  return (
    <div className="card fp-card">
      <p className="muted fp-def">После закрытия месяца по утверждённому плану: если факт ниже плана больше чем на {d.threshold.pct} % и {mln(d.threshold.rub)} ({d.threshold.state}),
        ответственный объясняет причину до 5-го числа — что случилось, когда и сколько ожидается, какая мера. ЗГД принимает объяснение или возвращает с вопросом.</p>
      {d.items.length === 0 ? <p className="muted">Отклонений, требующих объяснения, за {year} год нет.</p> :
        d.items.map((e) => <ExplCard key={e.id} e={e} reasons={d.reasons} open={e.id === focus || e.can_answer || e.can_review} onDone={load} />)}
    </div>
  );
}

function ExplCard({ e, reasons, open, onDone }: { e: Expl; reasons: Record<string, string>; open: boolean; onDone: () => void }) {
  const [reason, setReason] = useState(e.reason_code || "");
  const [comment, setComment] = useState(e.comment || "");
  const [expOn, setExpOn] = useState(e.expected_on || "");
  const [expAmt, setExpAmt] = useState(e.expected_amount ? String(Math.round(Number(e.expected_amount) / 1e4) / 100) : "");
  const [measure, setMeasure] = useState(e.measure || "");
  const [rc, setRc] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function send() {
    setErr(""); setBusy(true);
    try {
      await api.post(`/api/finance/plan/explanations/${e.id}/answer`, { reason_code: reason, comment, expected_on: expOn || null,
        expected_amount: expAmt ? (Math.round(Number(expAmt.replace(",", ".")) * 1e8) / 100).toFixed(2) : null, measure });
      toast("Объяснение отправлено ЗГД"); onDone();
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  async function review(accept: boolean) {
    setErr(""); setBusy(true);
    try { await api.post(`/api/finance/plan/explanations/${e.id}/review`, { accept, comment: rc }); toast(accept ? "Объяснение принято" : "Возвращено с вопросом"); onDone(); }
    catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  return (
    <details className={`fp-expl ${e.overdue ? "overdue" : ""}`} open={open}>
      <summary><b>{e.metric_title} · {e.line_title} · {e.month_title}</b>
        <span className="txt-bad">факт {mln(e.fact)} из плана {mln(e.plan)}{e.deviation_pct != null ? ` (${fmtRub(e.deviation_pct, 0)} %)` : ""}</span>
        <span className={`badge ${e.status === "accepted" ? "ok" : e.overdue ? "bad" : "warn"}`}>{e.overdue ? "просрочено" : e.status_title}</span>
        <span className="muted">{e.responsible || "ответственный не назначен"} · срок {new Date(e.due_on).toLocaleDateString("ru-RU")}</span></summary>
      {e.factors.shift && Number(e.factors.shift) > 0 && <p className="muted fp-note">Автоматически: доставки ГШО, запланированные на этот месяц и не выполненные (сдвиг сроков), — {mln(e.factors.shift)}.</p>}
      {err && <div className="alert error">{err}</div>}
      {e.reason_code && <div className="fp-ans">
        <div><b>Причина:</b> {e.reason_title}</div><div>{e.comment}</div>
        {(e.expected_on || e.expected_amount) && <div><b>Ожидается:</b> {e.expected_amount ? mln(e.expected_amount) : ""}{e.expected_on ? ` к ${new Date(e.expected_on).toLocaleDateString("ru-RU")}` : ""}</div>}
        {e.measure && <div><b>Мера:</b> {e.measure}</div>}
        <div className="muted">Объяснил: {e.answered_by}{e.reviewed_by ? ` · проверил: ${e.reviewed_by}${e.review_comment ? ` — «${e.review_comment}»` : ""}` : ""}</div></div>}
      {e.can_answer && <div className="fp-form">
        {e.status === "returned" && e.review_comment && <div className="alert warn">Вопрос ЗГД: {e.review_comment}</div>}
        <label>Причина<select value={reason} onChange={(x) => setReason(x.target.value)}><option value="">— выберите —</option>
          {Object.entries(reasons).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label>Что случилось<textarea rows={3} value={comment} onChange={(x) => setComment(x.target.value)} placeholder="Например: две машины задержаны на границе, ДТ выпущена 28.11, доставка 03.12" /></label>
        <div className="fp-form-row"><label>Ожидается к дате<input type="date" value={expOn} onChange={(x) => setExpOn(x.target.value)} /></label>
          <label>Сумма, млн ₽<input inputMode="decimal" value={expAmt} onChange={(x) => setExpAmt(x.target.value)} /></label></div>
        <label>Мера<input value={measure} onChange={(x) => setMeasure(x.target.value)} placeholder="Что делаем, чтобы догнать план" /></label>
        <div className="asg-actions"><button className="btn" disabled={busy} onClick={send}>Отправить объяснение</button></div></div>}
      {e.can_review && <div className="fp-form">
        <label>Комментарий ЗГД (обязателен при возврате)<input value={rc} onChange={(x) => setRc(x.target.value)} /></label>
        <div className="asg-actions"><button className="btn" disabled={busy} onClick={() => review(true)}>Принять</button>
          <button className="btn ghost" disabled={busy} onClick={() => review(false)}>Вернуть с вопросом</button></div></div>}
    </details>
  );
}
