import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, fmtDate } from "../api";
import { Crumbs } from "../components/Levels";
import { ErrorState, Loading } from "../components/States";
import MachineForm from "../components/fleet/MachineForm";
import FleetImport from "../components/fleet/FleetImport";
import { can, type Me } from "../types";

/** D-257: «Парк» — вся поставленная и обслуживаемая техника со «светофором»: гарантия, ТО, открытые случаи. */
type W = { state: string; until: string | null; days_left: number | null; hours_left: number | null; hours_limit: number | null; basis_title: string; manual: boolean; same?: boolean;
  confirmed?: boolean; doc?: string };
type Row = { id: string; client_id: string; client_name: string; manufacturer: string; model: string; serial: string; site_name: string | null; deal_number: string;
  delivered_on: string | null; commissioned_on: string | null; origin_title: string; factory_name?: string;
  warranty: { client: W; factory: W }; light: { tone: "red" | "yellow" | "green"; reasons: string[] }; open_cases: number;
  forecast: { hours_now: number | null; next: { to_hours: number; due_on: string | null } | null };
  responsible_name: string; op_status: string; op_status_title: string; completeness: { level: string; title: string; missing: string[] } };
type Data = { counts: Record<string, number>; items: Row[] };

export const warrantyText = (w: W) => {
  if (w.state === "unknown") return "срок не определён";
  const parts: string[] = [];
  if (w.until) parts.push(`до ${fmtDate(w.until)}`);
  if (w.hours_limit != null) parts.push(`${w.hours_limit} м·ч`);
  if (w.state === "expired") return `истекла${w.until ? ` ${fmtDate(w.until)}` : ""}`;
  const left: string[] = [];
  if (w.days_left != null) left.push(`${w.days_left} дн.`);
  if (w.hours_left != null) left.push(`${w.hours_left} м·ч`);
  return parts.join(" или ") + (left.length ? ` · осталось ${left.join(" / ")}` : "");
};

export default function FleetPage({ me }: { me: Me }) {
  const nav = useNavigate();
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");
  const [tone, setTone] = useState("");
  const [war, setWar] = useState("");
  const [flag, setFlag] = useState("");
  const [adding, setAdding] = useState(false);
  const [msg, setMsg] = useState("");
  const [importing, setImporting] = useState(false);
  const [lim, setLim] = useState(50);
  const edit = can(me, "client_fleet", 2);
  // D-258: вторая вкладка раздела — открытые гарантийные случаи по всему парку
  const qv = new URLSearchParams(window.location.search).get("view");
  const [view, setView] = useState<"machines" | "cases" | "analytics">(qv === "cases" || qv === "analytics" ? qv : "machines");
  type CaseRow = { id: string; machine_id: string; number: string; machine: string; serial: string; client_name: string; component: string; symptom: string;
    stage_title: string; stage_index: number; decision_title: string; responsible_name: string; days_open: number | null; factory_waiting_days: number | null };
  const [cases, setCases] = useState<CaseRow[] | null>(null);
  useEffect(() => { if (view === "cases") api.get<{ items: CaseRow[] }>("/api/fleet/cases").then((r) => setCases(r.items)).catch((e) => setErr((e as Error).message)); }, [view]);
  const load = () => api.get<Data>(`/api/fleet/overview?q=${encodeURIComponent(q)}&tone=${tone}&warranty=${war}&flag=${flag}`).then((x) => { setD(x); setErr(""); }).catch((e) => setErr((e as Error).message));
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); }, [q, tone, war, flag]);
  useEffect(() => { setLim(50); }, [q, tone, war, flag]);
  const only = (t: string, w: string, f: string) => { setTone(t); setWar(w); setFlag(f); };
  if (!d) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading text="Собираем парк…" />;
  const c = d.counts;
  const tile = (label: string, n: number, on: boolean, click: () => void, cls = "") => (
    <button type="button" className={"fl-kpi " + cls + (on ? " on" : "")} onClick={click}><b>{n}</b><span>{label}</span></button>);
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Парк" }]} />
      <div className="page-head"><h1>Парк техники</h1>
        {edit && <div className="row fl-head-acts">
          <button className="btn ghost" onClick={() => api.post<{ created: number }>("/api/parts/fleet/sync-deals").then((r) => { setMsg(`Из сделок добавлено машин: ${r.created}`); load(); }).catch((e) => setMsg((e as Error).message))}
            title="Машины из закрытых сделок BERGHAUS, которых ещё нет в парке">Собрать из сделок</button>
          <button className="btn ghost" onClick={() => { setImporting(true); setView("machines"); }} title="Загрузить список машин из файла Excel по шаблону">Из Excel</button>
          <button className="btn primary" onClick={() => setAdding(true)}>+ Машина</button></div>}
      </div>
      <div className="tabs mp-tabs" role="tablist">
        <button role="tab" aria-selected={view === "machines"} className={view === "machines" ? "active" : ""} onClick={() => setView("machines")}>Машины</button>
        <button role="tab" aria-selected={view === "cases"} className={view === "cases" ? "active" : ""} onClick={() => setView("cases")}>Гарантийные случаи{c.warranty_cases ? <span className="mp-n"> {c.warranty_cases}</span> : null}</button>
        <button role="tab" aria-selected={view === "analytics"} className={view === "analytics" ? "active" : ""} onClick={() => setView("analytics")}>Аналитика</button>
      </div>
      {view === "analytics" && <FleetAnalytics />}
      {view === "cases" && (cases === null ? <Loading text="Собираем гарантийные случаи…" /> : cases.length === 0 ? <div className="fl-empty">Открытых гарантийных случаев нет. Случай открывается из карточки машины → «Гарантия и претензии».</div> : (
        <div className="fl-list">{cases.map((x) => (
          <Link key={x.id} to={`/fleet/${x.machine_id}/cases/${x.id}`} className="fl-row wc-row red">
            <span className="fl-dot red" />
            <span className="fl-main"><b>{x.number}</b> · {x.component || x.symptom}
              <span className="fl-sub">{x.machine}{x.serial && ` № ${x.serial}`} · {x.client_name}{x.responsible_name && ` · отв.: ${x.responsible_name}`}</span></span>
            <span className="fl-war"><span className="fl-lbl">Этап</span>{x.stage_index + 1}/8 · {x.stage_title}{x.decision_title && <span className="fl-lbl2">{x.decision_title}</span>}</span>
            <span className="fl-to"><span className="fl-lbl">Открыт</span>{x.days_open ?? 0} дн.{x.factory_waiting_days != null && <span className="fl-lbl2 fl-warn">ждём завод {x.factory_waiting_days} дн.</span>}</span>
          </Link>))}</div>))}
      {view === "machines" && <>
      {msg && <div className="alert info" role="status">{msg}</div>}
      {importing && <FleetImport onClose={() => setImporting(false)} onDone={(n) => { setMsg(`Загружено машин из Excel: ${n}`); load(); }} />}
      {adding && <MachineForm onCancel={() => setAdding(false)} onSaved={(id, more) => { load(); if (more) setMsg("Машина добавлена — вносите следующую"); else { setAdding(false); nav(`/fleet/${id}`); } }} />}

      <div className="fl-kpis">
        {tile("всего машин", c.total, !tone && !war && !flag, () => only("", "", ""))}
        {tile("нужно действовать", c.red, tone === "red", () => only(tone === "red" ? "" : "red", "", ""), "red")}
        {tile("скоро", c.yellow, tone === "yellow", () => only(tone === "yellow" ? "" : "yellow", "", ""), "yellow")}
        {tile("на гарантии", c.on_warranty, war === "on", () => only("", war === "on" ? "" : "on", ""))}
        {tile("гарантия ≤ 30 дн.", c.warranty_soon, war === "soon", () => only("", war === "soon" ? "" : "soon", ""))}
        {tile("ТО просрочено", c.to_overdue, false, () => only("red", "", ""))}
        {tile("с открытыми случаями", c.open_cases, false, () => only("red", "", ""))}
        {tile("гарантия не сверена", c.unconfirmed, flag === "unconfirmed", () => only("", "", flag === "unconfirmed" ? "" : "unconfirmed"), c.unconfirmed ? "yellow" : "")}
        {tile("нет ответственного", c.no_responsible, flag === "no_responsible", () => only("", "", flag === "no_responsible" ? "" : "no_responsible"), c.no_responsible ? "yellow" : "")}
        {tile("неполная карточка", c.incomplete, flag === "incomplete", () => only("", "", flag === "incomplete" ? "" : "incomplete"), c.incomplete ? "yellow" : "")}
        {c.no_start > 0 && tile("без даты начала гарантии", c.no_start, war === "unknown", () => only("", war === "unknown" ? "" : "unknown", ""), "yellow")}
      </div>

      <div className="row fl-filters">
        <input type="search" placeholder="Клиент, модель, заводской №, площадка, сделка, № претензии или наряда, ответственный" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Поиск по парку" />
        <select value={war} onChange={(e) => setWar(e.target.value)} aria-label="Гарантия">
          <option value="">гарантия: любая</option><option value="on">на гарантии</option><option value="soon">заканчивается ≤ 30 дн.</option>
          <option value="off">гарантия истекла</option><option value="unknown">срок не определён</option></select>
      </div>

      {d.items.length === 0 && <div className="fl-empty">{c.total === 0 && !q ? <>В парке пока нет машин. {edit && <>Нажмите «+ Машина» — внесите ранее поставленную технику, или «Собрать из сделок».</>}</> : "По фильтру машин нет."}</div>}
      <div className="fl-list">
        {d.items.slice(0, lim).map((m) => {
          const w = m.warranty.client;
          const nx = m.forecast.next;
          return (
            <Link key={m.id} to={`/fleet/${m.id}`} className={"fl-row " + m.light.tone}>
              <span className={"fl-dot " + m.light.tone} aria-label={{ red: "нужно действовать", yellow: "скоро", green: "порядок" }[m.light.tone]} />
              <span className="fl-main">
                <b>{m.manufacturer} {m.model}</b>{m.serial ? <span className="fl-sn"> № {m.serial}</span> : <span className="fl-sn muted"> без заводского №</span>}
                <span className="fl-sub">{m.client_name}{m.site_name && ` · ${m.site_name}`}{m.deal_number && ` · сделка ${m.deal_number}`}</span>
                <span className="fl-sub">{m.op_status !== "unknown" && <span className={"fl-op " + m.op_status}>{m.op_status_title}</span>}
                  {m.responsible_name ? <> отв.: {m.responsible_name}</> : <span className="fl-warn"> ответственный не назначен</span>}
                  <span className={"fl-cmp " + m.completeness.level} title={m.completeness.missing.length ? `Не хватает: ${m.completeness.missing.join(", ")}` : "Карточка заполнена"}> · карточка {m.completeness.title}</span></span>
                {m.light.reasons.length > 0 && <span className={"fl-why " + m.light.tone}>{m.light.reasons.join(" · ")}</span>}
              </span>
              <span className={"fl-war " + w.state}><span className="fl-lbl">Гарантия клиенту{!w.confirmed && <span className="fl-unc"> · не сверена</span>}</span>{warrantyText(w)}
                {!m.warranty.factory.same && <span className="fl-lbl2">завод: {warrantyText(m.warranty.factory)}</span>}</span>
              <span className="fl-to"><span className="fl-lbl">ТО</span>{nx ? `${nx.to_hours} м·ч${nx.due_on ? ` ≈ ${fmtDate(nx.due_on)}` : ""}` : "—"}
                <span className="fl-lbl2">{m.forecast.hours_now != null ? `сейчас ≈ ${m.forecast.hours_now} м·ч` : "нет моточасов"}</span></span>
            </Link>);
        })}
      </div>
      {d.items.length > lim && <div className="tk-more"><button className="btn ghost" onClick={() => setLim(lim + 50)}>Показать ещё {Math.min(50, d.items.length - lim)} из {d.items.length - lim}</button></div>}
      </>}
    </>
  );
}


/** D-259: аналитика парка (предложение v1, раздел 10): повторяемость дефектов по моделям и узлам, решения, затраты по плательщикам,
 *  время ответа завода, длительность случаев, ТО. Только чтение. */
type An = { fleet: { machines: number; on_warranty: number; by_model: [string, number][]; by_client: [string, number][] };
  cases: { total: number; open: number; closed: number; avg_days_to_close: number | null };
  defects: { model: string; component: string; cases: number }[]; defect_rate: { model: string; cases: number; machines: number; per_machine: number | null }[];
  repeat_machines: { machine_id: string; machine: string; serial: string; client: string; cases: number }[]; decisions: [string, number][];
  costs: Record<string, Record<string, number>>; factory: { factory: string; sent: number; answered: number; avg_days: number | null; overdue: number }[];
  maintenance: { overdue: number; due_30: number; no_hours_45: number } };

function FleetAnalytics() {
  const [a, setA] = useState<An | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api.get<An>("/api/fleet/analytics").then(setA).catch((e) => setErr((e as Error).message)); }, []);
  if (!a) return err ? <ErrorState hint={err} /> : <Loading text="Считаем показатели парка…" />;
  const k = (v: number | string | null, label: string, hint = "") => <div className="fl-kpi an-k" title={hint}><b>{v ?? "—"}</b><span>{label}</span></div>;
  const money = (cur: Record<string, number>) => Object.entries(cur).map(([c, v]) => `${v.toLocaleString("ru-RU")} ${c}`).join(" · ");
  return (
    <div className="an">
      <div className="fl-kpis">
        {k(a.fleet.machines, "машин в парке")}{k(a.fleet.on_warranty, "на гарантии")}{k(a.cases.open, "открытых случаев")}{k(a.cases.closed, "закрытых случаев")}
        {k(a.cases.avg_days_to_close, "дней в среднем до закрытия", "от обращения клиента до закрытия случая")}
        {k(a.maintenance.overdue, "ТО просрочено")}{k(a.maintenance.due_30, "ТО в ближайшие 30 дн.")}{k(a.maintenance.no_hours_45, "без моточасов > 45 дн.")}
      </div>
      <div className="an-grid">
        <section className="card"><h3>Повторяющиеся дефекты: модель × узел</h3>
          {a.defects.length === 0 ? <div className="fl-empty">Гарантийных случаев пока нет.</div> : (
            <table className="mp-plan"><tbody>{a.defects.map((d, i) => <tr key={i} className={d.cases >= 2 ? "soon" : ""}><td>{d.model}</td><td>{d.component}</td><td className="num"><b>{d.cases}</b></td></tr>)}</tbody></table>)}
        </section>
        <section className="card"><h3>Случаев на машину по моделям</h3>
          {a.defect_rate.length === 0 ? <div className="fl-empty">Нет данных.</div> : (
            <table className="mp-plan"><thead><tr><th>Модель</th><th>Случаев</th><th>Машин</th><th>На машину</th></tr></thead>
              <tbody>{a.defect_rate.map((d) => <tr key={d.model}><td>{d.model}</td><td className="num">{d.cases}</td><td className="num">{d.machines}</td><td className="num"><b>{d.per_machine ?? "—"}</b></td></tr>)}</tbody></table>)}
        </section>
        <section className="card"><h3>Машины с повторными обращениями</h3>
          {a.repeat_machines.length === 0 ? <div className="fl-empty">Машин с двумя и более случаями нет.</div> : a.repeat_machines.map((r) => (
            <Link key={r.machine_id} to={`/fleet/${r.machine_id}?tab=warranty`} className="cn-line"><b>{r.cases}</b> · {r.machine}{r.serial && ` № ${r.serial}`} <span className="muted">· {r.client}</span></Link>))}
        </section>
        <section className="card"><h3>Решения по случаям</h3>
          {a.decisions.length === 0 ? <div className="fl-empty">Нет данных.</div> : a.decisions.map(([t, n]) => <div key={t} className="mp-kv"><span>{t}</span><b>{n}</b></div>)}
          <h3 className="mp-h3">Затраты по плательщикам</h3>
          {Object.keys(a.costs).length === 0 ? <div className="fl-empty">Затрат не внесено.</div> : Object.entries(a.costs).map(([p, cur]) => <div key={p} className="mp-kv"><span>{p}</span><b>{money(cur)}</b></div>)}
        </section>
        <section className="card"><h3>Заводы: время ответа на претензии</h3>
          {a.factory.length === 0 ? <div className="fl-empty">Отправленных претензий нет.</div> : (
            <table className="mp-plan"><thead><tr><th>Завод</th><th>Отправлено</th><th>Ответили</th><th>Дней до ответа</th><th>Просрочен ответ</th></tr></thead>
              <tbody>{a.factory.map((f) => <tr key={f.factory} className={f.overdue ? "over" : ""}><td>{f.factory}</td><td className="num">{f.sent}</td><td className="num">{f.answered}</td>
                <td className="num">{f.avg_days ?? "—"}</td><td className="num">{f.overdue || ""}</td></tr>)}</tbody></table>)}
        </section>
        <section className="card"><h3>Парк по моделям и клиентам</h3>
          {a.fleet.by_model.map(([t, n]) => <div key={t} className="mp-kv"><span>{t}</span><b>{n}</b></div>)}
          <h3 className="mp-h3">Крупнейшие клиенты по парку</h3>
          {a.fleet.by_client.map(([t, n]) => <div key={t} className="mp-kv"><span>{t}</span><b>{n}</b></div>)}
        </section>
      </div>
    </div>);
}
