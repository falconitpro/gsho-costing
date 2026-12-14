import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { can, type Me } from "../types";
import MachineArt, { machineKind } from "./MachineArt";
import { DOC_KINDS, LANGS } from "./PositionExtras";
import { askConfirm } from "./Dialogs";
import { PARTS_PAGE, PartsPager, type PartsPage } from "./PartsPager";

// Парк машин клиентов: машины из сделок ГШО и других производителей, наработка, ТО-комплекты, напоминания и заявка на комплект (ТЗ запчастей, раздел 9).

type Next = { to_hours: number; due_on: string | null; kits: { id: string; name: string; interval_hours: number }[] };
type Forecast = { per_day: number | null; hours_now: number | null; last_reading: { on: string; hours: number } | null; next: Next | null };
type Kit = { id: string; name: string; interval_hours: number; source: string; active: boolean; lines: { part_id: string | null; article: string; name: string; qty: number }[] };
type Machine = { id: string; deal_id: string | null; client_id: string; client_name: string; deal_number: string; equipment_model_id: string | null; other_model_id: string | null;
  manufacturer: string; model: string; serial: string; commissioned_on: string | null; site: string; hours_per_day: number | null; comment: string; active: boolean;
  site_id?: string | null; site_name?: string; origin?: string; origin_title?: string; warranty_until?: string | null;
  parties?: Party[]; client_roles?: string[]; client_is_main?: boolean;
  forecast: Forecast; readings?: { id: string; on: string; hours: number; comment: string }[]; kits?: Kit[];
  requests?: { id: string; number: string; created_at: string }[] };
type Reminder = { id: string; machine_id: string; to_hours: number; due_on: string | null; manager_name: string; machine: Machine };
type Models = { gsho: { id: string; title: string; machine_type?: string }[]; other: { id: string; title: string; manufacturer: string; model: string }[] };
type Ref = { id: string; name: string };

const EMPTY = { client_id: "", equipment_model_id: "", other_manufacturer: "", other_model: "", serial: "", commissioned_on: "", site: "", hours_per_day: "", comment: "",
  site_id: "", origin: "unknown", warranty_until: "" };
// D-182: происхождение машины и площадка из справочника — только в новом виде
const ORIGINS: [string, string][] = [["unknown", "Не указано"], ["berghaus", "Поставка BERGHAUS"], ["third_party", "Чужая поставка"], ["rental", "Аренда"], ["other", "Другое"]];
type SiteRef = { id: string; name: string; site_type_title: string };
// D-186 (K-3): стороны по машине — собственник, лизингодатель, эксплуатант; главная — на неё сервис и счета
type Party = { id: string; client_id: string; client_name: string; role: string; role_title: string; valid_from: string | null; valid_to: string | null;
  is_primary: boolean; active: boolean; comment: string };
const PARTY_ROLES: [string, string][] = [["owner", "Собственник"], ["lessor", "Лизингодатель"], ["operator", "Эксплуатант"], ["other", "Другое"]];

export default function PartsFleet({ me, fixedClient }: { me: Me; fixedClient?: string }) {
  const edit = can(me, "client_fleet", 2);   // D-257: по группе доступа (вносят также инженер, офис-менеджер, логист)
  const [list, setList] = useState<Machine[]>([]);
  const [rem, setRem] = useState<Reminder[]>([]);
  const [clients, setClients] = useState<Ref[]>([]);
  const [models, setModels] = useState<Models>({ gsho: [], other: [] });
  const [q, setQ] = useState("");
  const [clientId, setClientId] = useState(fixedClient || "");
  useEffect(() => { if (fixedClient) setClientId(fixedClient); }, [fixedClient]);
  const [soon, setSoon] = useState(false);
  const [cur, setCur] = useState<Machine | null>(null);
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [msg, setMsg] = useState("");
  const gshoType: Record<string, string> = Object.fromEntries(models.gsho.map((x) => [x.id, x.machine_type || ""]));   // D-223: силуэт по типу модели ГШО
  const [sites, setSites] = useState<SiteRef[] | null>(null);   // null — справочник недоступен: остаётся текстовое поле
  useEffect(() => {
    if (!form?.client_id) { setSites(null); return; }
    api.get<{ items: SiteRef[] }>(`/api/clients/sites?client_id=${form.client_id}`).then((r) => setSites(r.items)).catch(() => setSites(null));
  }, [form?.client_id]);
  const load = () => {
    api.get<Machine[]>(`/api/parts/fleet/machines?client_id=${clientId}&q=${encodeURIComponent(q)}${soon ? "&due_days=30" : ""}`).then(setList).catch((e) => setMsg((e as Error).message));
    api.get<Reminder[]>("/api/parts/fleet/reminders").then((rs) => setRem(fixedClient ? rs.filter((r) => r.machine.client_id === fixedClient) : rs)).catch(() => setRem([]));
  };
  useEffect(() => { api.get<Ref[]>("/api/refs/clients").then(setClients).catch(() => setClients([])); api.get<Models>("/api/parts/fleet/models").then(setModels).catch(() => undefined); }, []);
  useEffect(() => { const t = setTimeout(load, 300); return () => clearTimeout(t); }, [q, clientId, soon]);
  const open = (id: string) => api.get<Machine>(`/api/parts/fleet/machines/${id}`).then((m) => { setCur(m); setForm(null); });
  async function act<T>(fn: () => Promise<T>, ok = "") {
    try { const r = await fn(); if (r && (r as unknown as Machine).forecast) setCur(r as unknown as Machine); if (ok) setMsg(ok); load(); return r; }
    catch (e) { setMsg((e as Error).message); return undefined; }
  }
  async function kitRequest(m: Machine, reminderId?: string) {
    const r = await act(() => api.post<{ number: string }>(`/api/parts/fleet/machines/${m.id}/kit-request`, { reminder_id: reminderId || null }));
    if (r) setMsg(`Создана заявка ${r.number} на ТО-комплект — она в разделе «Сделки» (тип «Запчасти»): проверьте строки и сформируйте КП`);
  }
  function save() {
    if (!form) return;
    const { site_id, origin, warranty_until, ...rest } = form;
    const body = { ...rest, equipment_model_id: form.equipment_model_id || null, commissioned_on: form.commissioned_on || null,
      hours_per_day: form.hours_per_day ? Number(form.hours_per_day.replace(",", ".")) : null, active: true,
      // прежний вид присылает только текст «Место работы», как раньше
      ...({ origin, warranty_until: warranty_until || null, ...(sites ? { site_id: site_id || null } : {}) }) };
    act(() => (editingId ? api.put<Machine>(`/api/parts/fleet/machines/${editingId}`, body) : api.post<Machine>("/api/parts/fleet/machines", body)), "Сохранено")
      .then((m) => { if (m) setForm(null); });
  }
  const [editingId, setEditingId] = useState<string | null>(null);
  const startEdit = (m: Machine) => { const f = { ...EMPTY, client_id: m.client_id, equipment_model_id: m.equipment_model_id || "", other_manufacturer: m.other_model_id ? m.manufacturer : "",
    other_model: m.other_model_id ? m.model : "", serial: m.serial, commissioned_on: m.commissioned_on || "", site: m.site, hours_per_day: m.hours_per_day != null ? String(m.hours_per_day) : "", comment: m.comment,
    site_id: m.site_id || "", origin: m.origin || "unknown", warranty_until: m.warranty_until || "" };
    setEditingId(m.id); setForm(f); };

  return (
    <>
      {msg && <div className="alert info">{msg}</div>}
      {rem.length > 0 && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>Скоро ТО — предложите комплект</h2>
          <table>
            <thead><tr><th>Клиент</th><th>Машина</th><th>ТО, м·ч</th><th>Примерно</th><th>Менеджер</th><th></th></tr></thead>
            <tbody>{rem.map((r) => (
              <tr key={r.id}><td>{r.machine.client_name}</td><td><a href="#" onClick={(e) => { e.preventDefault(); open(r.machine_id); }}>{r.machine.manufacturer} {r.machine.model}</a>{r.machine.serial && <span className="muted"> · {r.machine.serial}</span>}</td>
                <td>{r.to_hours}</td><td>{fmtDate(r.due_on)}</td><td>{r.manager_name || "—"}</td>
                <td>{edit && <><button className="btn" onClick={() => kitRequest(r.machine, r.id)}>Заявка на комплект</button>
                  <button className="btn ghost" onClick={() => act(() => api.post(`/api/parts/fleet/reminders/${r.id}/dismiss`), "Напоминание снято")}>не нужно</button></>}</td></tr>))}</tbody>
          </table>
        </div>)}
      <div className="card">
        <div className="row" style={{ flexWrap: "wrap" }}>
          <input placeholder="клиент, модель, зав. №, место" value={q} onChange={(e) => setQ(e.target.value)} />
          {!fixedClient && <select aria-label="Клиент" value={clientId} onChange={(e) => setClientId(e.target.value)}><option value="">все клиенты</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>}
          <label className="row"><input type="checkbox" checked={soon} onChange={(e) => setSoon(e.target.checked)} /> ТО в ближайшие 30 дней</label>
          {edit && <><button className="btn add" style={{ marginLeft: "auto" }} onClick={() => { setCur(null); setEditingId(null); setForm({ ...EMPTY, client_id: clientId }); }}>Машина</button>
            <button className="btn ghost" onClick={() => act(() => api.post<{ created: number }>("/api/parts/fleet/sync-deals"), "").then((r) => r && setMsg(`Из закрытых сделок ГШО добавлено машин: ${r.created}`))}>из сделок ГШО</button></>}
        </div>
        <table style={{ marginTop: 8 }}>
          <thead><tr><th>Клиент</th><th>Машина</th><th>Зав. №</th><th>Место</th><th className="num">Наработка, м·ч</th><th className="num">м·ч/день</th><th>Следующее ТО</th></tr></thead>
          <tbody>{list.map((m) => (
            <tr key={m.id} style={{ cursor: "pointer", background: cur?.id === m.id ? "var(--accent-soft)" : undefined }} onClick={() => open(m.id)}>
              <td>{m.client_name}{fixedClient && m.client_roles && m.client_roles.length > 0 && !m.client_is_main && <div className="muted cs-note">{m.client_roles.join(", ").toLowerCase()} · главный — {m.client_name}</div>}</td>{(() => { const mt = gshoType[m.equipment_model_id || ""]; const name = <>{m.manufacturer} {m.model}{m.deal_number && <div className="muted" style={{ fontSize: 11 }}>сделка {m.deal_number}</div>}</>;
                return <td>{machineKind(mt) ? <div className="fleet-model"><MachineArt type={mt} width={56} /><div>{name}</div></div> : name}</td>; })()}
              <td>{m.serial || <span className="muted">—</span>}</td><td>{m.site_name ?? m.site}</td><td className="num">{m.forecast.hours_now ?? "—"}</td><td className="num">{m.forecast.per_day ?? "—"}</td>
              <td>{m.forecast.next ? `${m.forecast.next.to_hours} м·ч${m.forecast.next.due_on ? ` ≈ ${fmtDate(m.forecast.next.due_on)}` : ""}` : <span className="muted">—</span>}</td></tr>))}
            {list.length === 0 && <tr><td colSpan={7} className="muted">Машин нет</td></tr>}</tbody>
        </table>
      </div>

      {form && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>{editingId ? "Машина клиента" : "Новая машина клиента"}</h2>
          <div className="grid cols-3">
            <label className="f">Клиент *<select value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })}><option value="">— выберите —</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
            <label className="f">Модель из каталога ГШО<select value={form.equipment_model_id} onChange={(e) => setForm({ ...form, equipment_model_id: e.target.value })}>
              <option value="">— другой производитель —</option>{models.gsho.map((m) => <option key={m.id} value={m.id}>{m.title}</option>)}</select></label>
            {!form.equipment_model_id && <>
              <label className="f">Производитель<input list="fleet-man" value={form.other_manufacturer} onChange={(e) => setForm({ ...form, other_manufacturer: e.target.value })} placeholder="Caterpillar, Sandvik…" />
                <datalist id="fleet-man">{[...new Set(models.other.map((o) => o.manufacturer))].map((x) => <option key={x} value={x} />)}</datalist></label>
              <label className="f">Модель<input list="fleet-model" value={form.other_model} onChange={(e) => setForm({ ...form, other_model: e.target.value })} />
                <datalist id="fleet-model">{models.other.filter((o) => !form.other_manufacturer || o.manufacturer === form.other_manufacturer).map((o) => <option key={o.id} value={o.model} />)}</datalist></label></>}
            <label className="f">Заводской №<input value={form.serial} onChange={(e) => setForm({ ...form, serial: e.target.value })} /></label>
            <label className="f">Дата ввода<input type="date" value={form.commissioned_on} onChange={(e) => setForm({ ...form, commissioned_on: e.target.value })} /></label>
            {sites ? <>
              <label className="f">Площадка<select value={form.site_id} onChange={(e) => setForm({ ...form, site_id: e.target.value })}>
                <option value="">— не выбрана —</option>{sites.map((x) => <option key={x.id} value={x.id}>{x.name} · {x.site_type_title}</option>)}</select>
                {sites.length === 0 && <span className="muted cs-note">у клиента нет площадок — добавьте в карточке клиента</span>}</label>
              {!form.site_id && <label className="f">Место работы (текстом)<input value={form.site} onChange={(e) => setForm({ ...form, site: e.target.value })} /></label>}</>
              : <label className="f">Место работы<input value={form.site} onChange={(e) => setForm({ ...form, site: e.target.value })} /></label>}
            {<>
              <label className="f">Происхождение<select value={form.origin} onChange={(e) => setForm({ ...form, origin: e.target.value })}>{ORIGINS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
              <label className="f">Гарантия до<input type="date" value={form.warranty_until} onChange={(e) => setForm({ ...form, warranty_until: e.target.value })} /></label></>}
            <label className="f">м·ч в день (если замеров мало)<input inputMode="decimal" value={form.hours_per_day} onChange={(e) => setForm({ ...form, hours_per_day: e.target.value })} /></label>
            <label className="f">Комментарий<input value={form.comment} onChange={(e) => setForm({ ...form, comment: e.target.value })} /></label>
          </div>
          <div className="row" style={{ marginTop: 8 }}><button className="btn" disabled={!form.client_id || (!form.equipment_model_id && !(form.other_manufacturer && form.other_model))} onClick={save}>Сохранить</button>
            <button className="btn ghost" onClick={() => setForm(null)}>отмена</button></div>
        </div>)}

      {cur && !form && <MachineCard m={cur} edit={edit} act={act} clients={clients} onEdit={() => startEdit(cur)} onKit={() => kitRequest(cur)} />}
    </>
  );
}

const APPL_TITLE: Record<string, string> = { confirmed: "подтверждено", replaced: "заменена", probable: "вероятно", unverified: "не подтверждено" };

function MachineCard({ m, edit, act, clients, onEdit, onKit }: { m: Machine; edit: boolean; act: <T>(fn: () => Promise<T>, ok?: string) => Promise<T | undefined>;
  clients?: Ref[]; onEdit: () => void; onKit: () => void }) {
  const [hrs, setHrs] = useState({ on: new Date().toISOString().slice(0, 10), hours: "", comment: "" });
  const [kit, setKit] = useState<{ id?: string; name: string; interval_hours: string; text: string } | null>(null);
  const [parts, setParts] = useState<PartsPage<{ id: string; article: string; name_ru: string; assembly: string; stock_total: number; status: string; status_title: string; seen_on?: string[] }> | null>(null);
  const [pq, setPq] = useState("");
  const loadParts = (offset = 0) => api.get<NonNullable<typeof parts>>(`/api/parts/fleet/machines/${m.id}/parts?limit=${PARTS_PAGE}&offset=${offset}${pq.trim() ? `&q=${encodeURIComponent(pq.trim())}` : ""}`).then(setParts);
  const fc = m.forecast;
  const saveKit = () => {
    if (!kit) return;
    const lines = kit.text.split("\n").map((s) => s.split(/\t|;/)).filter((x) => x[0]?.trim()).map((x) => ({ article: x[0].trim(), qty: Number((x[1] || "1").replace(",", ".")) || 1 }));
    const body = { name: kit.name, interval_hours: Number(kit.interval_hours), lines, equipment_model_id: m.equipment_model_id, other_model_id: m.equipment_model_id ? null : m.other_model_id, active: true };
    act(() => (kit.id ? api.put(`/api/parts/fleet/kits/${kit.id}`, body) : api.post("/api/parts/fleet/kits", body)), "Комплект сохранён")
      .then(() => { setKit(null); act(() => api.get<Machine>(`/api/parts/fleet/machines/${m.id}`)); });
  };
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>{m.manufacturer} {m.model}{m.serial && ` · зав. № ${m.serial}`}</h2>{edit && <button className="btn ghost" onClick={onEdit}>изменить</button>}</div>
      <p className="muted" style={{ marginTop: 4 }}>{[m.client_name, m.site_name ?? m.site, m.deal_number && `сделка ${m.deal_number}`, m.commissioned_on && `ввод ${fmtDate(m.commissioned_on)}`,
        m.origin && m.origin !== "unknown" && m.origin_title, m.warranty_until && `гарантия до ${fmtDate(m.warranty_until)}`].filter(Boolean).join(" · ")}{m.comment && ` · ${m.comment}`}</p>
      <div className="grid cols-3">
        <div>Наработка сейчас: <b>{fc.hours_now != null ? `≈ ${fc.hours_now} м·ч` : "нет замеров"}</b>{fc.last_reading && <div className="muted" style={{ fontSize: 12 }}>замер {fc.last_reading.hours} м·ч на {fmtDate(fc.last_reading.on)}</div>}</div>
        <div>В среднем: <b>{fc.per_day != null ? `${fc.per_day} м·ч/день` : "—"}</b></div>
        <div>Следующее ТО: <b>{fc.next ? `${fc.next.to_hours} м·ч` : "—"}</b>{fc.next && <div className="muted" style={{ fontSize: 12 }}>{fc.next.kits.map((k) => k.name).join(" + ")}{fc.next.due_on && ` · ≈ ${fmtDate(fc.next.due_on)}`}</div>}</div>
      </div>
      {edit && fc.next && <button className="btn" style={{ marginTop: 6 }} onClick={onKit}>Заявка на ТО-комплект</button>}

      {m.parties && <Parties m={m} edit={edit} act={act} clients={clients || []} />}
      <h3>Наработка</h3>
      {edit && <div className="row" style={{ flexWrap: "wrap" }}>
        <input type="date" value={hrs.on} onChange={(e) => setHrs({ ...hrs, on: e.target.value })} />
        <input inputMode="decimal" placeholder="моточасы" style={{ width: 100 }} value={hrs.hours} onChange={(e) => setHrs({ ...hrs, hours: e.target.value })} />
        <input placeholder="откуда (со слов клиента, сервис…)" value={hrs.comment} onChange={(e) => setHrs({ ...hrs, comment: e.target.value })} />
        <button className="btn add" disabled={!hrs.hours} onClick={() => act(() => api.post(`/api/parts/fleet/machines/${m.id}/hours`, { ...hrs, hours: Number(hrs.hours.replace(",", ".")) }), "Замер добавлен")
          .then(() => setHrs({ ...hrs, hours: "", comment: "" }))}>Замер</button></div>}
      {(m.readings || []).length > 0 && <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>{(m.readings || []).slice(0, 8).map((r) => `${fmtDate(r.on)} — ${r.hours} м·ч${r.comment ? ` (${r.comment})` : ""}`).join(" · ")}</div>}

      <h3>ТО-комплекты модели</h3>
      {(m.kits || []).length === 0 && <div className="muted">Комплектов нет{m.deal_number ? " — их можно взять из «ЗИП на ТО» расчёта сервиса сделки" : ""}.</div>}
      {(m.kits || []).map((k) => (
        <div key={k.id} style={{ marginBottom: 4 }}><b>{k.name}</b> · каждые {k.interval_hours} м·ч{k.source === "deal_zip" && <span className="muted"> · из ЗИП сделки</span>}
          <span className="muted" style={{ fontSize: 12 }}> — {k.lines.map((l) => `${l.article}${l.part_id ? "" : " (нет в каталоге)"} × ${l.qty}`).join(", ")}</span>
          {edit && <a href="#" style={{ marginLeft: 6, fontSize: 12 }} onClick={(e) => { e.preventDefault(); setKit({ id: k.id, name: k.name, interval_hours: String(k.interval_hours), text: k.lines.map((l) => `${l.article}\t${l.qty}`).join("\n") }); }}>изменить</a>}</div>))}
      {edit && !kit && <div className="row"><button className="btn ghost" onClick={() => setKit({ name: "", interval_hours: "", text: "" })}>+ комплект</button>
        {m.deal_id && <button className="btn ghost" onClick={() => act(() => api.post(`/api/parts/fleet/kits/from-deal/${m.deal_id}`), "Комплекты взяты из «ЗИП на ТО» сделки").then(() => act(() => api.get<Machine>(`/api/parts/fleet/machines/${m.id}`)))}>из ЗИП сделки</button>}</div>}
      {kit && (
        <div style={{ border: "1px solid var(--line)", padding: 8, borderRadius: 6 }}>
          <div className="row"><input placeholder="название (ТО-500)" value={kit.name} onChange={(e) => setKit({ ...kit, name: e.target.value })} />
            <input inputMode="decimal" placeholder="каждые, м·ч" style={{ width: 110 }} value={kit.interval_hours} onChange={(e) => setKit({ ...kit, interval_hours: e.target.value })} /></div>
          <textarea rows={5} style={{ width: "100%", marginTop: 4 }} placeholder={"артикул <Tab> количество — по строке на позицию"} value={kit.text} onChange={(e) => setKit({ ...kit, text: e.target.value })} />
          <div className="row"><button className="btn" disabled={!kit.name || !Number(kit.interval_hours)} onClick={saveKit}>Сохранить комплект</button><button className="btn ghost" onClick={() => setKit(null)}>отмена</button></div>
        </div>)}

      <MachineDocs id={m.id} serial={m.serial} edit={edit} />

      <h3>Запчасти для этой машины</h3>
      {parts === null ? <button className="btn ghost" onClick={() => loadParts(0)}>показать применимые</button> : <>
        <form className="row" onSubmit={(e) => { e.preventDefault(); loadParts(0); }}>
          <input type="search" value={pq} onChange={(e) => setPq(e.target.value)} placeholder="Артикул, название, узел" aria-label="Поиск запчасти для машины" />
          <button className="btn ghost">Найти</button>
          <span className="muted">Найдено: {parts.total}{parts.by_status && Object.keys(parts.by_status).length > 1 ? ` (${Object.entries(parts.by_status).map(([k, v]) => `${APPL_TITLE[k] || k} — ${v}`).join(", ")})` : ""}</span></form>
        {parts.items.length === 0 ? <div className="muted">В каталоге нет запчастей с применимостью к этой модели — её задают в карточке запчасти.</div>
        : <table><thead><tr><th>Узел</th><th>Артикул</th><th>Наименование</th><th>Применимость</th><th className="num">Свободно</th></tr></thead>
          <tbody>{parts.items.map((p) => <tr key={p.id}><td>{p.assembly}</td><td>{p.article}</td><td>{p.name_ru}</td>
            <td>{p.status_title}{p.seen_on?.length ? <span className="muted"> — есть на зав. № {p.seen_on.join(", ")}, сверьте</span> : null}</td>
            <td className="num">{p.stock_total}</td></tr>)}</tbody></table>}
        <PartsPager total={parts.total} offset={parts.offset} limit={parts.limit} onPage={loadParts} /></>}
      {(m.requests || []).length > 0 && <p className="muted" style={{ marginTop: 8 }}>Заявки по машине: {(m.requests || []).map((r) => `${r.number} (${fmtDate(r.created_at)})`).join(", ")}</p>}
    </div>
  );
}

type MDoc = { id?: string; name: string; kind: string; kind_title: string; title: string; at: string | null; url: string; round_no?: number; language?: string; version?: string;
  serial?: string; by?: string; serial_from?: string; serial_to?: string; check_serial?: boolean };
type MDocs = { machine_documents: MDoc[]; documents: MDoc[]; media: MDoc[]; model_documents: MDoc[]; has_parts_catalog: boolean };
/** Документы машины (D-242): свои документы по заводскому номеру (каталог запчастей, паспорт…), из приёмки и документы позиции сделки
 *  с явно указанным номером этой машины (D-269: документы модели на машины не распространяются). */
export function MachineDocs({ id, serial, edit }: { id: string; serial: string; edit: boolean }) {
  const [d, setD] = useState<MDocs | null>(null);
  const [err, setErr] = useState("");
  const [f, setF] = useState({ kind: "parts_catalog", language: "ru", version: "", title: "" });
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api.get<MDocs>(`/api/parts/fleet/machines/${id}/documents`).then(setD).catch((e) => setErr((e as Error).message));
  useEffect(() => { setD(null); load(); }, [id]);
  if (!d) return err ? <div className="muted">{err}</div> : null;
  const upload = async () => {
    if (!file) return;
    setBusy(true); setErr("");
    try { await api.upload(`/api/parts/fleet/machines/${id}/own-documents`, file, f); setFile(null); setF({ ...f, version: "", title: "" }); load(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const remove = async (x: MDoc) => {
    if (!(await askConfirm(`Убрать «${x.name}» из документов машины?`))) return;
    api.del(`/api/parts/fleet/machines/${id}/own-documents/${x.id}`).then(load).catch((e) => setErr((e as Error).message));
  };
  const row = (x: MDoc, i: number) => (
    <div key={i} className="md-row">📄 <b>{x.kind_title}</b>{x.title && x.title !== x.kind_title && ` — ${x.title}`}: <a href={x.url} target="_blank" rel="noreferrer">{x.name}</a>
      <span className="muted md-meta">{x.language && ` · ${LANGS[x.language] || x.language.toUpperCase()}`}{x.version && ` · версия ${x.version}`}{x.at && ` · ${fmtDate(x.at)}`}{x.by && ` · ${x.by}`}</span>
      {(x.serial_from || x.serial_to) && <span className={`badge ${x.check_serial ? "warn" : "info"}`}>зав. № {x.serial_from || "…"} — {x.serial_to || "…"}{x.check_serial ? " · проверьте номер машины" : ""}</span>}
      {edit && x.id && <a href="#" className="md-meta md-gap" onClick={(e) => { e.preventDefault(); remove(x); }}>убрать</a>}</div>);
  const none = d.machine_documents.length + d.documents.length + d.model_documents.length === 0;
  return (<>
    <h3>Документы машины{serial && <span className="muted md-plain"> — зав. № {serial}</span>}</h3>
    {err && <div className="muted">{err}</div>}
    {!d.has_parts_catalog && <div className="muted md-sub">Каталог запасных частей для этой машины не загружен{edit ? " — загрузите его ниже (вид «Каталог запасных частей»)" : ""}.</div>}
    {none && <div className="muted">Документов нет.</div>}
    {d.machine_documents.map(row)}
    {d.documents.length > 0 && <><div className="muted md-sub">Из приёмки на заводе:</div>{d.documents.map(row)}</>}
    {d.model_documents.length > 0 && <><div className="muted md-sub">Документы из сделки для этого заводского номера:</div>{d.model_documents.map(row)}</>}
    {d.media.length > 0 && <div className="row md-wrap md-sub">Фото / видео приёмки:
      {d.media.map((x, i) => <a key={i} href={x.url} target="_blank" rel="noreferrer">{x.kind === "video" ? "🎬" : "📷"} {x.name}</a>)}</div>}
    {edit && (
      <div className="row md-wrap md-form">
        <select aria-label="Вид документа" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(DOC_KINDS).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
        <select aria-label="Язык" value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })}>{Object.entries(LANGS).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
        <input placeholder="версия / редакция" className="md-w120" value={f.version} onChange={(e) => setF({ ...f, version: e.target.value })} />
        <input placeholder="название (необязательно)" className="md-w170" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
        <input type="file" aria-label="Файл документа машины" onChange={(e) => setFile(e.target.files?.[0] || null)} />
        <button className="btn secondary" disabled={!file || busy} onClick={upload}>{busy ? "Загружаю…" : "Загрузить для этой машины"}</button>
      </div>)}
  </>);
}

/** D-186 (K-3): владение и эксплуатация машины — действующие стороны и история передач. Только новый вид. */
function Parties({ m, edit, act, clients }: { m: Machine; edit: boolean; act: <T>(fn: () => Promise<T>, ok?: string) => Promise<T | undefined>; clients: Ref[] }) {
  const [hist, setHist] = useState(false);
  const [add, setAdd] = useState<{ client_id: string; role: string; valid_from: string; valid_to: string; make_primary: boolean } | null>(null);
  const ps = m.parties || [];
  const cur = ps.filter((p) => p.active);
  const old = ps.filter((p) => !p.active);
  const period = (p: Party) => [p.valid_from && `с ${fmtDate(p.valid_from)}`, p.valid_to && `по ${fmtDate(p.valid_to)}`].filter(Boolean).join(" ");
  const base = `/api/parts/fleet/machines/${m.id}/parties`;
  return (
    <section className="cs-block" aria-label="Владение и эксплуатация">
      <div className="cs-head">
        <h3>Владение и эксплуатация</h3>
        {old.length > 0 && <label className="row muted"><input type="checkbox" checked={hist} onChange={(e) => setHist(e.target.checked)} /> история · {old.length}</label>}
        {edit && !add && <button className="btn add" onClick={() => setAdd({ client_id: "", role: "operator", valid_from: new Date().toISOString().slice(0, 10), valid_to: "", make_primary: false })}>Сторона</button>}
      </div>
      <ul className="cs-list">
        {[...cur, ...(hist ? old : [])].map((p) => (
          <li key={p.id} className={"cs-item" + (p.active ? "" : " cs-archived")}>
            <div className="cs-main">
              <b>{p.client_name}</b> <span className="badge">{p.role_title}</span>{p.is_primary && <span className="badge ok">главный — сервис и счета</span>}{!p.active && <span className="badge">завершено</span>}
              <div className="muted">{[period(p), p.comment].filter(Boolean).join(" · ") || "срок не указан"}</div>
            </div>
            {edit && p.active && !p.is_primary && (
              <div className="cs-act">
                <button className="btn ghost" onClick={() => act(() => api.post<Machine>(`${base}/${p.id}/primary`), "Главная сторона изменена: сервис и счета — на неё")}>сделать главным</button>
                <button className="btn ghost" onClick={() => act(() => api.post<Machine>(`${base}/${p.id}/close`, {}), "Запись завершена, она осталась в истории")}>завершить</button>
              </div>)}
          </li>))}
      </ul>
      {add && (
        <div className="cs-form">
          <h4>Новая сторона по машине</h4>
          <div className="grid cols-3">
            <label className="f">Клиент *<select value={add.client_id} onChange={(e) => setAdd({ ...add, client_id: e.target.value })}><option value="">— выберите —</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
            <label className="f">Роль<select value={add.role} onChange={(e) => setAdd({ ...add, role: e.target.value })}>{PARTY_ROLES.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
            <label className="f cs-check"><span><input type="checkbox" checked={add.make_primary} onChange={(e) => setAdd({ ...add, make_primary: e.target.checked })} /> сделать главным (сервис и счета)</span></label>
            <label className="f">С<input type="date" value={add.valid_from} onChange={(e) => setAdd({ ...add, valid_from: e.target.value })} /></label>
            <label className="f">По (если известно)<input type="date" value={add.valid_to} onChange={(e) => setAdd({ ...add, valid_to: e.target.value })} /></label>
          </div>
          <div className="row">
            <button className="btn" disabled={!add.client_id} onClick={() => act(() => api.post<Machine>(base, { ...add, valid_from: add.valid_from || null, valid_to: add.valid_to || null }), "Сторона добавлена").then((r) => { if (r) setAdd(null); })}>Добавить</button>
            <button className="btn ghost" onClick={() => setAdd(null)}>отмена</button>
          </div>
        </div>)}
    </section>
  );
}
