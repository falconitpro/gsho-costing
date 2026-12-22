import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, fmtDate, getDevUser } from "../api";
import { Crumbs, useQueryParam } from "../components/Levels";
import { askConfirm, askPrompt } from "../components/Dialogs";
import { Empty, ErrorState, Loading } from "../components/States";
import { can, type Me } from "../types";
import { useUnsaved } from "../unsaved";
import { notifySaved } from "../toast";
import { DeadlineBadges, OrderContract, contractTitle, rateTitle, useClientContracts, type Deadlines, type Rate, type SContract } from "../components/ServiceContract";
import ServiceStock from "../components/ServiceStock";
import { PARTS_PAGE, PartsPager, type PartsPage } from "../components/PartsPager";

/** D-192 (I-1): рабочее место сервиса — наряды, обращения, справочники. Только новый вид.
 *  Наряд меняется только событиями (D-191): каждое действие уходит с номером события и версией наряда,
 *  сервер отвечает «применено», «объединено», «конфликт» или «отклонено» — с причиной. */

type Ev = { id: string; kind: string; kind_title: string; result: string; reason: string; actor_name: string; offline: boolean;
  received_at: string | null; payload: Record<string, unknown>; new_version: number | null };
type Item = { id: string; position: number; text: string; required: boolean; done: boolean; done_by_name: string; done_at: string | null };
type Work = { id: string; title: string; norm_hours: number | null; actual_hours: number | null; performer_id: string | null; performer_name: string; done: boolean; note: string };
type Photo = { id: string; url: string; filename: string; caption: string; taken_at: string | null; uploaded_at: string; uploaded_by_name: string;
  latitude: number | null; longitude: number | null; accuracy_m: number | null; geo_source: string; map_url: string; checklist_item_id: string | null; work_id: string | null };
type Gap = { code: string; name: string; problem: string; valid_until: string | null };
type Order = { id: string; number: string; status: string; status_title: string; client_name: string; site_name: string; machine_title: string;
  work_type_name: string; norm_hours: number | null; engineer_id: string | null; engineer_name: string; planned_start: string | null;
  planned_end: string | null; description: string; version: number; conflicts: number; signed_by_name: string; closed_at: string | null;
  billing?: string; actions?: string[]; checklist?: Item[]; works?: Work[]; photos?: Photo[]; diagnosis?: string; hours?: { norm: number | null; actual: number | null };
  permits?: { required: string[]; on: string; gaps: Gap[] }; events?: Ev[]; open_conflicts?: Ev[]; assigned_by_name?: string;
  site?: { name: string; address: string; access_mode_title: string; hse_notes: string; map_url: string } | null;
  machine?: { manufacturer: string; model: string; serial: string; warranty_until: string | null } | null;
  request?: { number: string; machine_down: boolean; sla_code: string; received_at: string | null; deadlines?: Deadlines } | null;
  client_id?: string; contract?: SContract | null; rate?: Rate | null; billing_title?: string };
type Req = { id: string; number: string; status: string; status_title: string; client_id: string; client_name: string; site_name: string;
  machine_title: string; channel: string; kind: string; sla_code: string; description: string; machine_down: boolean; received_at: string;
  reject_reason: string; orders: { id: string; number: string; status: string }[]; contract?: SContract | null; deadlines?: Deadlines };
type Ref = { id: string; code: string; name: string; is_draft: boolean; is_active: boolean; comment: string; category?: string; machine_kind?: string;
  norm_hours?: number | null; crew_size?: number; permit_codes?: string[]; checklist?: string[]; valid_months?: number | null;
  reaction_hours?: number | null; arrival_hours?: number | null; restore_hours?: number | null; calendar?: string };
type Refs = { work_types: Ref[]; permits: Ref[]; sla: Ref[]; categories: Record<string, string>; channels: Record<string, string>;
  statuses: Record<string, string>; request_statuses: Record<string, string>; drafts: number };
type Eng = { id: string; name: string; is_engineer: boolean; open_orders: number; gaps?: Gap[] };

const uid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);
const dt = (s: string | null | undefined) => (s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—");
const hrs = (v: number | null | undefined) => (v == null ? "не задано" : `${String(v).replace(".", ",")} ч`);
const RESULT: Record<string, string> = { applied: "выполнено", merged: "выполнено (объединено)", conflict: "конфликт — ждёт решения руководителя", rejected: "не выполнено" };
const STATUS_TONE: Record<string, string> = { draft: "", assigned: "info", in_progress: "warn", on_hold: "", ready_to_close: "ok", closed: "ok", cancelled: "" };
const OPEN = ["draft", "assigned", "in_progress", "on_hold", "ready_to_close"];
const ACTION_BTN: [string, string][] = [["start", "Начать"], ["hold", "Приостановить"], ["resume", "Возобновить"], ["ready", "Готов к закрытию"],
  ["reopen", "Вернуть в работу"], ["close", "Закрыть с подписью клиента"], ["cancel", "Отменить наряд"]];

export default function ServicePage({ me }: { me: Me }) {
  const [tab, setTab] = useQueryParam("tab");
  const engOnly = me.roles.length > 0 && me.roles.every((r) => r.code === "engineer");
  const showReq = !engOnly && can(me, "service_orders");
  const showRefs = can(me, "service_refs");
  if (!can(me, "service_orders")) return <div><h1>Сервис</h1><Empty title="Нет доступа к сервису" hint="Доступ выдаёт ЗГД в «Уровнях доступа»: группа «Сервис: обращения и наряды»." /></div>;
  const cur = tab === "requests" && showReq ? "requests" : tab === "refs" && showRefs ? "refs" : tab === "plan" && showReq ? "plan" : tab === "permits" ? "permits" : "orders";
  return (
    <div className="sv-page">
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Сервис" }]} />
      <div className="page-head"><h1>Сервис</h1>{engOnly && <span className="muted">наряды, назначенные вам</span>}</div>
      {(showReq || showRefs) && <div className="tabs" role="tablist">
        <button role="tab" aria-selected={cur === "orders"} className={cur === "orders" ? "active" : ""} onClick={() => setTab(null, { drop: ["o"] })}>Наряды</button>
        {showReq && <button role="tab" aria-selected={cur === "requests"} className={cur === "requests" ? "active" : ""} onClick={() => setTab("requests", { drop: ["o"] })}>Обращения</button>}
        {showReq && <button role="tab" aria-selected={cur === "plan"} className={cur === "plan" ? "active" : ""} onClick={() => setTab("plan", { drop: ["o"] })}>План</button>}
        <button role="tab" aria-selected={cur === "permits"} className={cur === "permits" ? "active" : ""} onClick={() => setTab("permits", { drop: ["o"] })}>{engOnly ? "Мои допуски" : "Допуски"}</button>
        {showRefs && <button role="tab" aria-selected={cur === "refs"} className={cur === "refs" ? "active" : ""} onClick={() => setTab("refs", { drop: ["o"] })}>Справочники</button>}
      </div>}
      {cur === "orders" ? <OrdersTab me={me} engOnly={engOnly} /> : cur === "requests" ? <RequestsTab me={me} /> : cur === "plan" ? <PlanTab />
        : cur === "permits" ? <PermitsTab me={me} engOnly={engOnly} /> : <RefsTab me={me} />}
    </div>);
}

/* ─────────────── наряды ─────────────── */

function OrdersTab({ me, engOnly }: { me: Me; engOnly: boolean }) {
  const [oid, setOid] = useQueryParam("o");
  const [filter, setFilter] = useState("open");
  const [eng, setEng] = useState("");
  const [data, setData] = useState<{ items: Order[]; statuses: Record<string, string>; counts: Record<string, number> } | null>(null);
  const [err, setErr] = useState("");
  const [engs, setEngs] = useState<Eng[]>([]);
  const head = !engOnly && can(me, "service_orders", 2);
  const load = () => {
    const p = new URLSearchParams({ limit: "300" });
    if (filter !== "open" && filter !== "all") p.set("status", filter);
    if (eng) p.set("engineer_id", eng);
    api.get<typeof data & object>(`/api/service/orders?${p}`).then((r) => { setData(r); setErr(""); }).catch((e) => setErr((e as Error).message));
  };
  useEffect(load, [filter, eng]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (head) api.get<Eng[]>("/api/service/engineers").then(setEngs).catch(() => setEngs([])); }, [head]);
  const rows = useMemo(() => (data?.items || []).filter((o) => filter !== "open" || OPEN.includes(o.status)), [data, filter]);
  if (err && !data) return <ErrorState hint={err} onRetry={load} />;
  if (!data) return <Loading />;
  const c = data.counts;
  const conflicts = data.items.reduce((s, o) => s + (o.conflicts || 0), 0);
  const kpi = (key: string, label: string, n: number, tone = "") => (
    <button type="button" className={`cp-kpi sv-kpi ${tone}${filter === key ? " on" : ""}`} aria-pressed={filter === key} onClick={() => setFilter(filter === key ? "open" : key)}>
      <b>{n}</b><span>{label}</span></button>);
  return (
    <div className={"pc-shell" + (oid ? " with-card" : "")}>
      <div>
        <div className="cp-kpis sv-kpis">
          {head && kpi("draft", "Ждут назначения", c.draft || 0)}
          {kpi("assigned", "Назначены", c.assigned || 0)}
          {kpi("in_progress", c.on_hold ? `В работе · приостановлено ${c.on_hold}` : "В работе", (c.in_progress || 0) + (c.on_hold || 0), "warn")}
          {kpi("ready_to_close", "Готовы к закрытию", c.ready_to_close || 0, "ok")}
          {conflicts > 0 && <div className="cp-kpi sv-kpi bad"><b>{conflicts}</b><span>Конфликтов{head ? " — решите в карточке" : ""}</span></div>}
        </div>
        <div className="pc-toolbar sv-toolbar">
          <div className="pc-groups" role="group" aria-label="Статус наряда">
            {[["open", "Открытые"], ...Object.entries(data.statuses).filter(([k]) => !(engOnly && k === "draft")), ["all", "Все"]].map(([k, t]) => (
              <button key={k} type="button" className={filter === k ? "on" : ""} aria-pressed={filter === k} onClick={() => setFilter(k)}>{t}</button>))}
          </div>
          {head && <label className="f sv-eng">Исполнитель<select value={eng} onChange={(e) => setEng(e.target.value)}>
            <option value="">все</option>{engs.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>}
        </div>
        {rows.length === 0 ? <Empty title={filter === "open" ? "Открытых нарядов нет" : "Нарядов с таким статусом нет"}
          hint={engOnly ? "Новые наряды назначает руководитель сервиса — они появятся здесь." : head ? "Наряд создаётся из обращения: вкладка «Обращения» → «Создать наряд»." : undefined}
          action={filter !== "open" ? <button className="btn ghost" onClick={() => setFilter("open")}>Показать открытые</button> : undefined} /> : (
          <table className="pc-table nv-cards sv-table">
            <thead><tr><th>Наряд</th><th>Клиент · площадка</th><th>Машина · работы</th><th>Исполнитель</th><th>Статус</th><th>План</th></tr></thead>
            <tbody>{rows.map((o) => (
              <tr key={o.id} className={oid === o.id ? "cur" : ""} tabIndex={0} onClick={() => setOid(o.id)} onKeyDown={(e) => { if (e.key === "Enter") setOid(o.id); }}>
                <td className="pc-art">{o.number}</td>
                <td data-label="Клиент · площадка"><div className="pc-name">{o.client_name}</div><div className="pc-sub">{o.site_name || "площадка не указана"}</div></td>
                <td data-label="Машина · работы">{o.machine_title || <span className="muted">машина не указана</span>}<div className="pc-sub">{o.work_type_name}</div></td>
                <td data-label="Исполнитель">{o.engineer_name || <span className="muted">не назначен</span>}</td>
                <td data-label="Статус"><span className={`badge ${STATUS_TONE[o.status] || ""}`}>{o.status_title}</span>
                  {o.conflicts > 0 && <span className="badge bad sv-conf">конфликт · {o.conflicts}</span>}</td>
                <td data-label="План">{o.planned_start ? dt(o.planned_start) : <span className="muted">—</span>}</td>
              </tr>))}</tbody>
          </table>)}
      </div>
      {oid && <aside className="pc-panel" aria-label="Карточка наряда">
        <button type="button" className="btn ghost pc-close" onClick={() => setOid(null)} aria-label="Закрыть карточку">✕</button>
        <OrderCard userId={me.id} id={oid} engs={engs} onChanged={load} engOnly={engOnly} /></aside>}
    </div>);
}

function OrderCard({ id, engs: engsAll, onChanged, engOnly, userId }: { userId: string; id: string; engs: Eng[]; onChanged: () => void; engOnly: boolean }) {
  const [engs, setEngs] = useState<Eng[]>(engsAll);
  const [override, setOverride] = useState<{ eng: string; reason: string } | null>(null);
  const [workTypes, setWorkTypes] = useState<{ id: string; name: string; norm_hours: number | null }[]>([]);
  const [diag, setDiag] = useState<string | null>(null);
  const [o, setO] = useState<Order | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState<{ tone: string; text: string } | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [plan, setPlan] = useState({ start: "", end: "" });
  useEffect(() => {
    if (engsAll.length) api.get<Eng[]>(`/api/service/engineers?order_id=${id}`).then(setEngs).catch(() => setEngs(engsAll));
  }, [id, engsAll]);
  useEffect(() => { api.get<Refs>("/api/service/refs").then((r) => setWorkTypes(r.work_types.filter((w) => w.is_active).map((w) => ({ id: w.id, name: w.name, norm_hours: w.norm_hours ?? null })))).catch(() => setWorkTypes([])); }, []);
  const fetchOrder = () => api.get<Order>(`/api/service/orders/${id}`).then((r) => { setO(r); setPlan({ start: local(r.planned_start), end: local(r.planned_end) }); })
    .catch((e) => setErr((e as Error).message));
  useEffect(() => {
    setO(null); setMsg(null); setNote(""); setDiag(null); setOverride(null);
    fetchOrder();
  }, [id]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (err) return <div className="card"><ErrorState hint={err} /></div>;
  if (!o) return <div className="card"><Loading /></div>;
  const act = new Set(o.actions || []);

  function done(r: { event: Ev; order: Order }) {
    setO(r.order); setPlan({ start: local(r.order.planned_start), end: local(r.order.planned_end) });
    const e = r.event;
    setMsg({ tone: e.result === "applied" || e.result === "merged" ? "ok" : e.result === "conflict" ? "warn" : "error",
      text: `${e.kind_title}: ${RESULT[e.result] || e.result}${e.reason ? ` — ${e.reason}` : ""}` });
    onChanged();
  }
  async function upload(file: File, extra: Record<string, string>) {
    if (!o) return;
    if (file.size > 10 * 1024 * 1024) { setMsg({ tone: "error", text: "Фото больше 10 МБ — уменьшите размер или снимите заново" }); return; }
    setBusy(true);
    const geo = await new Promise<GeolocationPosition | null>((res) => {
      if (!navigator.geolocation) { res(null); return; }
      navigator.geolocation.getCurrentPosition(res, () => res(null), { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 });
    });
    const f: Record<string, string> = { base_version: String(o.version), event_id: uid(), device_id: "web", ...extra };
    if (geo) { f.latitude = String(geo.coords.latitude); f.longitude = String(geo.coords.longitude); f.accuracy_m = String(Math.round(geo.coords.accuracy)); }
    try { done(await api.upload<{ event: Ev; order: Order }>(`/api/service/orders/${o.id}/photos`, file, f)); }
    catch (e) { setMsg({ tone: "error", text: (e as Error).message }); } finally { setBusy(false); }
  }
  async function send(kind: string, payload: Record<string, unknown> = {}) {
    if (!o) return;
    setBusy(true);
    try {
      const r = await api.post<{ event: Ev; order: Order }>(`/api/service/orders/${o.id}/events`,
        { id: uid(), kind, base_version: o.version, payload, device_id: "web" });
      if (r.event.result === "rejected" && kind === "assign" && r.event.reason.startsWith("Нет допусков")) setOverride({ eng: String(payload.engineer_id), reason: "" });
      if (r.event.result !== "rejected" && kind === "assign") setOverride(null);
      setO(r.order); setPlan({ start: local(r.order.planned_start), end: local(r.order.planned_end) });
      const e = r.event;
      setMsg({ tone: e.result === "applied" || e.result === "merged" ? "ok" : e.result === "conflict" ? "warn" : "error",
        text: `${e.kind_title}: ${RESULT[e.result] || e.result}${e.reason ? ` — ${e.reason}` : ""}` });
      onChanged();
    } catch (e) { setMsg({ tone: "error", text: (e as Error).message }); } finally { setBusy(false); }
  }
  async function doAction(kind: string) {
    if (kind === "close") {
      const name = await askPrompt("ФИО представителя клиента, подписавшего закрытие", o?.signed_by_name || "", { title: "Закрытие наряда" });
      if (name?.trim()) send("close", { signed_by_name: name.trim() });
    } else if (kind === "cancel") {
      const reason = await askPrompt("Причина отмены наряда", "", { title: "Отмена наряда" });
      if (reason?.trim()) send("cancel", { reason: reason.trim() });
    } else send(kind);
  }
  const items = o.checklist || [];
  const left = items.filter((i) => i.required && !i.done).length;
  return (
    <div className="card sv-card">
      <h2>{o.number} <span className={`badge ${STATUS_TONE[o.status] || ""}`}>{o.status_title}</span></h2>
      {o.engineer_id === userId && act.has("checklist") && <a className="btn secondary" href={"/field/index.html#" + o.id}>Подготовить наряд для работы без сети</a>}
      <div className="muted">{[o.client_name, o.work_type_name].filter(Boolean).join(" · ")}</div>
      {msg && <div className={`alert ${msg.tone === "ok" ? "info" : msg.tone}`} role="status">{msg.text}</div>}
      {o.request?.machine_down && <div className="alert warn">Машина стоит{o.request.sla_code ? ` · срок реакции ${o.request.sla_code}` : ""} · обращение {o.request.number} от {dt(o.request.received_at)}</div>}
      {o.request?.deadlines && <DeadlineBadges dl={o.request.deadlines} />}
      {!engOnly && o.client_id && <OrderContract orderId={o.id} clientId={o.client_id} billing={o.billing} billingTitle={o.billing_title} contract={o.contract}
        rate={o.rate} canEdit={!["closed", "cancelled"].includes(o.status) && (o.actions || []).length > 0} onChanged={() => { fetchOrder(); onChanged(); }} />}

      {ACTION_BTN.some(([k]) => act.has(k)) && <div className="row sv-actions">
        {ACTION_BTN.filter(([k]) => act.has(k)).map(([k, t]) => (
          <button key={k} className={"btn" + (k === "cancel" ? " ghost" : k === "close" || k === "start" || k === "ready" ? " primary" : "")} disabled={busy}
            onClick={() => doAction(k)}>{t}</button>))}
      </div>}
      {(act.has("ready") || act.has("close")) && left > 0 && <div className="muted">Чтобы закрыть, отметьте обязательные пункты чек-листа: осталось {left}.</div>}

      {(o.open_conflicts?.length || 0) > 0 && <>
        <h3>Конфликты</h3>
        <ul className="sv-events">{o.open_conflicts!.map((e) => (
          <li key={e.id} className="sv-ev conflict"><b>{e.kind_title}</b> · {e.actor_name}{e.offline ? " · без связи" : ""} · {dt(e.received_at)}
            <div>{e.reason}</div>
            {act.has("resolve") && <div className="row">
              <button className="btn" disabled={busy} onClick={() => send("resolve", { event_id: e.id, decision: "accept" })}>Принять действие</button>
              <button className="btn ghost" disabled={busy} onClick={() => send("resolve", { event_id: e.id, decision: "dismiss" })}>Отклонить</button></div>}
            {!act.has("resolve") && <div className="muted">Ждёт решения руководителя сервиса.</div>}
          </li>))}</ul></>}

      <h3>Площадка и машина</h3>
      <dl className="sv-dl">
        <dt>Площадка</dt><dd>{o.site ? <>{o.site.name}{o.site.address && <div className="muted">{o.site.address}</div>}
          {o.site.map_url && <a href={o.site.map_url} target="_blank" rel="noreferrer">Открыть в Яндекс Картах</a>}</> : "не указана"}</dd>
        {o.site?.access_mode_title && <><dt>Допуск</dt><dd>{o.site.access_mode_title}</dd></>}
        {o.site?.hse_notes && <><dt>Охрана труда</dt><dd className="cs-hse">{o.site.hse_notes}</dd></>}
        <dt>Машина</dt><dd>{o.machine ? [o.machine.manufacturer, o.machine.model, o.machine.serial && `зав. № ${o.machine.serial}`].filter(Boolean).join(" · ") : "не указана"}
          {o.machine?.warranty_until && <div className="muted">гарантия до {fmtDate(o.machine.warranty_until)}</div>}</dd>
        <dt>Работы</dt><dd>{o.work_type_name || "—"}{o.work_type_name && <span className="muted"> · норматив {hrs(o.norm_hours)}</span>}</dd>
        {o.description && <><dt>Описание</dt><dd className="sv-pre">{o.description}</dd></>}
      </dl>

      <h3>Исполнитель и сроки</h3>
      <dl className="sv-dl">
        <dt>Инженер</dt><dd>{o.engineer_name || <span className="muted">не назначен</span>}{o.assigned_by_name && <span className="muted"> · назначил {o.assigned_by_name}</span>}</dd>
        <dt>План</dt><dd>{o.planned_start ? `${dt(o.planned_start)} — ${dt(o.planned_end)}` : <span className="muted">не запланирован</span>}</dd>
        {o.signed_by_name && <><dt>Подпись клиента</dt><dd>{o.signed_by_name}{o.closed_at && <span className="muted"> · закрыт {dt(o.closed_at)}</span>}</dd></>}
      </dl>
      {act.has("assign") && <div className="grid cols-3 sv-assign">
        <label className="f">Назначить инженера<select value={o.engineer_id || ""} disabled={busy} onChange={(e) => e.target.value && send("assign", { engineer_id: e.target.value })}>
          <option value="">— выберите —</option>
          {engs.map((e) => <option key={e.id} value={e.id}>{e.name}{e.is_engineer ? "" : " (руководитель)"} · открытых {e.open_orders}{e.gaps?.length ? ` · нет допусков: ${e.gaps.length}` : ""}</option>)}</select></label>
        <label className="f">Начало<input type="datetime-local" value={plan.start} onChange={(e) => setPlan({ ...plan, start: e.target.value })} /></label>
        <label className="f">Окончание<input type="datetime-local" value={plan.end} onChange={(e) => setPlan({ ...plan, end: e.target.value })} /></label>
        <div className="row"><button className="btn ghost" disabled={busy || (plan.start === local(o.planned_start) && plan.end === local(o.planned_end))}
          onClick={() => send("plan", { planned_start: iso(plan.start), planned_end: iso(plan.end) })}>Сохранить сроки</button></div>
      </div>}
      {override && <div className="alert warn sv-override">
        <div>У сотрудника нет нужных допусков{(() => { const e = engs.find((x) => x.id === override.eng); return e?.gaps?.length ? `: ${e.gaps.map((g) => `${g.code} — ${g.problem === "missing" ? "нет" : g.problem === "unfit" ? "не годен по медосмотру" : "истёк " + fmtDate(g.valid_until)}`).join("; ")}` : ""; })()}. Назначить можно только с причиной — она попадёт в историю наряда.</div>
        <label className="f">Причина<input value={override.reason} onChange={(e) => setOverride({ ...override, reason: e.target.value })} placeholder="Например: допуск оформляется, работает под надзором" /></label>
        <div className="row"><button className="btn" disabled={busy || !override.reason.trim()} onClick={() => send("assign", { engineer_id: override.eng, override_reason: override.reason.trim() })}>Назначить с причиной</button>
          <button className="btn ghost" onClick={() => setOverride(null)}>отмена</button></div>
      </div>}
      {(o.permits?.required.length || 0) > 0 && <div className={"sv-permit-line" + (o.permits!.gaps.length ? " bad" : "")}>
        Нужные допуски на {fmtDate(o.permits!.on)}: {o.permits!.required.join(", ")}
        {o.engineer_id && (o.permits!.gaps.length ? <b> · у исполнителя нет: {o.permits!.gaps.map((g) => g.problem === "missing" ? g.code : g.problem === "unfit" ? `${g.code} (не годен)` : `${g.code} (истёк)`).join(", ")}</b> : " · у исполнителя все есть")}
      </div>}

      <h3>Диагностика</h3>
      {diag === null ? <>
        {o.diagnosis ? <p className="sv-pre">{o.diagnosis}</p> : <p className="muted">Заключения пока нет.</p>}
        {act.has("diagnosis") && <button className="btn ghost" onClick={() => setDiag(o.diagnosis || "")}>{o.diagnosis ? "Изменить заключение" : "Записать заключение"}</button>}
      </> : <>
        <textarea rows={3} value={diag} onChange={(e) => setDiag(e.target.value)} aria-label="Заключение диагностики" placeholder="Причина неисправности, что нужно сделать, какие детали" />
        <div className="row"><button className="btn" disabled={busy || !diag.trim()} onClick={async () => { await send("diagnosis", { text: diag.trim() }); setDiag(null); }}>Сохранить</button>
          <button className="btn ghost" onClick={() => setDiag(null)}>отмена</button></div></>}

      <h3>Работы{o.hours && (o.hours.norm != null || o.hours.actual != null) && <span className="muted"> · норматив {hrs(o.hours.norm)}, факт {hrs(o.hours.actual)}</span>}</h3>
      {(o.works || []).length === 0 ? <p className="muted">Работ нет. Добавьте вид работ — норматив подставится из справочника.</p> : (
        <ul className="sv-works">{o.works!.map((w) => <WorkRow key={w.id} w={w} can={act.has("work_update")} busy={busy} onSave={(p) => send("work_update", { work_id: w.id, ...p })} />)}</ul>)}
      {act.has("work_add") && <label className="f sv-addwork">Добавить работу<select value="" disabled={busy} onChange={(e) => e.target.value && send("work_add", { work_type_id: e.target.value })}>
        <option value="">— вид работ —</option>{workTypes.map((w) => <option key={w.id} value={w.id}>{w.name} · {hrs(w.norm_hours)}</option>)}</select></label>}

      {o.machine && act.has("work_add") && <OrderKits orderId={o.id} works={o.works || []} busy={busy} onAddWork={(id) => send("work_add", { work_type_id: id })} />}
      {o.machine && <OrderParts orderId={o.id} />}

      <h3>Чек-лист{items.length > 0 && <span className="muted"> · {items.filter((i) => i.done).length} из {items.length}</span>}</h3>
      {items.length === 0 ? <p className="muted">Пунктов нет — у вида работ не задан шаблон.</p> : (
        <ul className="sv-check">{items.map((i) => (
          <li key={i.id} className={i.done ? "done" : ""}>
            <label><input type="checkbox" checked={i.done} disabled={busy || !act.has("checklist")} onChange={(e) => send("checklist", { item_id: i.id, done: e.target.checked })} />
              <span>{i.text}{i.required && !i.done && <span className="sv-req" aria-label="обязательный"> *</span>}</span></label>
            {i.done && i.done_by_name && <div className="pc-sub">{i.done_by_name} · {dt(i.done_at)}</div>}
          </li>))}</ul>)}

      {!engOnly && <>
        <h3>Оплата</h3>
        {act.has("billing") ? <label className="f sv-billing">Вид оплаты<select value={o.billing || "client"} disabled={busy} onChange={(e) => send("billing", { billing: e.target.value })}>
          {Object.entries(BILLING).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
          : <p>{BILLING[o.billing || "client"]}</p>}
        <EstimateBlock orderId={o.id} works={o.works || []} />
        <ServiceStock orderId={o.id} status={o.status} />
      </>}
      <DocumentsBlock orderId={o.id} status={o.status} />

      <h3>Фото{(o.photos || []).length > 0 && <span className="muted"> · {o.photos!.length}</span>}</h3>
      {(o.photos || []).length > 0 && <ul className="sv-photos">{o.photos!.map((p) => (
        <li key={p.id}><AuthImg url={p.url} alt={p.caption || p.filename} />
          <div className="pc-sub">{p.caption && <b>{p.caption} · </b>}{dt(p.taken_at || p.uploaded_at)} · {p.uploaded_by_name}</div>
          <div className="pc-sub">{p.map_url ? <a href={p.map_url} target="_blank" rel="noreferrer">на карте{p.accuracy_m ? ` (±${Math.round(p.accuracy_m)} м)` : ""}{p.geo_source === "exif" ? " · из снимка" : ""}</a> : "без координат"}</div>
        </li>))}</ul>}
      {act.has("photo") && <PhotoAdd busy={busy} items={items} works={o.works || []} onUpload={upload} />}
      <p className="muted sv-photo-note">До 10 МБ, хранится 10 лет. Координаты берутся с устройства (если разрешён доступ к геопозиции) или из снимка.</p>

      {act.has("note") && <>
        <h3>Заметка</h3>
        <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Что сделано, что обнаружено, что нужно" aria-label="Текст заметки" />
        <div className="row"><button className="btn ghost" disabled={busy || !note.trim()} onClick={async () => { await send("note", { text: note.trim() }); setNote(""); }}>Добавить заметку</button></div></>}

      <h3>История</h3>
      <ul className="sv-events">{[...(o.events || [])].reverse().map((e) => (
        <li key={e.id} className={`sv-ev ${e.result}`}>
          <b>{e.kind_title}</b>{e.kind === "note" && <span className="sv-pre"> — {String(e.payload.text || "")}</span>}
          <div className="pc-sub">{e.actor_name || "—"} · {dt(e.received_at)}{e.offline ? " · без связи" : ""}
            {e.result !== "applied" && <span className={`badge ${e.result === "conflict" ? "warn" : e.result === "rejected" ? "" : "info"}`}>{RESULT[e.result]}</span>}</div>
          {e.reason && <div className="muted">{e.reason}</div>}
        </li>))}</ul>
    </div>);
}

const local = (s: string | null | undefined) => {
  if (!s) return "";
  const d = new Date(s); const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
};
const iso = (s: string) => (s ? new Date(s).toISOString() : null);

/* ─────────────── обращения ─────────────── */

type Opt = { id: string; name: string };
const REQ_EMPTY = { client_id: "", site_id: "", machine_id: "", channel: "phone", kind: "repair", sla_code: "", description: "", machine_down: false,
  contract_id: "", contract_sla_code: "" };
type Mk = { req: Req; wt: string; billing: string; contract_id: string; rate_code: string };

function RequestsTab({ me }: { me: Me }) {
  const nav = useNavigate();
  const [status, setStatus] = useState("new");
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Req[] | null>(null);
  const [refs, setRefs] = useState<Refs | null>(null);
  const [form, setForm] = useState<typeof REQ_EMPTY | null>(null);
  const [msg, setMsg] = useState("");
  const [mk, setMk] = useState<Mk | null>(null);
  const mkContracts = useClientContracts(mk ? mk.req.client_id : "");
  const mkCur = mkContracts.find((c) => c.id === mk?.contract_id);
  const edit = can(me, "service_orders", 2);
  const load = () => api.get<{ items: Req[] }>(`/api/service/requests?limit=300${status ? `&status=${status}` : ""}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ""}`)
    .then((r) => setItems(r.items)).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, [status]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (can(me, "service_refs")) api.get<Refs>("/api/service/refs").then(setRefs).catch(() => setRefs(null)); }, [me]);
  const reject = async (r: Req) => {
    const reason = await askPrompt(`Почему обращение ${r.number} отклоняется?`, "", { title: "Отклонить обращение" });
    if (!reason?.trim()) return;
    try { await api.post(`/api/service/requests/${r.id}/reject`, { reason: reason.trim() }); setMsg(`Обращение ${r.number} отклонено`); load(); }
    catch (e) { setMsg((e as Error).message); }
  };
  const makeOrder = async () => {
    if (!mk) return;
    try {
      const o = await api.post<Order>("/api/service/orders", { request_id: mk.req.id, work_type_id: mk.wt || null, billing: mk.billing,
        contract_id: mk.billing === "client" || mk.contract_id ? mk.contract_id || null : null, rate_code: mk.rate_code });
      setMk(null); nav(`/service?o=${o.id}`);
    } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <div>
      <div className="pc-toolbar sv-toolbar">
        <div className="pc-groups" role="group" aria-label="Статус обращения">
          {[["new", "Новые"], ["accepted", "Принятые"], ["done", "Выполненные"], ["rejected", "Отклонённые"], ["", "Все"]].map(([k, t]) => (
            <button key={k || "all"} type="button" className={status === k ? "on" : ""} aria-pressed={status === k} onClick={() => setStatus(k)}>{t}</button>))}
        </div>
        <form className="row sv-search" onSubmit={(e) => { e.preventDefault(); load(); }}>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Номер или текст" aria-label="Поиск обращений" />
          <button className="btn ghost">Найти</button></form>
        {edit && !form && <button className="btn add primary" onClick={() => setForm({ ...REQ_EMPTY })}>Обращение</button>}
      </div>
      {msg && <div className="alert info" role="status">{msg}</div>}
      {form && refs && <RequestForm refs={refs} form={form} setForm={setForm} onDone={(n) => { setForm(null); setMsg(`Обращение ${n} заведено`); setStatus("new"); load(); }} />}
      {mk && <div className="card sv-mk">
        <h3>Наряд по обращению {mk.req.number}</h3>
        <label className="f">Вид работ (шаблон чек-листа и норматив)<select value={mk.wt} onChange={(e) => setMk({ ...mk, wt: e.target.value })}>
          <option value="">без вида работ</option>
          {(refs?.work_types || []).filter((w) => w.is_active).map((w) => <option key={w.id} value={w.id}>{w.name}{w.is_draft ? " (черновик)" : ""} · {hrs(w.norm_hours)}</option>)}</select></label>
        <label className="f">Вид оплаты<select value={mk.billing} onChange={(e) => setMk({ ...mk, billing: e.target.value })}>
          <option value="client">За счёт клиента — по договору</option><option value="warranty">Гарантия</option><option value="goodwill">За счёт компании</option></select></label>
        <label className="f">Договор{mk.billing === "client" ? " *" : ""}<select value={mk.contract_id} onChange={(e) => setMk({ ...mk, contract_id: e.target.value, rate_code: "" })}>
          <option value="">{mkContracts.length ? (mk.billing === "client" ? "— выберите договор —" : "без договора") : "у клиента нет действующих договоров"}</option>
          {mkContracts.map((c) => <option key={c.id} value={c.id}>{contractTitle(c)}</option>)}</select></label>
        {mkCur && mkCur.rates.length > 0 && <label className="f">Ставка нормо-часа<select value={mk.rate_code} onChange={(e) => setMk({ ...mk, rate_code: e.target.value })}>
          {mkCur.rates.length > 1 && <option value="">— выберите —</option>}{mkCur.rates.map((r) => <option key={r.code} value={r.code}>{rateTitle(r)}</option>)}</select></label>}
        {mk.billing === "client" && !mkContracts.length && <div className="sc-warn">Работы за счёт клиента выполняются только по договору. Внесите договор в реестр (Юридический блок → Договоры) или выберите гарантию / за счёт компании.</div>}
        <div className="row"><button className="btn primary" disabled={mk.billing === "client" && !mk.contract_id} onClick={makeOrder}>Создать наряд</button><button className="btn ghost" onClick={() => setMk(null)}>отмена</button></div>
      </div>}
      {!items ? <Loading /> : items.length === 0 ? <Empty title="Обращений нет" hint={edit ? "Обращение клиента заводится кнопкой «Обращение»: клиент, площадка, машина, что случилось." : undefined} /> : (
        <table className="pc-table nv-cards sv-table">
          <thead><tr><th>Обращение</th><th>Клиент · площадка</th><th>Что случилось</th><th>Статус</th><th /></tr></thead>
          <tbody>{items.map((r) => (
            <tr key={r.id}>
              <td className="pc-art">{r.number}<div className="pc-sub">{dt(r.received_at)} · {refs?.channels[r.channel] || r.channel}</div></td>
              <td data-label="Клиент · площадка"><div className="pc-name">{r.client_name}</div><div className="pc-sub">{[r.site_name, r.machine_title].filter(Boolean).join(" · ") || "площадка не указана"}</div></td>
              <td data-label="Что случилось">{r.machine_down && <span className="badge bad">машина стоит</span>} {r.sla_code && <span className="badge">{r.sla_code}</span>} <DeadlineBadges dl={r.deadlines} />
                {r.contract && <div className="pc-sub">договор {contractTitle(r.contract)}</div>}
                <div className="sv-clamp">{r.description}</div>{r.reject_reason && <div className="muted">Причина: {r.reject_reason}</div>}</td>
              <td data-label="Статус"><span className="badge">{r.status_title}</span>
                {r.orders.map((o) => <div key={o.id}><Link to={`/service?o=${o.id}`}>{o.number}</Link></div>)}</td>
              <td>{edit && (r.status === "new" || r.status === "accepted") && <div className="row sv-rowact">
                <button className="btn ghost" onClick={() => setMk({ req: r, wt: "", billing: "client", contract_id: r.contract?.id || "", rate_code: "" })}>Создать наряд</button>
                {r.status === "new" && <button className="btn ghost" onClick={() => reject(r)}>Отклонить</button>}</div>}</td>
            </tr>))}</tbody>
        </table>)}
    </div>);
}

function RequestForm({ refs, form, setForm, onDone }: { refs: Refs; form: typeof REQ_EMPTY; setForm: (f: typeof REQ_EMPTY | null) => void; onDone: (number: string) => void }) {
  const [clients, setClients] = useState<Opt[]>([]);
  const [sites, setSites] = useState<Opt[]>([]);
  const [machines, setMachines] = useState<{ id: string; title: string; site_id: string | null }[]>([]);
  const [err, setErr] = useState("");
  const contracts = useClientContracts(form.client_id);
  const cur = contracts.find((c) => c.id === form.contract_id);
  useEffect(() => { api.get<Opt[]>("/api/refs/clients").then(setClients).catch(() => setClients([])); }, []);
  useEffect(() => {
    if (!form.client_id) { setSites([]); setMachines([]); return; }
    api.get<{ items: Opt[] }>(`/api/clients/sites?client_id=${form.client_id}`).then((r) => setSites(r.items)).catch(() => setSites([]));
    api.get<{ id: string; manufacturer: string; model: string; serial: string; site_id: string | null }[]>(`/api/parts/fleet/machines?client_id=${form.client_id}`)
      .then((r) => setMachines(r.map((m) => ({ id: m.id, site_id: m.site_id, title: [m.manufacturer, m.model, m.serial].filter(Boolean).join(" · ") || "машина" }))))
      .catch(() => setMachines([]));
  }, [form.client_id]);
  const ms = machines.filter((m) => !form.site_id || !m.site_id || m.site_id === form.site_id);
  const save = async () => {
    setErr("");
    try {
      const r = await api.post<Req>("/api/service/requests", { ...form, site_id: form.site_id || null, machine_id: form.machine_id || null,
        contract_id: form.contract_id || null, sla_code: cur?.sla.length ? "" : form.sla_code, contract_sla_code: cur?.sla.length ? form.contract_sla_code : "" });
      onDone(r.number);
    } catch (e) { setErr((e as Error).message); }
  };
  const dirty = form.description.trim() || form.client_id;
  useUnsaved(dirty, "обращение");
  return (
    <div className="card sv-form">
      <h3>Новое обращение</h3>
      {err && <div className="alert error">{err}</div>}
      <div className="grid cols-3">
        <label className="f">Клиент *<select value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value, site_id: "", machine_id: "", contract_id: "", contract_sla_code: "" })}>
          <option value="">— выберите —</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label className="f">Площадка<select value={form.site_id} disabled={!form.client_id} onChange={(e) => setForm({ ...form, site_id: e.target.value, machine_id: "" })}>
          <option value="">{!form.client_id ? "сначала выберите клиента" : sites.length ? "— не указана —" : "у клиента нет площадок"}</option>{sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
        <label className="f">Машина<select value={form.machine_id} disabled={!form.client_id} onChange={(e) => setForm({ ...form, machine_id: e.target.value })}>
          <option value="">{!form.client_id ? "сначала выберите клиента" : ms.length ? "— не указана —" : "машин в парке нет"}</option>{ms.map((m) => <option key={m.id} value={m.id}>{m.title}</option>)}</select></label>
        <label className="f">Канал<select value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })}>
          {Object.entries(refs.channels).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label className="f">Вид<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
          {Object.entries(refs.categories).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label className="f">Договор<select value={form.contract_id} disabled={!form.client_id} onChange={(e) => setForm({ ...form, contract_id: e.target.value, contract_sla_code: "" })}>
          <option value="">{!form.client_id ? "сначала выберите клиента" : contracts.length ? "— не выбран —" : "действующих договоров нет"}</option>
          {contracts.map((c) => <option key={c.id} value={c.id}>{contractTitle(c)}</option>)}</select></label>
        {cur?.sla.length ? <label className="f">Срок реакции по договору<select value={form.contract_sla_code} onChange={(e) => setForm({ ...form, contract_sla_code: e.target.value })}>
          <option value="">— не задан —</option>{cur.sla.map((s) => <option key={s.code} value={s.code}>{s.title} · реакция {s.reaction_hours ?? "—"} ч, выезд {s.arrival_hours ?? "—"} ч</option>)}</select></label>
        : <label className="f">Срок реакции<select value={form.sla_code} onChange={(e) => setForm({ ...form, sla_code: e.target.value })}>
          <option value="">— не задан —</option>{refs.sla.filter((s) => s.is_active).map((s) => <option key={s.id} value={s.code}>{s.code} · {s.name}</option>)}</select></label>}
        <label className="f cs-wide">Что случилось *<textarea rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })}
          placeholder="Признаки неисправности, коды ошибок, моточасы, кто сообщил" /></label>
        <label className="row sv-down"><input type="checkbox" checked={form.machine_down} onChange={(e) => setForm({ ...form, machine_down: e.target.checked })} /> машина стоит</label>
      </div>
      <div className="row">
        <button className="btn primary" disabled={!form.client_id || !form.description.trim()} onClick={save}>Завести обращение</button>
        <button className="btn ghost" onClick={async () => { if (!dirty || await askConfirm("Закрыть форму? Введённое не сохранится.")) setForm(null); }}>отмена</button>
      </div>
    </div>);
}

/* ─────────────── справочники ─────────────── */

const KIND_TITLE: Record<string, string> = { work_types: "Виды работ и нормативы", permits: "Допуски исполнителей", sla: "Сроки реакции" };

function RefsTab({ me }: { me: Me }) {
  const [refs, setRefs] = useState<Refs | null>(null);
  const [kind, setKind] = useState<"work_types" | "permits" | "sla">("work_types");
  const [ed, setEd] = useState<Ref | null>(null);
  const [msg, setMsg] = useState("");
  const engOnly = me.roles.length > 0 && me.roles.every((r) => r.code === "engineer");
  const editor = can(me, "service_refs", 2) && !engOnly;
  const load = () => api.get<Refs>("/api/service/refs").then(setRefs).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, []);
  if (!refs) return msg ? <ErrorState hint={msg} onRetry={load} /> : <Loading />;
  const rows = refs[kind];
  const save = async (r: Ref, patch: Partial<Ref> = {}) => {
    const body = { ...r, ...patch };
    try { await api.put(`/api/service/refs/${kind}/${r.id}`, body); notifySaved(setMsg, patch.is_draft === false ? `«${r.name}» утверждено` : "Сохранено"); setEd(null); load(); }
    catch (e) { setMsg((e as Error).message); }
  };
  return (
    <div>
      {refs.drafts > 0 && <div className="alert warn">Черновик: {refs.drafts} записей ждут проверки руководителем сервиса. Нормативы и сроки — ориентир для обсуждения; пустое значение — «не задано», а не ноль.</div>}
      {msg && <div className="alert info" role="status">{msg}</div>}
      <div className="pc-groups" role="group" aria-label="Справочник">
        {(["work_types", "permits", "sla"] as const).map((k) => (
          <button key={k} type="button" className={kind === k ? "on" : ""} aria-pressed={kind === k} onClick={() => { setKind(k); setEd(null); }}>
            {KIND_TITLE[k]} · {refs[k].length}</button>))}
      </div>
      {ed && <RefEdit kind={kind} r={ed} refs={refs} onSave={(r) => save(r)} onCancel={() => setEd(null)} />}
      <table className="pc-table nv-cards sv-table">
        <thead><tr><th>Код</th><th>Название</th><th>{kind === "work_types" ? "Норматив · бригада · допуски" : kind === "permits" ? "Срок действия" : "Реакция · выезд · восстановление"}</th><th>Состояние</th><th /></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.id} className={r.is_active ? "" : "arch"}>
            <td className="pc-art">{r.code}</td>
            <td data-label="Название"><div className="pc-name">{r.name}</div>
              {kind === "work_types" && <div className="pc-sub">{refs.categories[r.category || ""] || r.category}{r.machine_kind ? ` · ${r.machine_kind}` : " · любая техника"} · пунктов чек-листа: {r.checklist?.length || 0}</div>}</td>
            <td data-label="Значения">{kind === "work_types" ? <>{hrs(r.norm_hours)} · {r.crew_size} чел.<div className="pc-sub pc-mono">{(r.permit_codes || []).join(", ") || "без допусков"}</div></>
              : kind === "permits" ? (r.valid_months ? `${r.valid_months} мес.` : "бессрочно")
              : <>{hrs(r.reaction_hours)} · {hrs(r.arrival_hours)} · {hrs(r.restore_hours)}<div className="pc-sub">{r.calendar === "business" ? "рабочие часы" : "круглосуточно"}</div></>}</td>
            <td data-label="Состояние">{r.is_draft ? <span className="badge warn">черновик</span> : <span className="badge ok">утверждено</span>}{!r.is_active && <span className="badge">не используется</span>}</td>
            <td>{editor && <div className="row sv-rowact">
              {r.is_draft && <button className="btn ghost" onClick={() => save(r, { is_draft: false })}>Утвердить</button>}
              <button className="btn ghost" onClick={() => setEd(r)}>изменить</button></div>}</td>
          </tr>))}</tbody>
      </table>
    </div>);
}

const numOrNull = (s: string) => (s.trim() === "" ? null : Number(s.replace(",", ".")));

function RefEdit({ kind, r, refs, onSave, onCancel }: { kind: string; r: Ref; refs: Refs; onSave: (r: Ref) => void; onCancel: () => void }) {
  const [f, setF] = useState({ ...r, _norm: r.norm_hours?.toString() ?? "", _months: r.valid_months?.toString() ?? "",
    _r: r.reaction_hours?.toString() ?? "", _a: r.arrival_hours?.toString() ?? "", _x: r.restore_hours?.toString() ?? "", _check: (r.checklist || []).join("\n") });
  const out = (): Ref => ({ ...r, name: f.name, comment: f.comment, is_active: f.is_active, category: f.category, machine_kind: f.machine_kind, crew_size: f.crew_size,
    permit_codes: f.permit_codes, calendar: f.calendar, norm_hours: numOrNull(f._norm), valid_months: numOrNull(f._months),
    reaction_hours: numOrNull(f._r), arrival_hours: numOrNull(f._a), restore_hours: numOrNull(f._x),
    checklist: f._check.split("\n").map((s) => s.trim()).filter(Boolean) });
  return (
    <div className="card sv-form">
      <h3>{r.code} · {r.is_draft ? "черновик" : "утверждено"}</h3>
      <div className="grid cols-3">
        <label className="f cs-wide">Название<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        {kind === "work_types" && <>
          <label className="f">Категория<select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
            {Object.entries(refs.categories).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
          <label className="f">Тип техники<input value={f.machine_kind} onChange={(e) => setF({ ...f, machine_kind: e.target.value })} placeholder="пусто — любая" /></label>
          <label className="f">Норматив, ч<input inputMode="decimal" value={f._norm} onChange={(e) => setF({ ...f, _norm: e.target.value })} placeholder="не задано" /></label>
          <label className="f">Бригада, чел.<input type="number" min={1} value={f.crew_size} onChange={(e) => setF({ ...f, crew_size: Number(e.target.value) || 1 })} /></label>
          <fieldset className="f cs-wide sv-permits"><legend>Нужные допуски</legend>
            {refs.permits.map((p) => <label key={p.code} className="row"><input type="checkbox" checked={(f.permit_codes || []).includes(p.code)}
              onChange={(e) => setF({ ...f, permit_codes: e.target.checked ? [...(f.permit_codes || []), p.code] : (f.permit_codes || []).filter((c) => c !== p.code) })} /> {p.code} · {p.name}</label>)}
          </fieldset>
          <label className="f cs-wide">Чек-лист — по пункту в строке<textarea rows={5} value={f._check} onChange={(e) => setF({ ...f, _check: e.target.value })} /></label>
        </>}
        {kind === "permits" && <label className="f">Срок действия, мес.<input inputMode="numeric" value={f._months} onChange={(e) => setF({ ...f, _months: e.target.value })} placeholder="бессрочно" /></label>}
        {kind === "sla" && <>
          <label className="f">Реакция, ч<input inputMode="decimal" value={f._r} onChange={(e) => setF({ ...f, _r: e.target.value })} placeholder="не задано" /></label>
          <label className="f">Выезд, ч<input inputMode="decimal" value={f._a} onChange={(e) => setF({ ...f, _a: e.target.value })} placeholder="не задано" /></label>
          <label className="f">Восстановление, ч<input inputMode="decimal" value={f._x} onChange={(e) => setF({ ...f, _x: e.target.value })} placeholder="не задано" /></label>
          <label className="f">Календарь<select value={f.calendar} onChange={(e) => setF({ ...f, calendar: e.target.value })}>
            <option value="24x7">круглосуточно</option><option value="business">рабочие часы</option></select></label>
        </>}
        <label className="f cs-wide">Комментарий<input value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} /></label>
        <label className="row"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> используется</label>
      </div>
      <div className="row"><button className="btn primary" disabled={!f.name.trim()} onClick={() => onSave(out())}>Сохранить</button>
        <button className="btn ghost" onClick={onCancel}>отмена</button></div>
    </div>);
}


function WorkRow({ w, can: canEdit, busy, onSave }: { w: Work; can: boolean; busy: boolean; onSave: (p: Record<string, unknown>) => void }) {
  const [h, setH] = useState(w.actual_hours?.toString() ?? "");
  useEffect(() => setH(w.actual_hours?.toString() ?? ""), [w.actual_hours]);
  const val = h.trim() === "" ? null : Number(h.replace(",", "."));
  const bad = val !== null && (!Number.isFinite(val) || val < 0);
  const over = val != null && w.norm_hours != null && val > w.norm_hours;
  return (
    <li className={w.done ? "done" : ""}>
      <label className="sv-work-main"><input type="checkbox" checked={w.done} disabled={busy || !canEdit} onChange={(e) => onSave({ done: e.target.checked })} />
        <span><b>{w.title}</b><div className="pc-sub">норматив {hrs(w.norm_hours)}{w.performer_name ? ` · ${w.performer_name}` : ""}{w.note ? ` · ${w.note}` : ""}</div></span></label>
      <label className="f sv-hours">Факт, ч<input inputMode="decimal" value={h} disabled={!canEdit} onChange={(e) => setH(e.target.value)}
        onBlur={() => { if (!bad && val !== w.actual_hours) onSave({ actual_hours: val }); }} aria-invalid={bad} /></label>
      {over && <span className="badge warn">выше норматива</span>}
    </li>);
}

function PhotoAdd({ busy, items, works, onUpload }: { busy: boolean; items: Item[]; works: Work[]; onUpload: (f: File, extra: Record<string, string>) => void }) {
  const [caption, setCaption] = useState("");
  const [link, setLink] = useState("");
  return (
    <div className="grid cols-3 sv-photo-add">
      <label className="f">Подпись<input value={caption} onChange={(e) => setCaption(e.target.value)} placeholder="Что на фото" /></label>
      <label className="f">К чему относится<select value={link} onChange={(e) => setLink(e.target.value)}>
        <option value="">к наряду</option>
        {items.map((i) => <option key={i.id} value={`c:${i.id}`}>чек-лист: {i.text.slice(0, 60)}</option>)}
        {works.map((w) => <option key={w.id} value={`w:${w.id}`}>работа: {w.title.slice(0, 60)}</option>)}</select></label>
      <label className={"btn sv-photo-btn" + (busy ? " disabled" : "")}>Сфотографировать или выбрать
        <input type="file" accept="image/jpeg,image/png,image/webp,image/heic" capture="environment" disabled={busy} onChange={(e) => {
          const f = e.target.files?.[0]; e.target.value = "";
          if (f) { onUpload(f, { caption, ...(link.startsWith("c:") ? { checklist_item_id: link.slice(2) } : link.startsWith("w:") ? { work_id: link.slice(2) } : {}) }); setCaption(""); }
        }} /></label>
    </div>);
}

/** Фото по защищённой ссылке API: те же заголовки входа, что у запросов (картинка без них не откроется). */
function AuthImg({ url, alt }: { url: string; alt: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let href = ""; let alive = true;
    const headers: Record<string, string> = {};
    const dev = getDevUser(); if (dev) headers["X-Dev-User"] = dev;
    fetch(url, { headers, credentials: "include" }).then((r) => (r.ok ? r.blob() : null)).then((b) => {
      if (b && alive) { href = URL.createObjectURL(b); setSrc(href); }
    }).catch(() => undefined);
    return () => { alive = false; if (href) URL.revokeObjectURL(href); };
  }, [url]);
  return src ? <a href={src} target="_blank" rel="noreferrer"><img src={src} alt={alt} className="sv-photo" /></a> : <div className="sv-photo st-loading" role="img" aria-label={alt} />;
}

/* ─────────────── план ─────────────── */

type PlanO = { id: string; number: string; status: string; status_title: string; client_name: string; engineer_id: string | null; start: string | null; end: string | null };
type Plan = { start: string; days: string[]; engineers: { id: string; name: string; orders: PlanO[] }[]; unassigned: PlanO[]; unplanned: PlanO[] };

const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const parseYmd = (s: string) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };

function PlanTab() {
  const [start, setStart] = useState(() => ymd(new Date()));
  const [p, setP] = useState<Plan | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api.get<Plan>(`/api/service/plan?start=${start}&days=14`).then(setP).catch((e) => setErr((e as Error).message)); }, [start]);
  if (err) return <ErrorState hint={err} />;
  if (!p) return <Loading />;
  const shift = (d: number) => { const x = parseYmd(start); x.setDate(x.getDate() + d); setStart(ymd(x)); };
  const wd = (d: string) => parseYmd(d).toLocaleDateString("ru-RU", { weekday: "short", day: "2-digit", month: "2-digit" });
  const weekend = (d: string) => [0, 6].includes(parseYmd(d).getDay());
  const cell = (orders: PlanO[], day: string) => orders.filter((o) => o.start && o.end && o.start <= day && day <= o.end);
  return (
    <div>
      <div className="row sv-plan-nav">
        <button className="btn ghost" onClick={() => shift(-7)}>← неделя</button>
        <label className="f">С даты<input type="date" value={start} onChange={(e) => e.target.value && setStart(e.target.value)} /></label>
        <button className="btn ghost" onClick={() => shift(7)}>неделя →</button>
      </div>
      <div className="sv-plan-wrap">
        <table className="sv-plan">
          <thead><tr><th>Исполнитель</th>{p.days.map((d) => <th key={d} className={weekend(d) ? "we" : ""}>{wd(d)}</th>)}</tr></thead>
          <tbody>{[...p.engineers, ...(p.unassigned.length ? [{ id: "", name: "Не назначены", orders: p.unassigned }] : [])].map((e) => (
            <tr key={e.id || "none"}><th scope="row">{e.name}</th>{p.days.map((d) => {
              const os = cell(e.orders, d);
              return <td key={d} className={(weekend(d) ? "we " : "") + (os.length > 1 ? "busy" : "")}>{os.map((o) => <Link key={o.id} to={`/service?o=${o.id}`} className={`sv-chip ${o.status}`}>{o.number}</Link>)}</td>;
            })}</tr>))}</tbody>
        </table>
      </div>
      {p.unplanned.length > 0 && <><h3>Без сроков · {p.unplanned.length}</h3>
        <ul className="sv-unplanned">{p.unplanned.map((o) => <li key={o.id}><Link to={`/service?o=${o.id}`}>{o.number}</Link> · {o.client_name} · <span className="badge">{o.status_title}</span></li>)}</ul></>}
    </div>);
}

/* ─────────────── допуски сотрудников ─────────────── */

type Permit = { id: string; user_id: string; user_name: string; permit_code: string; permit_name: string; number: string; issued_on: string | null; valid_until: string | null; state: string; comment: string };

function PermitsTab({ me, engOnly }: { me: Me; engOnly: boolean }) {
  const [data, setData] = useState<{ items: Permit[]; can_edit: boolean } | null>(null);
  const [engs, setEngs] = useState<Eng[]>([]);
  const [refs, setRefs] = useState<Ref[]>([]);
  const [f, setF] = useState<{ user_id: string; permit_code: string; number: string; issued_on: string; valid_until: string; comment: string } | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<{ items: Permit[]; can_edit: boolean }>("/api/service/permits").then(setData).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (can(me, "service_refs")) api.get<Refs>("/api/service/refs").then((r) => setRefs(r.permits)).catch(() => setRefs([]));
    if (!engOnly && can(me, "service_orders", 2)) api.get<Eng[]>("/api/service/engineers").then(setEngs).catch(() => setEngs([]));
  }, [me, engOnly]);
  if (!data) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const save = async () => {
    if (!f) return;
    try { await api.put("/api/service/permits", { ...f, issued_on: f.issued_on || null, valid_until: f.valid_until || null }); setF(null); setMsg("Допуск сохранён"); load(); }
    catch (e) { setMsg((e as Error).message); }
  };
  const del = async (p: Permit) => {
    if (!(await askConfirm(`Удалить допуск ${p.permit_code} у ${p.user_name}?`, { danger: true }))) return;
    try { await api.del(`/api/service/permits/${p.id}`); load(); } catch (e) { setMsg((e as Error).message); }
  };
  const bad = data.items.filter((p) => p.state !== "ok");
  return (
    <div>
      {bad.length > 0 && <div className="alert warn">Истекли или истекают в ближайшие 30 дней: {bad.length}. Без действующего допуска назначить на работы, где он нужен, можно только с причиной.</div>}
      {msg && <div className="alert info" role="status">{msg}</div>}
      {data.can_edit && !f && <div className="row"><button className="btn add primary" onClick={() => setF({ user_id: "", permit_code: "", number: "", issued_on: "", valid_until: "", comment: "" })}>Допуск</button></div>}
      {f && <div className="card sv-form">
        <h3>Допуск сотрудника</h3>
        <div className="grid cols-3">
          <label className="f">Сотрудник *<select value={f.user_id} onChange={(e) => setF({ ...f, user_id: e.target.value })}>
            <option value="">— выберите —</option>{engs.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
          <label className="f">Допуск *<select value={f.permit_code} onChange={(e) => setF({ ...f, permit_code: e.target.value })}>
            <option value="">— выберите —</option>{refs.filter((r) => r.is_active).map((r) => <option key={r.code} value={r.code}>{r.code} · {r.name}{r.valid_months ? ` · ${r.valid_months} мес.` : ""}</option>)}</select></label>
          <label className="f">Номер удостоверения<input value={f.number} onChange={(e) => setF({ ...f, number: e.target.value })} /></label>
          <label className="f">Выдан<input type="date" value={f.issued_on} onChange={(e) => setF({ ...f, issued_on: e.target.value })} /></label>
          <label className="f">Действует до<input type="date" value={f.valid_until} onChange={(e) => setF({ ...f, valid_until: e.target.value })} /></label>
          <label className="f">Комментарий<input value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} /></label>
        </div>
        <p className="muted">Срок не указан — считается от даты выдачи по справочнику; если и там не задан — бессрочно.</p>
        <div className="row"><button className="btn primary" disabled={!f.user_id || !f.permit_code} onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => setF(null)}>отмена</button></div>
      </div>}
      {data.items.length === 0 ? <Empty title="Допусков нет" hint={data.can_edit ? "Заведите допуски инженеров — система проверит их при назначении на работы." : "Допуски заводит руководитель сервиса."} /> : (
        <table className="pc-table nv-cards sv-table">
          <thead><tr><th>Сотрудник</th><th>Допуск</th><th>Удостоверение</th><th>Действует до</th><th /></tr></thead>
          <tbody>{data.items.map((p) => (
            <tr key={p.id}>
              <td className="pc-name">{p.user_name}</td>
              <td data-label="Допуск"><b>{p.permit_code}</b><div className="pc-sub">{p.permit_name}</div></td>
              <td data-label="Удостоверение">{p.number || <span className="muted">—</span>}{p.issued_on && <div className="pc-sub">выдан {fmtDate(p.issued_on)}</div>}</td>
              <td data-label="Действует до">{p.valid_until ? fmtDate(p.valid_until) : "бессрочно"} {p.state === "expired" ? <span className="badge bad">истёк</span> : p.state === "expiring" ? <span className="badge warn">истекает</span> : null}</td>
              <td>{data.can_edit && <div className="row sv-rowact">
                <button className="btn ghost" onClick={() => setF({ user_id: p.user_id, permit_code: p.permit_code, number: p.number, issued_on: p.issued_on || "", valid_until: p.valid_until || "", comment: p.comment })}>продлить</button>
                <button className="btn ghost" onClick={() => del(p)}>удалить</button></div>}</td>
            </tr>))}</tbody>
        </table>)}
    </div>);
}


/* D-196 (J-b): запчасти для машины наряда — по применимости, со статусом проверки, без цен */
type OPart = { id: string; article: string; name_ru: string; assembly: string; status: string; status_title: string; serial_check: boolean; serial_range: string; seen_on?: string[]; stock_total: number };
const APPL_TONE_S: Record<string, string> = { confirmed: "ok", probable: "info", unverified: "warn", replaced: "" };

function OrderParts({ orderId }: { orderId: string }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<OPart[] | null>(null);
  const [pg, setPg] = useState({ total: 0, offset: 0, limit: PARTS_PAGE });
  const load = (offset = 0) => api.get<PartsPage<OPart>>(`/api/service/orders/${orderId}/parts?limit=${PARTS_PAGE}&offset=${offset}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ""}`)
    .then((r) => { setRows(r.items); setPg({ total: r.total ?? r.items.length, offset: r.offset ?? 0, limit: r.limit ?? PARTS_PAGE }); }).catch(() => setRows([]));
  useEffect(() => { if (open) load(); }, [open, orderId]);   // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <h3>Запчасти для машины</h3>
      {!open ? <button className="btn ghost" onClick={() => setOpen(true)}>Показать применимые запчасти</button> : <>
        <form className="row sv-search" onSubmit={(e) => { e.preventDefault(); load(0); }}>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Артикул, название, узел" aria-label="Поиск запчасти" />
          <button className="btn ghost">Найти</button></form>
        {!rows ? <Loading /> : rows.length === 0 ? <p className="muted">По применимости ничего не найдено. Проверьте модель машины или добавьте применимость в каталоге.</p> : (
          <ul className="sv-parts">{rows.map((p) => (
            <li key={p.id}><div><b className="pc-mono">{p.article}</b> {p.name_ru}</div>
              <div className="pc-sub">{p.assembly || "узел не указан"} · доступно {p.stock_total}
                {p.serial_check && (p.seen_on?.length ? <> · <span className="sv-req">есть на зав. № {p.seen_on.join(", ")} — сверьте</span></>
                  : <> · <span className="sv-req">проверьте зав. № ({p.serial_range})</span></>)}</div>
              <span className={`badge ${APPL_TONE_S[p.status] || ""}`}>{p.status_title}</span></li>))}</ul>)}
        {rows && <PartsPager total={pg.total} offset={pg.offset} limit={pg.limit} onPage={load} />}
        <p className="muted sv-photo-note">«Не подтверждено» — связь заведена без проверки: сверьте номер перед заказом.</p>
      </>}
    </>);
}


/* ─────────────── I-3 (D-198): смета и документы ─────────────── */

const BILLING: Record<string, string> = { client: "За счёт клиента", warranty: "Гарантия", goodwill: "За счёт компании" };
type ELine = { kind: string; part_id: string | null; work_id: string | null; title: string; article: string; qty: number; unit: string; price: number | null;
  discount_pct: number; note: string; net?: number | null; catalog_price?: number | null; catalog_currency?: string };
type Est = { id: string; version: number; status: string; status_title: string; currency: string; vat_pct: number; hour_rate: number | null; note: string;
  reason: string; lines: ELine[]; totals: { net: number; vat: number; total: number; missing_prices: number }; sent_at: string | null; sent_channel: string;
  client_name: string; decision_basis: string; decided_at: string | null; decided_by_name: string; created_at: string };
const money = (v: number | null | undefined, c = "") => (v == null ? "—" : `${v.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${c ? ` ${c}` : ""}`);
const EST_TONE: Record<string, string> = { draft: "", sent: "info", approved: "ok", rejected: "bad", superseded: "" };

function EstimateBlock({ orderId, works }: { orderId: string; works: Work[] }) {
  const [d, setD] = useState<{ items: Est[]; channels: Record<string, string>; kinds: Record<string, string>; can_edit: boolean } | null>(null);
  const [ed, setEd] = useState<Est | null>(null);
  const [msg, setMsg] = useState<{ tone: string; text: string } | null>(null);
  const [parts, setParts] = useState<{ id: string; article: string; name_ru: string }[]>([]);
  const [pq, setPq] = useState("");
  const [kits, setKits] = useState<OKit[]>([]);
  useEffect(() => { api.get<{ items: OKit[] }>(`/api/service/orders/${orderId}/kits`).then((r) => setKits(r.items)).catch(() => setKits([])); }, [orderId]);
  const load = () => api.get<typeof d & object>(`/api/service/orders/${orderId}/estimates`).then((r) => { setD(r); setEd(r.items[0]?.status === "draft" ? structuredClone(r.items[0]) : null); }).catch(() => setD(null));
  useEffect(() => { load(); }, [orderId]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (pq.trim().length < 2) { setParts([]); return; }
    const t = setTimeout(() => api.get<{ parts: { id: string; article: string; name_ru: string }[] }>(`/api/catalog/search?q=${encodeURIComponent(pq.trim())}`).then((r) => setParts(r.parts)).catch(() => setParts([])), 300);
    return () => clearTimeout(t);
  }, [pq]);
  if (!d) return null;
  const run = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); setMsg({ tone: "ok", text: ok }); load(); } catch (e) { setMsg({ tone: "error", text: (e as Error).message }); } };
  const cur = d.items[0];
  const save = () => ed && run(() => api.put(`/api/service/estimates/${ed.id}`, { currency: ed.currency, vat_pct: ed.vat_pct, hour_rate: ed.hour_rate, note: ed.note,
    lines: ed.lines.map(({ net, catalog_price, catalog_currency, ...l }) => { void net; void catalog_price; void catalog_currency; return l; }) }), "Смета сохранена");
  const setLine = (i: number, p: Partial<ELine>) => ed && setEd({ ...ed, lines: ed.lines.map((l, j) => (j === i ? { ...l, ...p } : l)) });
  const net = (l: ELine) => (l.price == null ? null : Math.round(l.qty * l.price * (1 - (l.discount_pct || 0) / 100) * 100) / 100);
  const draftNet = ed ? ed.lines.reduce((a, l) => a + (net(l) || 0), 0) : 0;
  return (
    <div className="sv-est">
      <h3>Смета{cur && <span className="muted"> · версия {cur.version}</span>}</h3>
      {msg && <div className={`alert ${msg.tone === "ok" ? "info" : "error"}`} role="status">{msg.text}</div>}
      {!cur && (d.can_edit ? <button className="btn" onClick={() => run(() => api.post(`/api/service/orders/${orderId}/estimates`, {}), "Черновик сметы создан")}>
        Составить смету{works.length ? " (работы — из наряда)" : ""}</button> : <p className="muted">Сметы нет.</p>)}
      {cur && cur.status !== "draft" && <div className="sv-est-sum">
        <span className={`badge ${EST_TONE[cur.status] || ""}`}>{cur.status_title}</span> <b>{money(cur.totals.total, cur.currency)}</b> <span className="muted">с НДС {cur.vat_pct}%</span>
        {cur.client_name && <div className="pc-sub">{cur.status === "approved" ? "Согласовал" : "Отказал"}: {cur.client_name} · {cur.decision_basis} · {fmtDate(cur.decided_at)}</div>}
        <ul className="sv-est-lines">{cur.lines.map((l, i) => <li key={i}><span>{l.title}{l.article ? ` · ${l.article}` : ""}</span><span>{l.qty} {l.unit}</span><span>{money(l.net)}</span></li>)}</ul>
        {d.can_edit && cur.status === "sent" && <EstDecide onDecide={(b) => run(() => api.post(`/api/service/estimates/${cur.id}/decide`, b), b.decision === "approved" ? "Смета согласована" : "Отказ записан")} />}
        {d.can_edit && <button className="btn ghost" onClick={async () => {
          const reason = cur.status === "approved" ? await askPrompt("Смета согласована. Почему нужна новая версия?", "", { title: "Новая версия сметы" }) : "";
          if (cur.status === "approved" && !reason?.trim()) return;
          run(() => api.post(`/api/service/orders/${orderId}/estimates`, { reason: reason || "" }), "Создана новая версия");
        }}>Новая версия</button>}
      </div>}
      {ed && d.can_edit && <div className="sv-est-edit">
        <div className="grid cols-3">
          <label className="f">Валюта<select value={ed.currency} onChange={(e) => setEd({ ...ed, currency: e.target.value })}>{["RUB", "EUR", "USD", "CNY"].map((c) => <option key={c}>{c}</option>)}</select></label>
          <label className="f">НДС, %<input inputMode="decimal" value={ed.vat_pct} onChange={(e) => setEd({ ...ed, vat_pct: Number(e.target.value.replace(",", ".")) || 0 })} /></label>
          <label className="f">Нормо-час без НДС<input inputMode="decimal" value={ed.hour_rate ?? ""} placeholder="не задан" onChange={(e) => setEd({ ...ed, hour_rate: e.target.value.trim() === "" ? null : Number(e.target.value.replace(",", ".")) })} /></label>
        </div>
        <p className="pc-sub">В строке: количество · цена без НДС · скидка, % · сумма без НДС</p>
        <table className="sv-est-table">
          <thead><tr><th>Наименование</th><th>Кол-во</th><th>Цена без НДС</th><th>Скидка, %</th><th>Сумма</th><th /></tr></thead>
          <tbody>{ed.lines.map((l, i) => (
            <tr key={i}>
              <td><input value={l.title} aria-label="Наименование" onChange={(e) => setLine(i, { title: e.target.value })} />
                <div className="pc-sub">{d.kinds[l.kind]}{l.article ? ` · ${l.article}` : ""}{l.catalog_price != null ? ` · в каталоге ${money(l.catalog_price, l.catalog_currency)}` : ""}</div></td>
              <td><input inputMode="decimal" value={l.qty} aria-label="Количество" title="Количество" onChange={(e) => setLine(i, { qty: Number(e.target.value.replace(",", ".")) || 0 })} /> <span className="pc-sub">{l.unit}</span></td>
              <td><input inputMode="decimal" value={l.price ?? ""} placeholder="не задана" aria-label="Цена" aria-invalid={l.price == null}
                onChange={(e) => setLine(i, { price: e.target.value.trim() === "" ? null : Number(e.target.value.replace(",", ".")) })} />
                {l.kind === "work" && l.price == null && ed.hour_rate != null && <button className="btn ghost sv-mini" onClick={() => setLine(i, { price: ed.hour_rate })}>ставка</button>}
                {l.kind === "part" && l.price == null && l.catalog_price != null && l.catalog_currency === ed.currency && <button className="btn ghost sv-mini" onClick={() => setLine(i, { price: l.catalog_price! })}>из каталога</button>}</td>
              <td><input inputMode="decimal" value={l.discount_pct} aria-label="Скидка, %" title="Скидка, %" onChange={(e) => setLine(i, { discount_pct: Number(e.target.value.replace(",", ".")) || 0 })} /></td>
              <td className="num">{money(net(l))}</td>
              <td><button className="btn ghost" aria-label="Удалить строку" onClick={() => setEd({ ...ed, lines: ed.lines.filter((_, j) => j !== i) })}>✕</button></td>
            </tr>))}</tbody>
        </table>
        <div className="row sv-est-add">
          <input type="search" value={pq} onChange={(e) => setPq(e.target.value)} placeholder="Добавить запчасть: артикул или название" aria-label="Поиск запчасти" />
          <button className="btn ghost" onClick={() => setEd({ ...ed, lines: [...ed.lines, { kind: "other", part_id: null, work_id: null, title: "", article: "", qty: 1, unit: "шт", price: null, discount_pct: 0, note: "" }] })}>+ прочее</button>
          <button className="btn ghost" onClick={() => run(async () => { await save(); await api.post(`/api/service/estimates/${ed.id}/fill-works`, {}); }, "Работы наряда добавлены")}>+ работы из наряда</button>
          {kits.length > 0 && <select className="sv-send" value="" aria-label="Запчасти комплекта ТО в смету" onChange={(e) => { const id = e.target.value; if (id) run(async () => { await save(); await api.post(`/api/service/estimates/${ed.id}/add-kit`, { kit_id: id }); }, "Запчасти комплекта добавлены"); }}>
            <option value="">+ запчасти комплекта ТО…</option>{kits.map((k) => <option key={k.id} value={k.id}>{k.name} · {k.lines.length} поз.</option>)}</select>}
        </div>
        {parts.length > 0 && <ul className="sv-est-found">{parts.slice(0, 8).map((p) => <li key={p.id}><button className="btn ghost" onClick={() => {
          setEd({ ...ed, lines: [...ed.lines, { kind: "part", part_id: p.id, work_id: null, title: p.name_ru, article: p.article, qty: 1, unit: "шт", price: null, discount_pct: 0, note: "" }] }); setPq("");
        }}>{p.article} · {p.name_ru}</button></li>)}</ul>}
        <div className="sv-est-sum">Без НДС: <b>{money(draftNet, ed.currency)}</b> · НДС {ed.vat_pct}%: {money(Math.round(draftNet * ed.vat_pct) / 100)} · С НДС: <b>{money(Math.round(draftNet * (100 + ed.vat_pct)) / 100, ed.currency)}</b>
          {ed.lines.some((l) => l.price == null) && <span className="sv-req"> · не у всех строк есть цена</span>}</div>
        <div className="row">
          <button className="btn" onClick={save}>Сохранить черновик</button>
          <select className="sv-send" defaultValue="" aria-label="Отправить клиенту" disabled={ed.lines.some((l) => l.price == null) || !ed.lines.length}
            onChange={(e) => { const ch = e.target.value; e.target.value = ""; if (ch) run(async () => { await save(); await api.post(`/api/service/estimates/${ed.id}/send`, { channel: ch }); }, "Смета отправлена, документ сформирован"); }}>
            <option value="">Отправить клиенту…</option>{Object.entries(d.channels).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
        </div>
        {cur.version > 1 && cur.reason && <p className="muted">Причина новой версии: {cur.reason}</p>}
      </div>}
      {d.items.length > 1 && <details className="sv-est-hist"><summary>Прежние версии · {d.items.length - 1}</summary>
        <ul>{d.items.slice(1).map((e) => <li key={e.id}>Версия {e.version} · <span className={`badge ${EST_TONE[e.status] || ""}`}>{e.status_title}</span> · {money(e.totals.total, e.currency)}{e.client_name ? ` · ${e.client_name}` : ""}</li>)}</ul></details>}
    </div>);
}

function EstDecide({ onDecide }: { onDecide: (b: { decision: string; client_name: string; basis: string }) => void }) {
  const [f, setF] = useState({ client_name: "", basis: "" });
  return (
    <div className="grid cols-3 sv-decide">
      <label className="f">Кто у клиента<input value={f.client_name} onChange={(e) => setF({ ...f, client_name: e.target.value })} placeholder="ФИО, должность" /></label>
      <label className="f">Основание<input value={f.basis} onChange={(e) => setF({ ...f, basis: e.target.value })} placeholder="письмо от …, подпись на смете" /></label>
      <div className="row">
        <button className="btn primary" disabled={!f.client_name.trim() || !f.basis.trim()} onClick={() => onDecide({ decision: "approved", ...f })}>Согласовал</button>
        <button className="btn ghost" disabled={!f.client_name.trim() || !f.basis.trim()} onClick={() => onDecide({ decision: "rejected", ...f })}>Отказал</button></div>
    </div>);
}

type SDoc = { id: string; kind: string; kind_title: string; number: string; filename: string; created_at: string; created_by_name: string; legal_checked: boolean; url: string };

function DocumentsBlock({ orderId, status }: { orderId: string; status: string }) {
  const [d, setD] = useState<{ items: SDoc[]; can_make: boolean } | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<{ items: SDoc[]; can_make: boolean }>(`/api/service/orders/${orderId}/documents`).then(setD).catch(() => setD(null));
  useEffect(() => { load(); }, [orderId, status]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!d) return null;
  const make = async (kind: string) => { try { await api.post(`/api/service/orders/${orderId}/documents`, { kind }); setMsg(""); load(); } catch (e) { setMsg((e as Error).message); } };
  return (
    <>
      <h3>Документы</h3>
      {msg && <div className="alert error">{msg}</div>}
      {d.items.length === 0 ? <p className="muted">Документов пока нет.</p> : <ul className="sv-docs">{d.items.map((x) => (
        <li key={x.id}><button className="btn ghost" onClick={() => api.download(x.url, x.filename).catch((e) => setMsg((e as Error).message))}>{x.kind_title} № {x.number}</button>
          <span className="pc-sub"> {fmtDate(x.created_at)} · {x.created_by_name}{!x.legal_checked && " · черновик, не проверен юристом"}</span></li>))}</ul>}
      {d.can_make && <div className="row">
        <button className="btn ghost" onClick={() => make("defect_list")}>Сформировать дефектную ведомость</button>
        {["ready_to_close", "closed"].includes(status) && <button className="btn ghost" onClick={() => make("act")}>Сформировать акт</button>}
      </div>}
    </>);
}


/* D-201 (J-e): комплекты ТО для машины наряда — работы одной кнопкой (событиями work_add), запчасти — в смету */
type OKit = { id: string; name: string; interval_hours: number; serial_range: string; works: { work_type_id: string; title: string; norm_hours: number | null }[];
  lines: { article: string; name: string; qty: number; assembly?: string }[] };

function OrderKits({ orderId, works, busy, onAddWork }: { orderId: string; works: Work[]; busy: boolean; onAddWork: (workTypeId: string) => Promise<void> }) {
  const [kits, setKits] = useState<OKit[] | null>(null);
  useEffect(() => { api.get<{ items: OKit[] }>(`/api/service/orders/${orderId}/kits`).then((r) => setKits(r.items)).catch(() => setKits([])); }, [orderId]);
  if (!kits || kits.length === 0) return null;
  const haveTitles = new Set(works.map((w) => w.title));
  return (
    <div className="sv-kits">
      <h3>Комплекты ТО для машины</h3>
      <ul>{kits.map((k) => {
        const missing = k.works.filter((w) => !haveTitles.has(w.title));
        return (
          <li key={k.id}><b>{k.name}</b> <span className="pc-sub">каждые {k.interval_hours} м·ч{k.serial_range ? ` · зав. № ${k.serial_range}` : ""}</span>
            <div className="pc-sub">Работы: {k.works.map((w) => w.title).join(", ") || "не заданы"} · запчастей: {k.lines.length}</div>
            {missing.length > 0 && <button className="btn ghost sv-mini" disabled={busy} onClick={async () => { for (const w of missing) await onAddWork(w.work_type_id); }}>
              Добавить работы комплекта ({missing.length})</button>}
          </li>);
      })}</ul>
    </div>);
}
