import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, fmtRub } from "../api";
import { numInput } from "../numberInput";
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
type Ent = { id: string; code: string; name: string };
type Pay = { quarter_from: string; quarter_to: string; due: string; paid: string; rest: string; overdue: string; pct: number | null; method: string;
  rows: { title: string; on: string; amount: string; overdue: boolean; url: string }[] };
type Report = { year: number; months: string[]; current_month: number; version: Version | null; plan_state: "approved" | "draft" | "none";
  metrics: Record<string, Metric>; definitions: Record<string, string>; entities: Ent[]; entity_id: string | null; payments: Pay | null };
type Fact = { on: string; amount: string | null; title: string; url: string; note: string; quality: string; line_title: string };
type Sc = { amount: string | null; pct: number | null; gap: string | null };
type FcSpan = { end: string; revenue: { plan: string | null; fact: string | null; cautious: Sc; base: Sc; optimistic: Sc };
  contracting: { plan: string | null; fact: string | null; cautious: Sc; base: Sc; optimistic: Sc } };
type FcRow = { title: string; url: string; amount: string | null; on?: string | null; note?: string; stage_title?: string; weight?: number; weighted?: string | null };
type Forecast = { available: boolean; reason?: string; quarter: FcSpan; year: FcSpan; overdue: FcRow[]; dated: FcRow[]; pipeline: FcRow[];
  portfolio_by_month: { months: (string | null)[]; later: string | null; undated: string | null }; no_price: number; method: string; weights_state: string;
  weights: Record<string, number>; weight_titles: Record<string, string> };
type FxAi = { year: number; suggest: Record<string, { rate: string; comment: string; cbr_now: string }>; dropped: string[]; source: string; note: string };
type Meta = { items: Version[]; can_edit: boolean; can_approve: boolean; metrics: Record<string, string>; lines: Record<string, string>; metric_lines: Record<string, string[]>; months: string[];
  entities: Ent[]; can_fx: boolean; fx_hint: Record<string, { cbr: string; on: string; avg90: string }> };

const n = (v: string | null | undefined) => (v == null ? null : Number(v));
const mln = (v: string | null | undefined) => { const x = n(v); return x == null ? "—" : `${fmtRub(x / 1e6, 1)} млн`; };
const pctTone = (p: number | null) => (p == null ? "" : p >= 100 ? "ok" : p >= 80 ? "warn" : "bad");

export default function FinancePlanPage({ me }: { me: Me }) {
  const thisYear = new Date().getFullYear();
  const [year, setYear] = useState(thisYear);
  const [sp] = useSearchParams();
  const canSee = (me.perms?.fin_plan ?? 0) >= 1;
  const codes = me.roles.map((r) => r.code);
  const bookkeeper = (me.perms?.fin_plan ?? 0) >= 2 || ((me.perms?.finance_section ?? 0) >= 1 && codes.some((c) => ["accountant", "payroll", "fd", "gd"].includes(c)));
  const finSec = (me.perms?.finance_section ?? 0) >= 1;
  const docsAccess = canSee || codes.some((c) => ["accountant", "payroll", "fd", "gd"].includes(c));
  const [view, setView] = useState<"report" | "input" | "explain" | "pnl" | "cash" | "docs">(sp.get("view") === "docs" && docsAccess ? "docs" : sp.get("view") === "cash" && canSee && finSec ? "cash" : sp.get("view") === "explain" ? "explain" : sp.get("view") === "pnl" || (!canSee && bookkeeper) ? "pnl" : !canSee ? "explain" : "report");
  const [metric, setMetric] = useState("revenue");
  const [rep, setRep] = useState<Report | null>(null);
  const [err, setErr] = useState("");
  const [stamp, setStamp] = useState(0);
  const [cell, setCell] = useState<{ line?: string; month?: number; title: string } | null>(null);
  const [ent, setEnt] = useState("");
  useEffect(() => { if (!canSee) return; setRep(null); setErr(""); api.get<Report>(`/api/finance/plan/report?year=${year}${ent ? `&entity_id=${ent}` : ""}`).then(setRep).catch((e) => setErr((e as Error).message)); }, [year, stamp, canSee, ent]);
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
          {(canSee || bookkeeper) && <button className={view === "pnl" ? "active" : ""} onClick={() => setView("pnl")}>Доходы и расходы (БДР)</button>}
          {canSee && finSec && <button className={view === "cash" ? "active" : ""} onClick={() => setView("cash")}>Движение денег (БДДС)</button>}
          {docsAccess && <button className={view === "docs" ? "active" : ""} onClick={() => setView("docs")}>УПД и акты</button>}
          <button className={view === "explain" ? "active" : ""} onClick={() => setView("explain")}>Отклонения и объяснения</button>
        </div>
      </div>
      {err && <ErrorState hint={err} onRetry={() => setStamp((x) => x + 1)} />}
      {view === "report" && rep && rep.entities.length > 1 && <div className="seg fp-ent" role="group" aria-label="Компания группы">
        <button type="button" className={!ent ? "on" : ""} onClick={() => setEnt("")}>Вся группа</button>
        {rep.entities.map((x) => <button key={x.id} type="button" className={ent === x.id ? "on" : ""} onClick={() => setEnt(x.id)}>{x.name}</button>)}</div>}
      {view === "report" && (rep ? <ReportView rep={rep} metric={metric} setMetric={setMetric} onCell={setCell} toInput={() => setView("input")} /> : !err && <Loading card />)}
      {view === "report" && rep?.payments && metric === "revenue" && <PaymentsBlock p={rep.payments} />}
      {view === "report" && rep && (metric === "revenue" || metric === "contracting") && year === thisYear && <ForecastBlock year={year} metric={metric} stamp={stamp} />}
      {view === "input" && canSee && <InputView year={year} onSaved={() => setStamp((x) => x + 1)} />}
      {view === "explain" && <ExplainView year={year} focus={sp.get("id") || ""} />}
      {view === "pnl" && canSee && <PnlView year={year} stamp={stamp} />}
      {view === "cash" && canSee && finSec && <CashView year={year} stamp={stamp} />}
      {view === "docs" && docsAccess && <DocsView year={year} onChanged={() => setStamp((x) => x + 1)} />}
      {view === "pnl" && bookkeeper && <AssignPanel year={year} onDone={() => setStamp((x) => x + 1)} />}
      {cell && rep && <FactsModal year={year} metric={metric} metricTitle={rep.metrics[metric].title} cell={cell} entity={ent} onClose={() => setCell(null)} />}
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

function FactsModal({ year, metric, metricTitle, cell, entity, onClose }: { year: number; metric: string; metricTitle: string; cell: { line?: string; month?: number; title: string }; entity: string; onClose: () => void }) {
  const [rows, setRows] = useState<Fact[] | null>(null);
  useEffect(() => {
    const qs = new URLSearchParams({ year: String(year), metric, ...(cell.line ? { line: cell.line } : {}), ...(cell.month ? { month: String(cell.month) } : {}), ...(entity ? { entity_id: entity } : {}) });
    api.get<{ items: Fact[] }>(`/api/finance/plan/facts?${qs}`).then((r) => setRows(r.items)).catch(() => setRows([]));
  }, [year, metric, cell, entity]);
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
  const [xl, setXl] = useState<{ changed: number; errors: string[] } | null>(null);
  const [xlFile, setXlFile] = useState<File | null>(null);
  const [ient, setIent] = useState("");
  const [fxAi, setFxAi] = useState<FxAi | null>(null);
  const loadMeta = (pick?: string) => api.get<Meta>(`/api/finance/plan/versions?year=${year}`).then((r) => {
    setMeta(r);
    const cur = pick || r.items.find((v) => v.status === "draft")?.id || r.items.find((v) => v.status === "approved")?.id || "";
    setVid(cur);
  }).catch((e) => setErr((e as Error).message));
  useEffect(() => { setMeta(null); setVid(""); loadMeta(); }, [year]);
  useEffect(() => {
    setGrid(null); setVer(null); setDirty({});
    if (!vid) return;
    api.get<{ version: Version; grid: Record<string, Record<string, (string | null)[]>>; can_edit: boolean; can_approve: boolean }>(`/api/finance/plan/versions/${vid}${ient ? `?entity_id=${ient}` : ""}`)
      .then((r) => { setGrid(r.grid); setVer(r); setFx(r.version.fx_rates || {}); }).catch((e) => setErr((e as Error).message));
  }, [vid, ient]);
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
      await api.put(`/api/finance/plan/versions/${vid}`, { cells, entity_id: ient, ...(meta?.can_fx && !ient ? { fx_rates: fx } : {}) });
      toast("План сохранён"); setDirty({}); const r = await api.get<{ version: Version; grid: Record<string, Record<string, (string | null)[]>>; can_edit: boolean; can_approve: boolean }>(`/api/finance/plan/versions/${vid}${ient ? `?entity_id=${ient}` : ""}`);
      setGrid(r.grid); setVer(r); onSaved();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function approve() {
    if (Object.keys(dirty).length) { setErr("Сначала сохраните изменения"); return; }
    if (!(await askConfirm(`Утвердить «${ver?.version.title}»? После утверждения план не меняется — правка только новой версией с причиной. Прежний утверждённый план ${year} года уйдёт в архив.`))) return;
    setBusy(true);
    try { await api.post(`/api/finance/plan/versions/${vid}/approve`); await loadMeta(vid); onSaved(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function uploadXlsx(f: File) {
    if (Object.keys(dirty).length) { setErr("Сначала сохраните или отмените изменения на экране"); return; }
    setErr(""); setBusy(true);
    try { setXlFile(f); setXl(await api.upload<{ changed: number; errors: string[] }>(`/api/finance/plan/versions/${vid}/xlsx`, f)); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function applyXlsx() {
    if (!xlFile) return;
    setBusy(true);
    try {
      await api.upload(`/api/finance/plan/versions/${vid}/xlsx?apply=true`, xlFile); setXl(null); setXlFile(null); toast("План загружен из Excel");
      const r = await api.get<{ version: Version; grid: Record<string, Record<string, (string | null)[]>>; can_edit: boolean; can_approve: boolean }>(`/api/finance/plan/versions/${vid}`);
      setGrid(r.grid); setVer(r); onSaved();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function suggestFx() {
    setErr(""); setBusy(true);
    try { setFxAi(await api.post<FxAi>(`/api/finance/plan/fx-suggest?year=${year}`)); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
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
      {meta.entities.length > 1 && <div className="seg fp-ent" role="group" aria-label="План по компании группы">
        <button type="button" className={!ient ? "on" : ""} onClick={() => { if (Object.keys(dirty).length) { setErr("Сначала сохраните изменения"); return; } setIent(""); }}>Вся группа</button>
        {meta.entities.map((x) => <button key={x.id} type="button" className={ient === x.id ? "on" : ""} onClick={() => { if (Object.keys(dirty).length) { setErr("Сначала сохраните изменения"); return; } setIent(x.id); }}>{x.name}</button>)}</div>}
      {ient && <p className="muted fp-note">Дополнительно: план компании группы (контрактация, выручка, поступления). Главный план — «Вся группа»; план компании для сравнения на «План / факт» с выбранной компанией.</p>}
      {ver && !ient && <div className="fp-xlsx">
        <button className="btn ghost" onClick={() => api.download(`/api/finance/plan/versions/${vid}/xlsx`, `План ${year}.xlsx`).catch((e) => setErr((e as Error).message))}>Скачать в Excel</button>
        {ver.can_edit && <label className="btn ghost">Загрузить из Excel<input type="file" accept=".xlsx" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) uploadXlsx(f); }} /></label>}
        <span className="muted">Суммы — в млн ₽; загрузка — только в черновик, сначала предпросмотр.</span></div>}
      {xl && <div className={`alert ${xl.errors.length ? "error" : "info"}`}>
        {xl.errors.length ? <>В файле ошибки — ничего не записано:<ul>{xl.errors.map((x, i) => <li key={i}>{x}</li>)}</ul></>
          : xl.changed ? <>Из файла изменится ячеек: {xl.changed}. <button className="btn" disabled={busy} onClick={applyXlsx}>Записать в черновик</button> <button className="linkbtn" onClick={() => setXl(null)}>Отмена</button></>
          : <>В файле нет изменений по сравнению с черновиком. <button className="linkbtn" onClick={() => setXl(null)}>Закрыть</button></>}</div>}
      {ver && <p className="muted fp-note">«{ver.version.title}» — {ver.version.status_title}{ver.version.created_by ? `, создал ${ver.version.created_by}` : ""}
        {ver.version.reason ? `. Причина: ${ver.version.reason}` : ""}{". Суммы — в миллионах рублей; выручка и контрактация — без НДС, поступления — с НДС."}</p>}
      {grid && meta && Object.entries(meta.metric_lines).filter(([m]) => !ient || ["contracting", "revenue", "receipts"].includes(m)).map(([m, lines]) => (
        <section key={m} className="fp-sec">
          <h3>{meta.metrics[m]}</h3>
          <div className="fp-wrap"><table className="tbl fp-in">
            <thead><tr><th>Направление, млн ₽</th>{meta.months.map((mo) => <th key={mo}>{mo}</th>)}<th>Год</th></tr></thead>
            <tbody>{lines.map((ln) => (
              <tr key={ln}><td>{meta.lines[ln]}</td>
                {meta.months.map((mo, i) => <td key={mo}>
                  <input inputMode="decimal" aria-label={`${meta.metrics[m]}, ${meta.lines[ln]}, ${mo}`} value={val(m, ln, i)} disabled={!ver?.can_edit}
                    onChange={(e) => setDirty((d) => ({ ...d, [`${m}|${ln}|${i + 1}`]: numInput(e.target.value) }))} /></td>)}
                <td className="fp-yr">{fmtRub(totals[`${m}|${ln}`] || 0, 1)}</td></tr>))}
            </tbody></table></div>
        </section>))}
      {grid && !ient && <section className="fp-sec"><h3>Бюджетный курс</h3>
        <p className="muted">Курс, по которому пересчитаны валютные планы. Утверждают ФД и ЗГД; подсказка — курс ЦБ сегодня и средний за 90 дней.</p>
        <div className="fp-fx">{["USD", "EUR", "CNY"].map((c) => <label key={c}>{c}<input inputMode="decimal" value={fx[c] || ""} disabled={!ver?.can_edit || !meta.can_fx}
          onChange={(e) => setFx((x) => ({ ...x, [c]: numInput(e.target.value) }))} />
          {meta.fx_hint[c] && <small className="muted">ЦБ {meta.fx_hint[c].cbr} · ср. 90 дн. {meta.fx_hint[c].avg90}
            {ver?.can_edit && meta.can_fx && <> · <button type="button" className="linkbtn" onClick={() => setFx((x) => ({ ...x, [c]: meta.fx_hint[c].avg90 }))}>подставить среднее</button></>}</small>}</label>)}</div>
        {!meta.can_fx && <p className="muted fp-note">Курс задают ФД и ЗГД.</p>}
        {meta.can_fx && ver?.can_edit && <div className="fp-xlsx"><button className="btn ghost" disabled={busy} onClick={suggestFx}>Предложение ИИ по курсам ЦБ</button>
          <span className="muted">В ИИ уходят только открытые курсы ЦБ, без данных компании.</span></div>}
        {fxAi && <div className="alert info">
          {Object.keys(fxAi.suggest).length === 0 ? <>ИИ не дал пригодного предложения{fxAi.dropped.length ? ` (отброшено: ${fxAi.dropped.join(", ")})` : ""}.</> : <>
            <b>Предложение ИИ на {fxAi.year} год</b> — {fxAi.source}.
            <ul>{Object.entries(fxAi.suggest).map(([c, x]) => <li key={c}><b>{c}: {x.rate}</b> (ЦБ сейчас {x.cbr_now}) — {x.comment} <button type="button" className="linkbtn" onClick={() => setFx((f) => ({ ...f, [c]: x.rate }))}>подставить</button></li>)}</ul>
            <span className="muted">{fxAi.note}</span></>}
          <button type="button" className="linkbtn" onClick={() => setFxAi(null)}>закрыть</button></div>}</section>}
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
        expected_amount: expAmt ? (Math.round(Number(numInput(expAmt)) * 1e8) / 100).toFixed(2) : null, measure });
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

/** D-287: бюджет доходов и расходов (БДР) — план/факт по строкам. */
type PnlRow = { key: string; title: string; kind: string; level: number; plan: (string | null)[]; fact: (string | null)[]; year_plan: string | null; ytd_plan: string | null;
  ytd_fact: string | null; deviation: string | null; missing: number };
type Pnl = { year: number; months: string[]; current_month: number; rows: PnlRow[]; can_cost: boolean; unassigned: number; no_rate: number; missing_cogs: number;
  plan_state: string; method: string };

function PnlView({ year, stamp }: { year: number; stamp: number }) {
  const [d, setD] = useState<Pnl | null>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  useEffect(() => { setD(null); api.get<Pnl>(`/api/finance/plan/pnl?year=${year}`).then(setD).catch((e) => setErr((e as Error).message)); }, [year, stamp]);
  if (err) return <ErrorState hint={err} />;
  if (!d) return <Loading card />;
  const visible = d.rows.filter((r) => r.level === 0 || open[r.kind]);
  return (
    <div className="card fp-card">
      <p className="muted fp-def">{d.method}</p>
      {!d.can_cost && <div className="alert info">Себестоимость и маржа скрыты — нет права «Себестоимость».</div>}
      {(d.unassigned > 0 || d.missing_cogs > 0 || d.no_rate > 0) && <div className="alert warn">
        {d.unassigned > 0 && <>Списаний без статьи: {d.unassigned} — в расходы не вошли. </>}
        {d.missing_cogs > 0 && <>Строк без полной себестоимости: {d.missing_cogs}. Прибыль неполная: проверьте цены, ставки и курсы. </>}
        {d.no_rate > 0 && <>Операций без курса ЦБ: {d.no_rate}.</>}</div>}
      <div className="fp-wrap"><table className="tbl fp-tbl fp-pnl">
        <thead><tr><th>Строка, млн ₽</th>{d.months.map((m, i) => <th key={m} className={i + 1 === d.current_month ? "fp-cur" : ""}>{m}</th>)}<th>С начала года</th><th>План года</th></tr></thead>
        <tbody>{visible.map((r) => (
          <tr key={r.key} className={r.level === 0 ? `fp-total fp-k-${r.kind}` : ""}>
            <td>{r.level === 0 && d.rows.some((x) => x.kind === r.kind && x.level === 1)
              ? <button type="button" className="linkbtn fp-fact" aria-expanded={!!open[r.kind]} onClick={() => setOpen((o) => ({ ...o, [r.kind]: !o[r.kind] }))}>{open[r.kind] ? "▾" : "▸"} {r.title}</button>
              : <span className={r.level ? "fp-sub" : ""}>{r.title}</span>}{r.missing > 0 && <small className="muted"> · без суммы {r.missing}</small>}</td>
            {d.months.map((m, i) => <td key={m} className={`fp-cell ${i + 1 === d.current_month ? "fp-cur" : ""}`}>
              {r.fact[i] != null ? <b>{mln(r.fact[i])}</b> : <span className="muted">—</span>}
              <small className="muted">{r.plan[i] != null ? `план ${mln(r.plan[i])}` : ""}</small></td>)}
            <td className="fp-cell"><b>{mln(r.ytd_fact)}</b>{r.ytd_plan != null && <small className="muted">план {mln(r.ytd_plan)}</small>}
              {r.deviation != null && <small className={(r.kind === "revenue" || r.kind === "gross" || r.kind === "ebit") === Number(r.deviation) >= 0 ? "fp-ok" : "txt-bad"}>{Number(r.deviation) >= 0 ? "+" : "−"}{mln(String(Math.abs(Number(r.deviation))))}</small>}</td>
            <td className="fp-cell">{mln(r.year_plan)}</td>
          </tr>))}</tbody></table></div>
      <p className="muted fp-def">План себестоимости и расходов по статьям вводится на вкладке «Ввод плана».</p>
    </div>
  );
}

type Unas = { id: string; on: string; amount: string; currency: string; counterparty: string; inn: string; purpose: string; suggested: string | null };

/** D-287: статьи банковским расходам — бухгалтер, ФД, ЗГД. Запомненная статья подставляется новым операциям контрагента сама. */
function AssignPanel({ year, onDone }: { year: number; onDone: () => void }) {
  const [d, setD] = useState<{ total: number; items: Unas[] } | null>(null);
  const [items, setItems] = useState<{ code: string; title: string; kind: string; is_active: boolean }[]>([]);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [remember, setRemember] = useState(true);
  const [err, setErr] = useState("");
  const load = () => api.get<{ total: number; items: Unas[] }>(`/api/finance/plan/budget/unassigned?year=${year}`).then((r) => {
    setD(r); setPick(Object.fromEntries(r.items.filter((x) => x.suggested).map((x) => [x.id, x.suggested as string])));
  }).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); api.get<{ items: { code: string; title: string; kind: string; is_active: boolean }[] }>("/api/finance/plan/budget/items").then((r) => setItems(r.items.filter((i) => i.is_active))).catch(() => setItems([])); }, [year]);
  async function save() {
    setErr("");
    const by: Record<string, string[]> = {};
    Object.entries(pick).forEach(([tx, code]) => { if (code) (by[code] ||= []).push(tx); });
    try {
      let n = 0;
      for (const [code, ids] of Object.entries(by)) n += (await api.post<{ assigned: number }>("/api/finance/plan/budget/assign", { tx_ids: ids, item_code: code, remember })).assigned;
      toast(`Статьи присвоены: ${n}`); load(); onDone();
    } catch (e) { setErr((e as Error).message); }
  }
  if (err) return <div className="card"><div className="alert error">{err}</div></div>;
  if (!d) return <Loading card />;
  return (
    <div className="card fp-card">
      <div className="section-head"><h2>Расходы без статьи · {d.total}</h2></div>
      <p className="muted fp-def">Банковские списания, не разнесённые на обязательства (не оплата заводам и не по сделкам). Выберите статью — расход попадёт в БДР.
        Переводы своим компаниям сюда не попадают.</p>
      {d.items.length === 0 ? <p className="muted">Все расходы разнесены по статьям.</p> : <>
        <div className="fp-wrap"><table className="tbl">
          <thead><tr><th>Дата</th><th>Сумма</th><th>Контрагент</th><th>Назначение платежа</th><th>Статья</th></tr></thead>
          <tbody>{d.items.map((x) => <tr key={x.id}>
            <td>{new Date(x.on).toLocaleDateString("ru-RU")}</td><td className="fp-yr">{fmtRub(Number(x.amount), 2)} {x.currency}</td>
            <td>{x.counterparty || "—"}{x.inn && <div className="muted">ИНН {x.inn}</div>}</td><td className="fp-purpose">{x.purpose}</td>
            <td><select aria-label="Статья" value={pick[x.id] || ""} onChange={(e) => setPick((p) => ({ ...p, [x.id]: e.target.value }))}>
              <option value="">— статья —</option>{items.map((i) => <option key={i.code} value={i.code}>{i.title}</option>)}</select>
              {x.suggested && <div className="muted">как раньше у контрагента</div>}</td></tr>)}</tbody></table></div>
        <label className="fp-check"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Запомнить статью для контрагента — новые операции получат её сами</label>
        <div className="asg-actions"><button className="btn" disabled={!Object.values(pick).some(Boolean)} onClick={save}>Присвоить статьи</button></div></>}
    </div>
  );
}

/** D-288: бюджет движения денег — план, факт по банку и платёжный календарь по месяцам. */
type CashRow = { key: string; title: string; kind: string; level: number; plan: (string | null)[]; fact: (string | null)[]; calendar: (string | null)[]; year_plan: string | null; ytd_fact: string | null };
type Cash = { year: number; months: string[]; current_month: number; rows: CashRow[]; no_rate: number; plan_state: string; method: string;
  diagnostics?: { suggested: string; unknown: string; unallocated: string; conflicts: number };
  missing_calendar: Record<string, number>; control: { fact: string; calendar_net: string; vat: string; base: string; risk: string; cautious: string; delta: string | null }[];
  vat: { months: string[]; next12: { month: string; amount: string }[]; rows: { title: string; on: string; amount: string; url: string; note: string }[]; method: string } };

function CashView({ year, stamp }: { year: number; stamp: number }) {
  const [d, setD] = useState<Cash | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { setD(null); api.get<Cash>(`/api/finance/plan/cash?year=${year}`).then(setD).catch((e) => setErr((e as Error).message)); }, [year, stamp]);
  if (err) return <ErrorState hint={err} />;
  if (!d) return <Loading card />;
  const cm = d.current_month;
  return (
    <div className="card fp-card">
      <p className="muted fp-def">{d.method}</p>
      {d.no_rate > 0 && <div className="alert warn">Операций без курса ЦБ: {d.no_rate} — в итоги не вошли.</div>}
      {d.diagnostics && <details className="card"><summary>Почему факт БДДС расходится с календарём</summary>
        <p>В неклассифицированном обороте за год: статья предложена, но не подтверждена на {fmtRub(Number(d.diagnostics.suggested), 2)}; без подсказки или с остатком на {fmtRub(Number(d.diagnostics.unknown), 2)}.</p>
        <p>Из поступлений {fmtRub(Number(d.diagnostics.unallocated), 2)} не привязано к обязательствам. Деньги уже в факте, но долг может оставаться в календаре. Эти суммы пересекаются, их нельзя складывать.</p>
        <p>Операций с конфликтом валюты в факте: {d.diagnostics.conflicts}. Итоги рассчитаны в валютах учёта. <Link to="/finance?tab=reconciliation">Проверить выписки</Link></p>
      </details>}
      {Object.keys(d.missing_calendar || {}).length > 0 && <div className="alert warn">Не вошли в календарь БДДС из-за отсутствия курса: {Object.entries(d.missing_calendar).map(([k, n]) => k + ": " + n).join(", ")}. Итоги неполные.</div>}
      <details>
        <summary>Контроль чистого потока · {d.plan_state === "approved" ? "утверждённый план" : d.plan_state === "draft" ? "черновик" : "план не задан"}</summary>
        <p>База = факт + чистый поток календаря − прогноз НДС. Осторожный сценарий исключает просроченные и прогнозные поступления и притоки с конфликтами. Отклонение = база минус план. Без курсов или плана по обоим направлениям отклонение не рассчитывается.</p>
        <div className="fp-wrap"><table className="tbl fp-tbl"><thead><tr><th>Млн ₽</th><th>Факт</th><th>Календарь</th><th>НДС</th><th>База</th><th>Под риском</th><th>Осторожный</th><th>Отклонение</th></tr></thead>
          <tbody>{d.control?.map((r, i) => <tr key={i}><td>{d.months[i]}</td>
            {([r.fact, r.calendar_net, r.vat, r.base, r.risk, r.cautious, r.delta]).map((v, j) => <td key={j} className="fp-cell">{v == null ? "—" : mln(v)}</td>)}
          </tr>)}</tbody></table></div>
      </details>
      <p className="muted fp-note">В каждой ячейке: прошедшие месяцы — факт по банку; текущий — отдельно факт и остаток календаря; будущие — по календарю. Ниже серым — план.</p>
      <div className="fp-wrap"><table className="tbl fp-tbl fp-pnl">
        <thead><tr><th>Статья, млн ₽</th>{d.months.map((m, i) => <th key={m} className={i + 1 === cm ? "fp-cur" : ""}>{m}</th>)}<th>Факт с начала года</th><th>План года</th></tr></thead>
        <tbody>{d.rows.map((r) => (
          <tr key={r.key} className={r.level === 0 ? `fp-total fp-k-${r.kind === "net" ? "gross" : r.kind}` : ""}>
            <td><span className={r.level ? "fp-sub" : ""}>{r.title}</span></td>
            {d.months.map((m, i) => {
              const f = i + 1 < cm ? r.fact[i] : null;
              const c = i + 1 >= cm ? r.calendar[i] : null;
              const curFact = i + 1 === cm ? r.fact[i] : null;
              return <td key={m} className={`fp-cell ${i + 1 === cm ? "fp-cur" : ""}`}>
                {curFact != null ? <b>факт {mln(curFact)}</b> : f != null ? <b>{mln(f)}</b> : c != null ? <b className="fp-cal">{mln(c)}</b> : <span className="muted">—</span>}
                {curFact != null && <small>осталось по графику {c == null ? "—" : mln(c)}</small>}
                <small className="muted">{r.plan[i] != null ? `план ${mln(r.plan[i])}` : ""}</small></td>;
            })}
            <td className="fp-cell"><b>{mln(r.ytd_fact)}</b></td><td className="fp-cell">{mln(r.year_plan)}</td>
          </tr>))}</tbody></table></div>
      <section className="fp-sec"><h3>НДС к уплате — прогноз</h3><p className="muted fp-note">{d.vat.method}</p>
        {d.vat.next12.length === 0 ? <p className="muted">На 12 месяцев вперёд платежей НДС по расчётам сделок нет.</p> : <>
          <div className="fp-wrap"><table className="tbl fp-tbl"><thead><tr>{d.vat.next12.map((x) => <th key={x.month}>{new Date(`${x.month}-01`).toLocaleDateString("ru-RU", { month: "short", year: "2-digit" })}</th>)}</tr></thead>
            <tbody><tr>{d.vat.next12.map((x) => <td key={x.month}>{mln(x.amount)}</td>)}</tr></tbody></table></div>
          <FcList title="Крупнейшие платежи" hint="Платежи этого года входят в строку «Налоги в бюджет» таблицы." rows={d.vat.rows.map((r) => ({ title: r.title, url: r.url, amount: r.amount, on: r.on, note: r.note }))} /></>}</section>
      <p className="muted fp-def">Остатки на счетах, минимальный остаток и кассовый разрыв — в «Финансах» → «Ликвидность и валюта».</p>
    </div>
  );
}

/** D-290: реестр «УПД и акты» — признание выручки по первичным документам: ручной ввод и загрузка из 1С. */
type Doc = { id: string; on: string; type: string; number: string; date: string | null; amount: string; currency: string; amount_rub: string; deal: string;
  deal_url: string | null; status: string; source: string; reversal_reason: string; comment: string };
type ImpRow = { row: number; date: string | null; number: string; type: string; counterparty: string; inn: string; contract: string; amount_net: string | null;
  currency: string; deal_id: string | null; deal: string; match: string; key: string; status: string; error: string };
type DealOpt = { id: string; title: string; contract: string };

function DocsView({ year, onChanged }: { year: number; onChanged: () => void }) {
  const [d, setD] = useState<{ items: Doc[]; can_enter: boolean; types: string[] } | null>(null);
  const [err, setErr] = useState("");
  const [form, setForm] = useState({ deal_id: "", type: "УПД", number: "", date: new Date().toISOString().slice(0, 10), amount_net: "", currency: "RUB", comment: "" });
  const [q, setQ] = useState("");
  const [deals, setDeals] = useState<DealOpt[]>([]);
  const [imp, setImp] = useState<{ rows: ImpRow[]; ready: number; no_deal: number; exists: number; errors: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api.get<{ items: Doc[]; can_enter: boolean; types: string[] }>(`/api/finance/plan/documents?year=${year}`).then(setD).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); }, [year]);
  useEffect(() => { const t = setTimeout(() => api.get<{ items: DealOpt[] }>(`/api/finance/plan/documents/deals?q=${encodeURIComponent(q)}`).then((r) => setDeals(r.items)).catch(() => setDeals([])), 250); return () => clearTimeout(t); }, [q]);
  if (err && !d) return <ErrorState hint={err} />;
  if (!d) return <Loading card />;
  async function add() {
    setErr(""); setBusy(true);
    try { await api.post("/api/finance/plan/documents", { ...form, amount_net: numInput(form.amount_net) }); toast("Документ внесён"); setForm((f) => ({ ...f, number: "", amount_net: "", comment: "" })); load(); onChanged(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function reverse(x: Doc) {
    if (!(await askConfirm(`Сторнировать ${x.type} № ${x.number}? Выручка по нему уйдёт из факта, запись останется в истории.`))) return;
    try { await api.post(`/api/finance/plan/documents/${x.id}/reverse`, { reason: "сторно в реестре УПД и актов" }); load(); onChanged(); } catch (e) { setErr((e as Error).message); }
  }
  async function upload(f: File) {
    setErr(""); setBusy(true);
    try { setImp(await api.upload("/api/finance/plan/documents/import", f)); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function applyImp() {
    if (!imp) return;
    setBusy(true);
    try { const r = await api.post<{ created: number }>("/api/finance/plan/documents/import/apply", { rows: imp.rows }); toast(`Загружено документов: ${r.created}`); setImp(null); load(); onChanged(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  return (
    <div className="card fp-card">
      <p className="muted fp-def">Документ выручки (УПД, акт) по выигранной сделке ГШО. Сумма — без НДС. Пока по сделке нет документов, выручка считается оперативно по «Доставке клиенту»;
        с первым документом сделка считается по документам. Выручка запчастей и сервиса берётся из отгрузок и закрытых нарядов.</p>
      {err && <div className="alert error">{err}</div>}
      {d.can_enter && <section className="fp-sec"><h3>Внести вручную</h3>
        <div className="fp-form-row">
          <label>Сделка<input placeholder="номер, клиент или договор" value={q} onChange={(e) => setQ(e.target.value)} />
            <select value={form.deal_id} onChange={(e) => setForm({ ...form, deal_id: e.target.value })}><option value="">— выберите сделку —</option>
              {deals.map((x) => <option key={x.id} value={x.id}>{x.title}{x.contract ? ` · дог. ${x.contract}` : ""}</option>)}</select></label>
          <label>Вид<select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>{d.types.map((t) => <option key={t}>{t}</option>)}</select></label>
          <label>Номер<input value={form.number} onChange={(e) => setForm({ ...form, number: e.target.value })} /></label>
          <label>Дата<input type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} /></label>
          <label>Сумма без НДС<input inputMode="decimal" value={form.amount_net} onChange={(e) => setForm({ ...form, amount_net: e.target.value })} /></label>
          <label>Валюта<select value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}>{["RUB", "USD", "EUR", "CNY"].map((c) => <option key={c}>{c}</option>)}</select></label>
        </div>
        <div className="asg-actions"><button className="btn" disabled={busy || !form.deal_id || !form.number || !form.amount_net} onClick={add}>Внести документ</button></div></section>}
      {d.can_enter && <section className="fp-sec"><h3>Загрузить из 1С</h3>
        <p className="muted fp-note">В 1С откройте журнал или отчёт «Реализация (акты, накладные, УПД)» за период и сохраните в Excel. Нужны колонки «Дата», «Номер», «Контрагент», «ИНН»,
          «Договор» и «Сумма» с «НДС» (или «Сумма без НДС»). Сделка подбирается по номеру договора, иначе по ИНН — если у клиента одна сделка. Повторная загрузка не дублирует.</p>
        <label className="btn ghost">Выбрать файл Excel или CSV<input type="file" accept=".xlsx,.csv" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f); }} /></label>
        {imp && <div className="fp-imp">
          <p>Готово к загрузке: <b>{imp.ready}</b> · без сделки: {imp.no_deal} · уже загружены: {imp.exists} · с ошибками: {imp.errors}</p>
          <div className="fp-wrap"><table className="tbl"><thead><tr><th>Стр.</th><th>Документ</th><th>Контрагент</th><th>Договор</th><th>Без НДС</th><th>Сделка</th></tr></thead>
            <tbody>{imp.rows.map((r, i) => <tr key={r.row}>
              <td>{r.row}</td><td>{r.type} № {r.number}<div className="muted">{r.date ? new Date(r.date).toLocaleDateString("ru-RU") : "—"}</div></td>
              <td>{r.counterparty}{r.inn && <div className="muted">ИНН {r.inn}</div>}</td><td>{r.contract}</td>
              <td className="fp-yr">{r.amount_net ? `${fmtRub(Number(r.amount_net), 2)} ${r.currency}` : "—"}</td>
              <td>{r.status === "exists" ? <span className="muted">уже загружен</span> : r.status === "error" ? <span className="txt-bad">{r.error}</span> :
                <><select aria-label="Сделка" value={r.deal_id || ""} onChange={(e) => setImp((p) => p && { ...p, rows: p.rows.map((x, k) => k === i ? { ...x, deal_id: e.target.value || null, status: e.target.value ? "ready" : "no_deal" } : x) })}>
                  <option value="">— без сделки, не загружать —</option>{r.deal_id && !deals.some((x) => x.id === r.deal_id) && <option value={r.deal_id}>{r.deal}</option>}
                  {deals.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}</select>{r.match && <div className="muted">{r.match}</div>}</>}</td></tr>)}</tbody></table></div>
          <div className="asg-actions"><button className="btn" disabled={busy || !imp.rows.some((r) => r.status === "ready" && r.deal_id)} onClick={applyImp}>Загрузить отмеченные ({imp.rows.filter((r) => r.status === "ready" && r.deal_id).length})</button>
            <button className="linkbtn" onClick={() => setImp(null)}>Отмена</button></div>
          <p className="muted fp-note">Сделку для строки «без сделки» можно выбрать в списке; поиск сделки — в поле «Сделка» выше.</p>
        </div>}
        <p className="muted fp-note">Обмен с ЭДО: после подключения оператора отправленные клиентам УПД будут подтягиваться сюда сами, тем же способом.</p></section>}
      <section className="fp-sec"><h3>Реестр за {year} год · {d.items.length}</h3>
        {d.items.length === 0 ? <p className="muted">Документов пока нет.</p> :
          <div className="fp-wrap"><table className="tbl"><thead><tr><th>Дата</th><th>Документ</th><th>Сделка</th><th>Без НДС</th><th>В рублях</th><th>Источник</th><th /></tr></thead>
            <tbody>{d.items.map((x) => <tr key={x.id} className={x.status === "reversed" ? "muted" : ""}>
              <td>{new Date(x.on).toLocaleDateString("ru-RU")}</td><td>{x.type} № {x.number}{x.status === "reversed" && <div>сторно: {x.reversal_reason}</div>}</td>
              <td>{x.deal_url ? <Link to={x.deal_url}>{x.deal}</Link> : x.deal}</td><td className="fp-yr">{fmtRub(Number(x.amount), 2)} {x.currency}</td>
              <td className="fp-yr">{fmtRub(Number(x.amount_rub), 0)} ₽</td><td>{x.source}</td>
              <td>{d.can_enter && x.status !== "reversed" && x.source !== "из план/факта" && <button className="linkbtn" onClick={() => reverse(x)}>Сторно</button>}</td></tr>)}</tbody></table></div>}
      </section>
    </div>
  );
}

/** D-291: оплата по условиям договоров в текущем квартале (решение владельца 05.12, вопрос 1). */
function PaymentsBlock({ p }: { p: Pay }) {
  return (
    <div className="card fp-card">
      <div className="section-head"><h2>Оплата по условиям договоров — квартал</h2></div>
      <p className="muted fp-def">{p.method}</p>
      <div className="fp-summary">
        <div className={`fp-sum ${pctTone(p.pct)}`}><small>Получено</small><b>{p.pct != null ? `${fmtRub(p.pct, 0)} %` : "—"}</b><span>{mln(p.paid)} из {mln(p.due)}</span></div>
        <div className="fp-sum"><small>Осталось получить</small><b>{mln(p.rest)}</b><span>до {new Date(p.quarter_to).toLocaleDateString("ru-RU")}</span></div>
        <div className={`fp-sum ${Number(p.overdue) > 0 ? "bad" : ""}`}><small>Просрочено клиентами</small><b>{mln(p.overdue)}</b><span>срок по договору прошёл</span></div>
      </div>
      {p.rows.length > 0 && <FcList title="Ожидаемые оплаты" hint="Сначала просроченные, затем по сроку." rows={p.rows.map((r) => ({ title: r.title, url: r.url, amount: r.amount, on: r.on, note: r.overdue ? "просрочено" : "" }))} />}
    </div>
  );
}
