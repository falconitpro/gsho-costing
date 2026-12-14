import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, fmtDate } from "../api";
import { askPrompt } from "../components/Dialogs";
import { Crumbs } from "../components/Levels";
import AiPanel from "../components/fleet/AiPanel";
import { ErrorState, Loading } from "../components/States";
import MachineForm, { type MachineData } from "../components/fleet/MachineForm";
import { MachineDocs } from "../components/PartsFleet";
import MachineCatalogParts from "../components/MachineCatalogParts";
import { warrantyText } from "./FleetPage";
import type { Me } from "../types";

/** D-257: карточка машины 360° (предложение «Парк техники» v1, утверждено 04.12.2026): шапка всегда на виду — модель, номер, клиент,
 *  площадка, состояние, гарантия, ответственный; вкладки — паспорт, поставка, гарантия, ТО и ремонты, переписка, узлы, документы, хронология.
 *  Все вкладки — срезы одной ленты событий: запись вносится один раз и видна везде, где она уместна. Лента только дописывается. */
type W = { state: string; until: string | null; start: string | null; days_left: number | null; hours_left: number | null; hours_limit: number | null;
  months: number | null; basis_title: string; manual: boolean; same?: boolean; reason: string; confirmed?: boolean; doc?: string };
type Ev = { on: string; kind: string; kind_title: string; title: string; text: string; source: string; url: string; author: string; id?: string;
  party?: string; party_title?: string; hours?: number | null; files?: { i: number; name: string; size: number }[]; voided?: boolean; void_reason?: string;
  voided_by?: string; status?: string; answer?: string };
type Party = { id: string; client_name: string; role_title: string; valid_from: string | null; valid_to: string | null; is_primary: boolean; active: boolean };
type P = MachineData & { id: string; client_name: string; deal_id: string | null; deal_number: string; site_name: string | null; origin_title: string; factory_name?: string;
  model_image_url?: string; warranty: { client: W; factory: W }; light: { tone: string; reasons: string[] }; open_cases: number; can_edit: boolean;
  responsible_name: string; op_status_title: string; data_source_title: string; completeness: { level: string; title: string; missing: string[] };
  parties: Party[]; readings: { id: string; on: string; hours: number; comment: string }[]; kits: { id: string; name: string; interval_hours: number }[];
  forecast: { per_day: number | null; hours_now: number | null; last_reading: { on: string; hours: number } | null; next: { to_hours: number; due_on: string | null; kits: { name: string }[] } | null };
  timeline: Ev[]; kinds: Record<string, string>; parties_titles: Record<string, string>;
  to_plan: Plan[]; components: Comp[] };
type Plan = { kit_id: string; name: string; interval_hours: number; interval_months: number | null; last: { on: string; hours: number | null } | null; base_on: string | null;
  next_hours: number | null; by_hours_on: string | null; by_date: string | null; due_on: string | null; basis: string; overdue: boolean; days_left: number | null; hours_left: number | null };
type Comp = { id: string; name: string; position: string; part_number: string; serial: string; manufacturer: string; original: boolean; installed_on: string | null;
  installed_hours: number | null; removed_on: string | null; removed_hours: number | null; removal_reason: string; replaced_by_id: string | null; comment: string };

const TABS = [["passport", "Паспорт"], ["delivery", "Поставка и приёмка"], ["warranty", "Гарантия и претензии"], ["service", "ТО и ремонты"],
  ["letters", "Переписка"], ["parts", "Узлы и компоненты"], ["catalog", "Запчасти по каталогу"], ["docs", "Документы и файлы"], ["history", "Полная хронология"]] as const;
type Tab = typeof TABS[number][0];
// какие записи показывает вкладка и какую запись предлагать по умолчанию
const TAB_KINDS: Record<string, string[]> = {
  delivery: ["delivery", "commissioning", "party", "move"],
  warranty: ["warranty", "claim", "warranty_ok"],
  service: ["maintenance", "repair", "inspection", "order", "request", "part_request", "part", "hours"],
  letters: ["letter", "call"],
  parts: ["part"],
};
const TAB_DEFAULT: Record<string, string> = { delivery: "delivery", warranty: "warranty", service: "maintenance", letters: "letter", parts: "part", passport: "note", docs: "document", history: "note" };
const ICON: Record<string, string> = { delivery: "🚚", commissioning: "🔑", hours: "⏱", maintenance: "🛠", repair: "🔧", warranty: "🛡", warranty_ok: "✅", letter: "✉", call: "📞",
  inspection: "🔍", part: "⚙", move: "📍", document: "📄", note: "📝", request: "📥", order: "📋", claim: "🏭", part_request: "📦", party: "🤝" };
const MANUAL_KINDS = ["letter", "warranty", "maintenance", "repair", "inspection", "part", "call", "move", "note", "document", "delivery", "commissioning"];
const today = () => new Date().toISOString().slice(0, 10);

function WarrantyCard({ title, w }: { title: string; w: W }) {
  let pct: number | null = null;
  if (w.start && w.until) {
    const a = new Date(w.start).getTime(), b = new Date(w.until).getTime(), n = Date.now();
    pct = Math.max(0, Math.min(100, ((n - a) / (b - a)) * 100));
  }
  return (
    <div className={"mp-war " + w.state}>
      <div className="mp-war-h">{title}{w.same && <span className="mp-tag">как клиенту</span>}</div>
      <div className="mp-war-v">{warrantyText(w)}</div>
      {pct !== null && <progress className="mp-bar" max={100} value={Math.round(pct)} aria-label="Прошло от срока гарантии" />}
      <div className="mp-war-s">{w.state === "unknown" ? w.reason : `${w.months ? `${w.months} мес. ${w.basis_title}` : ""}${w.manual ? " · дата окончания задана вручную" : ""}`}</div>
      <div className="mp-war-s">{w.confirmed ? <span className="mp-ok">✓ сверено: {w.doc}</span> : <span className="mp-unc">условия не подтверждены</span>}</div>
    </div>);
}

export default function MachinePassport({ me }: { me: Me }) {
  const { id = "" } = useParams();
  const [sp, setSp] = useSearchParams();
  const tab = (TABS.some(([k]) => k === sp.get("tab")) ? sp.get("tab") : "passport") as Tab;
  const setTab = (t: Tab) => { const n = new URLSearchParams(sp); n.set("tab", t); setSp(n, { replace: true }); };
  const [p, setP] = useState<P | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [party, setParty] = useState("");
  const [hf, setHf] = useState("");
  const [ev, setEv] = useState({ on: today(), kind: "letter", party: "client", title: "", text: "", hours: "" });
  const [files, setFiles] = useState<File[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const [hrs, setHrs] = useState({ on: today(), hours: "" });
  const [doc, setDoc] = useState("");
  const nav = useNavigate();
  const [toDone, setToDone] = useState<{ kit_id: string; name: string; on: string; hours: string; text: string } | null>(null);
  const [compForm, setCompForm] = useState<{ name: string; position: string; part_number: string; serial: string; manufacturer: string; original: boolean; installed_on: string } | null>(null);
  const [repl, setRepl] = useState<{ id: string; name: string; removed_on: string; removed_hours: string; reason: string; with_new: boolean; serial: string; part_number: string } | null>(null);
  const [showRemoved, setShowRemoved] = useState(false);
  // D-258: гарантийные случаи машины
  type CaseRow = { id: string; number: string; component: string; symptom: string; stage_title: string; stage_index: number; decision_title: string;
    responsible_name: string; days_open: number | null; factory_waiting_days: number | null; closed_at: string | null; reported_on: string | null };
  const [cases, setCases] = useState<CaseRow[]>([]);
  const [nc, setNc] = useState<{ component: string; symptom: string; found_on: string; hours: string; contact_name: string } | null>(null);
  const load = () => {
    api.get<P>(`/api/fleet/machines/${id}/passport`).then((x) => { setP(x); setErr(""); setDoc(x.warranty_doc || ""); }).catch((e) => setErr((e as Error).message));
    api.get<{ items: CaseRow[] }>(`/api/fleet/cases?open_only=false&machine_id=${id}`).then((r) => setCases(r.items)).catch(() => setCases([]));
  };
  useEffect(() => { load(); }, [id]);
  async function createCase() {
    if (!nc) return;
    try {
      const r = await api.post<{ id: string; number: string }>(`/api/fleet/machines/${id}/cases`, { component: nc.component, symptom: nc.symptom,
        found_on: nc.found_on || null, hours: nc.hours.trim() ? Number(nc.hours.replace(",", ".")) : null, contact_name: nc.contact_name });
      nav(`/fleet/${id}/cases/${r.id}`);
    } catch (e) { setMsg((e as Error).message); }
  }
  if (!p) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading text="Открываем карточку машины…" />;
  void me;

  const openAdd = () => { setEv({ ...ev, kind: TAB_DEFAULT[tab] || "note", party: tab === "warranty" ? "factory" : "client" }); setAdding(true); };
  async function addEvent() {
    try {
      const extra: Record<string, string> = { on: ev.on, kind: ev.kind, title: ev.title, text: ev.text };
      if (["letter", "call", "warranty"].includes(ev.kind)) extra.party = ev.party;
      if (ev.hours.trim()) extra.hours = ev.hours.replace(",", ".");
      await api.uploadMany(`/api/fleet/machines/${id}/events`, files, extra);
      setEv({ ...ev, title: "", text: "", hours: "" }); setFiles([]); if (fileRef.current) fileRef.current.value = "";
      setAdding(false); setMsg("Запись добавлена в историю машины"); load();
    } catch (e) { setMsg((e as Error).message); }
  }
  async function addHours() {
    try { await api.post(`/api/parts/fleet/machines/${id}/hours`, { on: hrs.on, hours: Number(hrs.hours.replace(",", ".")), comment: "" }); setHrs({ on: today(), hours: "" }); setMsg("Моточасы записаны"); load(); }
    catch (e) { setMsg((e as Error).message); }
  }
  async function setConfirmed(on: boolean) {
    try { await api.post(`/api/fleet/machines/${id}/warranty-confirm`, { confirmed: on, doc }); setMsg(on ? "Условия гарантии отмечены как сверенные с договором" : "Отметка о сверке снята"); load(); }
    catch (e) { setMsg((e as Error).message); }
  }
  async function markTo() {
    if (!toDone) return;
    try {
      await api.uploadMany(`/api/fleet/machines/${id}/events`, [], { on: toDone.on, kind: "maintenance", kit_id: toDone.kit_id, hours: toDone.hours.replace(",", "."), text: toDone.text });
      setToDone(null); setMsg(`${toDone.name} отмечено выполненным — следующее считается от него`); load();
    } catch (e) { setMsg((e as Error).message); }
  }
  async function addComp() {
    if (!compForm) return;
    try { await api.post(`/api/fleet/machines/${id}/components`, { ...compForm, installed_on: compForm.installed_on || null }); setCompForm(null); setMsg("Узел добавлен"); load(); }
    catch (e) { setMsg((e as Error).message); }
  }
  async function doReplace() {
    if (!repl) return;
    try {
      await api.post(`/api/fleet/components/${repl.id}/replace`, { removed_on: repl.removed_on, removed_hours: repl.removed_hours.trim() ? Number(repl.removed_hours.replace(",", ".")) : null,
        removal_reason: repl.reason, new: repl.with_new ? { name: "", serial: repl.serial, part_number: repl.part_number } : null });
      setRepl(null); setMsg(repl.with_new ? "Замена записана" : "Узел снят"); load();
    } catch (e) { setMsg((e as Error).message); }
  }
  async function voidEv(e: Ev) {
    const reason = await askPrompt("Почему запись ошибочная? Она останется в истории зачёркнутой.", "");
    if (!reason) return;
    try { await api.post(`/api/fleet/events/${e.id}/void`, { reason }); load(); } catch (x) { setMsg((x as Error).message); }
  }
  const fileUrl = (e: Ev, i: number) => `/api/fleet/events/${e.id}/files/${i}`;
  const nx = p.forecast.next;
  const w = p.warranty.client;
  const count = (t: string) => (TAB_KINDS[t] ? p.timeline.filter((e) => TAB_KINDS[t].includes(e.kind) || (t === "warranty" && e.party === "factory" && e.kind === "letter")).length : 0);

  const Feed = ({ items, empty }: { items: Ev[]; empty: string }) => (
    items.length === 0 ? <div className="fl-empty">{empty}{p.can_edit && " Нажмите «+ Запись», чтобы добавить — можно задним числом."}</div> : (
      <ol className="mp-tl">
        {items.map((e, i) => (
          <li key={(e.id || e.source + e.title) + i} className={"mp-ev k-" + e.kind + (e.voided ? " voided" : "") + (e.party ? " p-" + e.party : "")}>
            <span className="mp-ico" aria-hidden="true">{ICON[e.kind] || "•"}</span>
            <div className="mp-evb">
              <div className="mp-evh"><b>{fmtDate(e.on)}</b> · {e.kind_title}{e.party_title && ` ${e.party_title}`}{e.hours != null && ` · ${e.hours} м·ч`}
                {e.status && <span className="mp-tag">{e.status}</span>}{e.author && <span className="muted"> · {e.author}</span>}</div>
              <div className="mp-evt">{e.url && !e.url.startsWith("/api/") ? <Link to={e.url}>{e.title}</Link> : e.url ? <a href={e.url} target="_blank" rel="noreferrer">{e.title}</a> : e.title}</div>
              {e.text && <div className="mp-evx">{e.text}</div>}
              {e.answer && <div className="mp-evx"><b>Ответ завода:</b> {e.answer}</div>}
              {e.files && e.files.length > 0 && <div className="mp-evf">{e.files.map((f) => <a key={f.i} href={fileUrl(e, f.i)} target="_blank" rel="noreferrer">📎 {f.name}</a>)}</div>}
              {e.voided && <div className="mp-void">Отменено{e.voided_by && ` (${e.voided_by})`}: {e.void_reason}</div>}
              {e.source === "event" && !e.voided && p.can_edit && <button type="button" className="linkbtn mp-vbtn" onClick={() => voidEv(e)}>ошибочная запись</button>}
            </div>
          </li>))}
      </ol>));
  const of = (t: string) => p.timeline.filter((e) => TAB_KINDS[t].includes(e.kind));
  const row = (label: string, value: React.ReactNode) => <div className="mp-kv"><span>{label}</span><b>{value || "—"}</b></div>;

  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Парк", to: "/fleet" }, { label: `${p.manufacturer} ${p.model}${p.serial ? ` № ${p.serial}` : ""}` }]} />
      {editing ? <MachineForm initial={p} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); setMsg("Паспорт сохранён"); load(); }} /> : (
        <header className={"mp-head " + p.light.tone}>
          <div className="mp-title">
            <span className={"fl-dot " + p.light.tone} />
            {p.model_image_url && <img className="mp-photo" src={p.model_image_url} alt={`${p.manufacturer} ${p.model}`} />}
            <div><h1>{p.manufacturer} {p.model}</h1>
              <div className="mp-sub">{p.serial ? <>заводской № <b>{p.serial}</b></> : <span className="mp-unc">заводской № не указан</span>}
                {" · "}<Link to={`/clients?client=${p.client_id}`}>{p.client_name}</Link>{p.site_name && ` · ${p.site_name}`}</div>
              <div className="mp-meta">
                <span>Состояние: <b>{p.op_status_title}</b></span>
                <span>Гарантия: <b className={"fl-war " + w.state}>{warrantyText(w)}</b>{!w.confirmed && <span className="mp-unc"> · не сверена</span>}</span>
                {p.responsible_name && <span>Ответственный: <b>{p.responsible_name}</b></span>}
              </div>
              {p.light.reasons.length > 0 && <div className={"fl-why " + p.light.tone}>{p.light.reasons.join(" · ")}</div>}
            </div>
            {p.can_edit && <div className="mp-acts">
              <button className="btn primary" onClick={openAdd}>+ Запись</button>
              <button className="btn ghost" onClick={() => setEditing(true)}>Изменить паспорт</button></div>}
          </div>
        </header>)}
      {msg && <div className="alert info" role="status">{msg}</div>}
      {p.can_edit && !editing && <AiPanel url={`/api/fleet/machines/${p.id}/ai-summary`} label="Сводка по машине (ИИ)" />}

      {adding && (
        <div className="card mp-add">
          <h2>Запись в историю машины</h2>
          <div className="mf-grid">
            <label>Дата<input type="date" max={today()} value={ev.on} onChange={(e) => setEv({ ...ev, on: e.target.value })} /></label>
            <label>Что произошло<select value={ev.kind} onChange={(e) => setEv({ ...ev, kind: e.target.value })}>{MANUAL_KINDS.map((k) => <option key={k} value={k}>{p.kinds[k]}</option>)}</select></label>
            {["letter", "call", "warranty"].includes(ev.kind) && <label>С кем<select value={ev.party} onChange={(e) => setEv({ ...ev, party: e.target.value })}>
              {Object.entries(p.parties_titles).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>}
            <label>Моточасы на дату<input inputMode="decimal" placeholder="если известны" value={ev.hours} onChange={(e) => setEv({ ...ev, hours: e.target.value })} /></label>
            <label className="mf-wide">Коротко<input placeholder="например: «Течь гидроцилиндра стрелы — фото заводу»" value={ev.title} onChange={(e) => setEv({ ...ev, title: e.target.value })} /></label>
          </div>
          <label className="mf-comment">Подробно / текст письма<textarea rows={5} value={ev.text} onChange={(e) => setEv({ ...ev, text: e.target.value })} placeholder="Можно вставить текст письма или переписки из мессенджера" /></label>
          {ev.party === "internal" && ["letter", "call", "warranty"].includes(ev.kind) && <div className="mf-hint">Внутренний комментарий — виден только сотрудникам, наружу не отправляется.</div>}
          <label className="mp-files">Файлы (письма, акты, фото, скриншоты переписки) — до 10 шт., по 25 МБ
            <input ref={fileRef} type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files || []))} /></label>
          <div className="row mf-acts"><button className="btn primary" onClick={addEvent}>Добавить</button><button className="btn ghost" onClick={() => setAdding(false)}>Отмена</button>
            <span className="muted">Старую историю вносите с её датой — лента сама встанет по порядку.</span></div>
        </div>)}

      <div className="tabs mp-tabs" role="tablist">
        {TABS.map(([k, t]) => {
          const n = k === "history" ? p.timeline.length : count(k);
          return <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}>{t}{n > 0 && <span className="mp-n"> {n}</span>}</button>;
        })}
      </div>

      {tab === "passport" && (
        <div className="mp-grid2">
          <section className="card">
            <h3>Машина</h3>
            {row("Модель", `${p.manufacturer} ${p.model}`)}{row("Заводской №", p.serial)}{row("Год выпуска", p.year_made)}
            {row("Завод-изготовитель", p.factory_name)}{row("Откуда машина", p.origin_title)}{row("Состояние", p.op_status_title)}
            {row("Источник сведений", p.data_source_title)}{p.comment && row("Комментарий", p.comment)}
          </section>
          <section className="card">
            <h3>Клиент и ответственность</h3>
            {row("Клиент", <Link to={`/clients?client=${p.client_id}`}>{p.client_name}</Link>)}{row("Площадка", p.site_name)}
            {row("Ответственный", p.responsible_name)}{row("Сделка", p.deal_id ? <Link to={`/deals/${p.deal_id}`}>{p.deal_number}</Link> : "")}
            {p.parties.length > 0 && <><h4>Владелец и эксплуатант</h4>{p.parties.map((x) => <div key={x.id} className={"mp-kv" + (x.active ? "" : " muted")}>
              <span>{x.role_title}{x.is_primary && " (главный)"}</span><b>{x.client_name}{(x.valid_from || x.valid_to) && <span className="muted"> · {fmtDate(x.valid_from)} — {x.valid_to ? fmtDate(x.valid_to) : "по сей день"}</span>}</b></div>)}</>}
          </section>
          <section className={"card mp-cmp " + p.completeness.level}>
            <h3>Полнота карточки: {p.completeness.title}</h3>
            {p.completeness.missing.length ? <div className="mp-miss">До следующего уровня не хватает: {p.completeness.missing.join(", ")}</div> : <div className="mp-ok">Карточка заполнена полностью</div>}
            <div className="mf-hint">Базовая — модель, номер, клиент, площадка, дата поставки; рабочая — плюс сверенная гарантия, состояние и моточасы; полная — плюс история и документы.</div>
          </section>
        </div>)}

      {tab === "delivery" && (
        <>
          <div className="mp-cards">
            <div className="mp-fact"><span>Поставка клиенту</span><b>{fmtDate(p.delivered_on)}</b>{p.deal_id && <Link to={`/deals/${p.deal_id}`}>сделка {p.deal_number}</Link>}</div>
            <div className="mp-fact"><span>Ввод в эксплуатацию</span><b>{fmtDate(p.commissioned_on)}</b></div>
            <div className="mp-fact"><span>Источник сведений</span><b>{p.data_source_title}</b></div>
          </div>
          <h3 className="mp-h3">События поставки, приёмки и перемещений</h3>
          <Feed items={of("delivery")} empty="Событий поставки нет." />
        </>)}

      {tab === "warranty" && (
        <>
          <div className="mp-cards">
            <WarrantyCard title="Гарантия клиенту" w={p.warranty.client} />
            <WarrantyCard title="Гарантия завода" w={p.warranty.factory} />
            <div className="mp-fact"><span>Открытые случаи</span><b>{p.open_cases}</b><span>обращения, наряды и претензии заводу без закрытия</span></div>
          </div>
          {p.can_edit && <div className="card mp-confirm-card">
            <h3>Сверка условий гарантии с договором</h3>
            <div className="row mp-confirm">
              <input placeholder="Основание: договор № …, пункт о гарантии" value={doc} onChange={(e) => setDoc(e.target.value)} aria-label="Основание гарантии" />
              {w.confirmed ? <button className="btn ghost" onClick={() => setConfirmed(false)}>Снять отметку</button> : <button className="btn" onClick={() => setConfirmed(true)}>Условия сверены</button>}
            </div>
            <div className="mf-hint">Изменение сроков или дат гарантии в паспорте снимает отметку — сверить нужно заново.</div>
          </div>}
          <div className="row mp-casehead"><h3 className="mp-h3">Гарантийные случаи</h3>
            {p.can_edit && !nc && <button className="btn primary" onClick={() => setNc({ component: "", symptom: "", found_on: today(), hours: p.forecast.hours_now != null ? String(p.forecast.hours_now) : "", contact_name: "" })}>+ Гарантийный случай</button>}</div>
          {nc && (
            <div className="card">
              <div className="mf-grid">
                <label>Узел / компонент<input value={nc.component} onChange={(e) => setNc({ ...nc, component: e.target.value })} /></label>
                <label>Обнаружена<input type="date" max={today()} value={nc.found_on} onChange={(e) => setNc({ ...nc, found_on: e.target.value })} /></label>
                <label>Моточасы<input inputMode="decimal" value={nc.hours} onChange={(e) => setNc({ ...nc, hours: e.target.value })} /></label>
                <label>Заявитель у клиента<input value={nc.contact_name} onChange={(e) => setNc({ ...nc, contact_name: e.target.value })} /></label>
              </div>
              <label className="mf-comment">Что случилось (симптом)<textarea rows={3} value={nc.symptom} onChange={(e) => setNc({ ...nc, symptom: e.target.value })} /></label>
              <div className="row mf-acts"><button className="btn primary" disabled={!(nc.component.trim() || nc.symptom.trim())} onClick={createCase}>Открыть случай</button>
                <button className="btn ghost" onClick={() => setNc(null)}>Отмена</button></div>
            </div>)}
          {cases.length === 0 ? <div className="fl-empty">Гарантийных случаев не было.</div> : (
            <div className="fl-list">{cases.map((x) => (
              <Link key={x.id} to={`/fleet/${id}/cases/${x.id}`} className={"fl-row wc-row " + (x.closed_at ? "green" : "red")}>
                <span className={"fl-dot " + (x.closed_at ? "green" : "red")} />
                <span className="fl-main"><b>{x.number}</b> · {x.component || x.symptom}
                  <span className="fl-sub">открыт {fmtDate(x.reported_on)}{x.responsible_name && ` · отв.: ${x.responsible_name}`}{x.decision_title && ` · ${x.decision_title}`}</span></span>
                <span className="fl-war"><span className="fl-lbl">Этап</span>{x.stage_index + 1}/8 · {x.stage_title}
                  {x.factory_waiting_days != null && <span className="fl-lbl2">ждём завод {x.factory_waiting_days} дн.</span>}</span>
                <span className="fl-to"><span className="fl-lbl">{x.closed_at ? "Закрыт" : "Открыт"}</span>{x.closed_at ? fmtDate(x.closed_at) : `${x.days_open ?? 0} дн.`}</span>
              </Link>))}</div>)}
          <h3 className="mp-h3">Претензии заводу и переписка с заводом</h3>
          <Feed items={p.timeline.filter((e) => TAB_KINDS.warranty.includes(e.kind) || (e.kind === "letter" && e.party === "factory"))} empty="Гарантийных случаев не было." />
        </>)}

      {tab === "service" && (
        <>
          <div className="mp-cards">
            <div className="mp-fact"><span>Моточасы</span><b>{p.forecast.hours_now != null ? `≈ ${p.forecast.hours_now}` : "—"}</b>
              <span>{p.forecast.last_reading ? `показание ${p.forecast.last_reading.hours} на ${fmtDate(p.forecast.last_reading.on)}` : "показаний нет"}{p.forecast.per_day ? ` · ${p.forecast.per_day} м·ч/день` : ""}</span>
              {p.can_edit && <div className="row mp-hours"><input type="date" value={hrs.on} onChange={(e) => setHrs({ ...hrs, on: e.target.value })} aria-label="Дата показания" />
                <input inputMode="decimal" placeholder="м·ч" value={hrs.hours} onChange={(e) => setHrs({ ...hrs, hours: e.target.value })} aria-label="Моточасы" />
                <button className="btn ghost" disabled={!hrs.hours.trim()} onClick={addHours}>записать</button></div>}</div>
            <div className="mp-fact"><span>Следующее ТО</span><b>{nx ? `${nx.to_hours} м·ч${nx.due_on ? ` ≈ ${fmtDate(nx.due_on)}` : ""}` : "—"}</b>
              <span>{nx ? nx.kits.map((k) => k.name).join(", ") : p.kits.length ? "нет показаний моточасов" : "нет комплектов ТО для модели"}</span></div>
          </div>
          <h3 className="mp-h3">План ТО по регламенту модели</h3>
          {p.to_plan.length === 0 ? <div className="fl-empty">Для модели нет комплектов ТО — заведите их в «Каталог → Комплекты ТО» (интервал в моточасах и, при необходимости, в месяцах).</div> : (
            <table className="mp-plan"><thead><tr><th>Комплект</th><th>Регламент</th><th>Последнее</th><th>Следующее по м·ч</th><th>По календарю</th><th>Срок</th><th></th></tr></thead>
              <tbody>{p.to_plan.map((x) => (
                <tr key={x.kit_id} className={x.overdue ? "over" : x.days_left != null && x.days_left <= 14 ? "soon" : ""}>
                  <td><b>{x.name}</b></td><td>каждые {x.interval_hours} м·ч{x.interval_months ? ` или ${x.interval_months} мес.` : ""}</td>
                  <td>{x.last ? `${fmtDate(x.last.on)}${x.last.hours != null ? ` · ${x.last.hours} м·ч` : ""}` : <span className="muted">не было (отсчёт от {x.base_on ? fmtDate(x.base_on) : "ввода"})</span>}</td>
                  <td>{x.next_hours != null ? `${x.next_hours} м·ч` : "—"}{x.by_hours_on && <div className="muted">≈ {fmtDate(x.by_hours_on)}</div>}{x.hours_left != null && <div className="muted">осталось {x.hours_left} м·ч</div>}</td>
                  <td>{x.by_date ? fmtDate(x.by_date) : "—"}</td>
                  <td>{x.overdue ? <b className="mp-unc">просрочено</b> : x.due_on ? <>{fmtDate(x.due_on)}{x.basis && <div className="muted">по {x.basis === "моточасы" ? "моточасам" : "календарю"}</div>}</> : <span className="muted">нет данных</span>}</td>
                  <td>{p.can_edit && <button className="btn ghost" onClick={() => setToDone({ kit_id: x.kit_id, name: x.name, on: today(), hours: p.forecast.hours_now != null ? String(p.forecast.hours_now) : "", text: "" })}>выполнено</button>}</td>
                </tr>))}</tbody></table>)}
          {toDone && (
            <div className="card">
              <h3>{toDone.name} — отметить выполненным</h3>
              <div className="mf-grid">
                <label>Дата<input type="date" max={today()} value={toDone.on} onChange={(e) => setToDone({ ...toDone, on: e.target.value })} /></label>
                <label>Моточасы на момент ТО<input inputMode="decimal" value={toDone.hours} onChange={(e) => setToDone({ ...toDone, hours: e.target.value })} /></label>
              </div>
              <label className="mf-comment">Что сделано / замечания<textarea rows={2} value={toDone.text} onChange={(e) => setToDone({ ...toDone, text: e.target.value })} /></label>
              <div className="row mf-acts"><button className="btn primary" disabled={!toDone.hours.trim()} onClick={markTo}>Отметить</button><button className="btn ghost" onClick={() => setToDone(null)}>Отмена</button>
                <span className="muted">Следующее ТО по этому комплекту будет считаться от этой даты и моточасов.</span></div>
            </div>)}
          <div className="row mp-filter">
            {([["", "Всё"], ["maintenance", "ТО"], ["repair", "Ремонты"], ["order", "Наряды и обращения"], ["hours", "Моточасы"]] as const).map(([k, t]) => (
              <button key={k} type="button" className={"chip" + (hf === k ? " on" : "")} onClick={() => setHf(k)}>{t}</button>))}
          </div>
          <Feed items={of("service").filter((e) => !hf || (hf === "order" ? ["order", "request", "part_request"].includes(e.kind) : hf === "repair" ? ["repair", "inspection", "part"].includes(e.kind) : e.kind === hf))}
            empty="ТО и ремонтов в истории нет." />
        </>)}

      {tab === "letters" && (
        <>
          <div className="row mp-filter">
            {([["", "Все"], ["client", "С клиентом"], ["factory", "С заводом"], ["internal", "Внутренние"]] as const).map(([k, t]) => (
              <button key={k} type="button" className={"chip" + (party === k ? " on" : "")} onClick={() => setParty(k)}>{t}</button>))}
          </div>
          <Feed items={p.timeline.filter((e) => ["letter", "call"].includes(e.kind) || (e.kind === "warranty" && !!e.party)).filter((e) => !party || e.party === party)}
            empty="Переписки нет. Вставьте текст письма или приложите письмо / скриншот мессенджера." />
        </>)}

      {tab === "parts" && (
        <>
          <div className="row mp-casehead"><h3 className="mp-h3">Текущая комплектация</h3>
            <div className="row mf-acts">
              <label className="mf-same"><input type="checkbox" checked={showRemoved} onChange={(e) => setShowRemoved(e.target.checked)} /> показать снятые</label>
              {p.can_edit && !compForm && <button className="btn primary" onClick={() => setCompForm({ name: "", position: "", part_number: "", serial: "", manufacturer: "", original: true, installed_on: "" })}>+ Узел</button>}</div></div>
          {compForm && (
            <div className="card">
              <div className="mf-grid">
                <label>Узел / агрегат<input placeholder="Двигатель, КПП, мост…" value={compForm.name} onChange={(e) => setCompForm({ ...compForm, name: e.target.value })} /></label>
                <label>Место на машине<input placeholder="передний мост, левый борт…" value={compForm.position} onChange={(e) => setCompForm({ ...compForm, position: e.target.value })} /></label>
                <label>Артикул / модель узла<input value={compForm.part_number} onChange={(e) => setCompForm({ ...compForm, part_number: e.target.value })} /></label>
                <label>Серийный №<input value={compForm.serial} onChange={(e) => setCompForm({ ...compForm, serial: e.target.value })} /></label>
                <label>Производитель<input value={compForm.manufacturer} onChange={(e) => setCompForm({ ...compForm, manufacturer: e.target.value })} /></label>
                <label>Установлен<input type="date" max={today()} value={compForm.installed_on} onChange={(e) => setCompForm({ ...compForm, installed_on: e.target.value })} /></label>
              </div>
              <label className="mf-same"><input type="checkbox" checked={compForm.original} onChange={(e) => setCompForm({ ...compForm, original: e.target.checked })} /> из исходной комплектации при поставке</label>
              <div className="row mf-acts"><button className="btn primary" disabled={!compForm.name.trim()} onClick={addComp}>Добавить</button><button className="btn ghost" onClick={() => setCompForm(null)}>Отмена</button></div>
            </div>)}
          {repl && (
            <div className="card">
              <h3>{repl.with_new ? "Замена" : "Снятие"}: {repl.name}</h3>
              <div className="mf-grid">
                <label>Дата<input type="date" max={today()} value={repl.removed_on} onChange={(e) => setRepl({ ...repl, removed_on: e.target.value })} /></label>
                <label>Моточасы<input inputMode="decimal" value={repl.removed_hours} onChange={(e) => setRepl({ ...repl, removed_hours: e.target.value })} /></label>
                {repl.with_new && <><label>Серийный № нового<input value={repl.serial} onChange={(e) => setRepl({ ...repl, serial: e.target.value })} /></label>
                  <label>Артикул нового<input value={repl.part_number} onChange={(e) => setRepl({ ...repl, part_number: e.target.value })} /></label></>}
              </div>
              <label className="mf-comment">Причина<input value={repl.reason} onChange={(e) => setRepl({ ...repl, reason: e.target.value })} placeholder="износ, отказ, гарантийная замена, модернизация" /></label>
              <div className="row mf-acts"><button className="btn primary" disabled={!repl.reason.trim()} onClick={doReplace}>Записать</button><button className="btn ghost" onClick={() => setRepl(null)}>Отмена</button></div>
            </div>)}
          {p.components.length === 0 ? <div className="fl-empty">Состав машины не заполнен. Внесите ключевые агрегаты с серийными номерами — двигатель, КПП, мосты, гидронасосы.</div> : (
            <table className="mp-plan"><thead><tr><th>Узел</th><th>Место</th><th>Артикул</th><th>Серийный №</th><th>Установлен</th><th>Состояние</th><th></th></tr></thead>
              <tbody>{p.components.filter((x) => showRemoved || !x.removed_on).map((x) => (
                <tr key={x.id} className={x.removed_on ? "removed" : ""}>
                  <td><b>{x.name}</b>{x.manufacturer && <div className="muted">{x.manufacturer}</div>}</td><td>{x.position || "—"}</td><td>{x.part_number || "—"}</td><td>{x.serial || "—"}</td>
                  <td>{x.installed_on ? fmtDate(x.installed_on) : "—"}{x.installed_hours != null && <div className="muted">{x.installed_hours} м·ч</div>}</td>
                  <td>{x.removed_on ? <>снят {fmtDate(x.removed_on)}<div className="muted">{x.removal_reason}</div></> : x.original ? "исходный" : <span className="mp-ok">заменён / доустановлен</span>}</td>
                  <td>{p.can_edit && !x.removed_on && <span className="row mp-cbtn">
                    <button type="button" className="linkbtn" onClick={() => setRepl({ id: x.id, name: x.name, removed_on: today(), removed_hours: p.forecast.hours_now != null ? String(p.forecast.hours_now) : "", reason: "", with_new: true, serial: "", part_number: x.part_number })}>заменить</button>
                    <button type="button" className="linkbtn" onClick={() => setRepl({ id: x.id, name: x.name, removed_on: today(), removed_hours: "", reason: "", with_new: false, serial: "", part_number: "" })}>снять</button></span>}</td>
                </tr>))}</tbody></table>)}
          <h3 className="mp-h3">Замены узлов в истории</h3>
          <Feed items={of("parts")} empty="Замен узлов не было." />
        </>)}

      {tab === "catalog" && (
        <div className="card">
          <p className="muted">Детали из каталога запчастей, применимые к этой машине: по модели и серийному № {p.serial || "(не указан)"}. Детали других номеров той же модели не показываются;
            если номера машины нет в данных завода — они идут как «вероятно» с номерами машин, на которых есть.</p>
          <MachineCatalogParts machineId={p.id} />
        </div>)}

      {tab === "docs" && (
        <>
          <div className="card"><MachineDocs id={p.id} serial={p.serial} edit={p.can_edit} /></div>
          <h3 className="mp-h3">Файлы из истории машины</h3>
          <Feed items={p.timeline.filter((e) => (e.files?.length || 0) > 0)} empty="Файлов в записях истории нет." />
        </>)}

      {tab === "history" && <Feed items={p.timeline} empty="Записей нет." />}
    </>
  );
}
