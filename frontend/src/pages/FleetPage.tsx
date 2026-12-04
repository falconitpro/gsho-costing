import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, fmtDate } from "../api";
import { Crumbs } from "../components/Levels";
import { ErrorState, Loading } from "../components/States";
import MachineForm from "../components/fleet/MachineForm";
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
  const [lim, setLim] = useState(50);
  const edit = can(me, "client_fleet", 2);
  // D-258: вторая вкладка раздела — открытые гарантийные случаи по всему парку
  const [view, setView] = useState<"machines" | "cases">(new URLSearchParams(window.location.search).get("view") === "cases" ? "cases" : "machines");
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
          <button className="btn primary" onClick={() => setAdding(true)}>+ Машина</button></div>}
      </div>
      <div className="tabs mp-tabs" role="tablist">
        <button role="tab" aria-selected={view === "machines"} className={view === "machines" ? "active" : ""} onClick={() => setView("machines")}>Машины</button>
        <button role="tab" aria-selected={view === "cases"} className={view === "cases" ? "active" : ""} onClick={() => setView("cases")}>Гарантийные случаи{c.warranty_cases ? <span className="mp-n"> {c.warranty_cases}</span> : null}</button>
      </div>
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
