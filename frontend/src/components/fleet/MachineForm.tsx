import { useEffect, useState } from "react";
import { api } from "../../api";

/** D-257: машина парка — быстрый ввод ранее поставленной техники и правка паспорта.
 *  Гарантия по умолчанию (решение владельца 04.12.2026): 12 месяцев с даты поставки или с ввода в эксплуатацию, можно ограничить
 *  моточасами; гарантия завода по умолчанию такая же, как клиенту, но может отличаться. */
type Ref = { id: string; name: string; short_name?: string };
type Models = { gsho: { id: string; title: string }[]; other: { id: string; title: string; manufacturer: string; model: string }[] };
type SiteRef = { id: string; name: string };
export type MachineData = {
  id?: string; client_id: string; equipment_model_id?: string | null; other_model_id?: string | null; manufacturer?: string; model?: string; serial: string;
  delivered_on?: string | null; commissioned_on?: string | null; site?: string; site_id?: string | null; origin?: string; comment?: string; hours_per_day?: number | null;
  warranty_basis?: string; warranty_months?: number | null; warranty_hours?: number | null; warranty_until?: string | null;
  fw_same?: boolean; fw_basis?: string; fw_months?: number | null; fw_hours?: number | null; fw_until?: string | null; factory_id?: string | null;
  responsible_id?: string | null; op_status?: string; data_source?: string; year_made?: number | null; warranty_doc?: string;
};
type Meta = { op_statuses: Record<string, string>; data_sources: Record<string, string>; users: { id: string; name: string }[] };

const ORIGINS: [string, string][] = [["berghaus", "Поставка BERGHAUS"], ["third_party", "Чужая поставка"], ["rental", "Аренда"], ["other", "Другое"], ["unknown", "Не указано"]];
const blank = (clientId = "") => ({
  client_id: clientId, model_src: "gsho", equipment_model_id: "", other_manufacturer: "", other_model: "", serial: "", delivered_on: "", commissioned_on: "",
  site: "", site_id: "", origin: "berghaus", comment: "", hours_now: "", hours_on: "",
  warranty_basis: "delivery", warranty_months: "12", warranty_hours: "", warranty_until: "",
  fw_same: true, fw_basis: "delivery", fw_months: "12", fw_hours: "", fw_until: "", factory_id: "",
  responsible_id: "", op_status: "working", data_source: "manual", year_made: "", warranty_doc: "",
});
type F = ReturnType<typeof blank>;
const num = (s: string) => (s.trim() === "" ? null : Number(s.replace(",", ".")));

export default function MachineForm({ initial, clientId, onSaved, onCancel }: { initial?: MachineData; clientId?: string; onSaved: (id: string, more: boolean) => void; onCancel: () => void }) {
  const [f, setF] = useState<F>(() => initial ? {
    ...blank(initial.client_id), model_src: initial.equipment_model_id ? "gsho" : "other", equipment_model_id: initial.equipment_model_id || "",
    other_manufacturer: initial.other_model_id ? initial.manufacturer || "" : "", other_model: initial.other_model_id ? initial.model || "" : "",
    serial: initial.serial || "", delivered_on: initial.delivered_on || "", commissioned_on: initial.commissioned_on || "", site: initial.site || "", site_id: initial.site_id || "",
    origin: initial.origin || "unknown", comment: initial.comment || "",
    warranty_basis: initial.warranty_basis || "delivery", warranty_months: initial.warranty_months != null ? String(initial.warranty_months) : "",
    warranty_hours: initial.warranty_hours != null ? String(initial.warranty_hours) : "", warranty_until: initial.warranty_until || "",
    fw_same: initial.fw_same ?? true, fw_basis: initial.fw_basis || "delivery", fw_months: initial.fw_months != null ? String(initial.fw_months) : "",
    fw_hours: initial.fw_hours != null ? String(initial.fw_hours) : "", fw_until: initial.fw_until || "", factory_id: initial.factory_id || "",
    responsible_id: initial.responsible_id || "", op_status: initial.op_status || "unknown", data_source: initial.data_source || "manual",
    year_made: initial.year_made != null ? String(initial.year_made) : "", warranty_doc: initial.warranty_doc || "",
  } : blank(clientId));
  const [meta, setMeta] = useState<Meta | null>(null);
  const [clients, setClients] = useState<Ref[]>([]);
  const [factories, setFactories] = useState<Ref[]>([]);
  const [models, setModels] = useState<Models>({ gsho: [], other: [] });
  const [sites, setSites] = useState<SiteRef[] | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<F>) => setF((x) => ({ ...x, ...p }));
  useEffect(() => {
    api.get<Ref[]>("/api/refs/clients").then(setClients).catch(() => setClients([]));
    api.get<Ref[]>("/api/refs/factories").then(setFactories).catch(() => setFactories([]));
    api.get<Models>("/api/parts/fleet/models").then(setModels).catch(() => undefined);
    api.get<Meta>("/api/fleet/meta").then(setMeta).catch(() => setMeta(null));
  }, []);
  useEffect(() => {
    if (!f.client_id) { setSites(null); return; }
    api.get<{ items: SiteRef[] }>(`/api/clients/sites?client_id=${f.client_id}`).then((r) => setSites(r.items)).catch(() => setSites(null));
  }, [f.client_id]);

  async function save(more: boolean) {
    setErr("");
    if (!f.client_id) { setErr("Выберите клиента"); return; }
    if (f.model_src === "gsho" ? !f.equipment_model_id : !(f.other_manufacturer.trim() && f.other_model.trim())) { setErr("Укажите модель"); return; }
    const body: Record<string, unknown> = {
      client_id: f.client_id, equipment_model_id: f.model_src === "gsho" ? f.equipment_model_id : null,
      other_manufacturer: f.model_src === "other" ? f.other_manufacturer.trim() : "", other_model: f.model_src === "other" ? f.other_model.trim() : "",
      serial: f.serial.trim(), delivered_on: f.delivered_on || null, commissioned_on: f.commissioned_on || null, origin: f.origin, comment: f.comment, active: true,
      site: f.site, ...(sites ? { site_id: f.site_id || null } : {}),
      warranty_basis: f.warranty_basis, warranty_months: num(f.warranty_months), warranty_hours: num(f.warranty_hours), warranty_until: f.warranty_until || null,
      fw_same: f.fw_same, fw_basis: f.fw_basis, fw_months: num(f.fw_months), fw_hours: num(f.fw_hours), fw_until: f.fw_until || null, factory_id: f.factory_id || null,
      responsible_id: f.responsible_id || null, op_status: f.op_status, data_source: f.data_source, year_made: num(f.year_made), warranty_doc: f.warranty_doc.trim(),
    };
    if (initial?.hours_per_day !== undefined) body.hours_per_day = initial.hours_per_day;
    setBusy(true);
    try {
      const m = initial?.id ? await api.put<{ id: string }>(`/api/parts/fleet/machines/${initial.id}`, body) : await api.post<{ id: string }>("/api/parts/fleet/machines", body);
      if (!initial?.id && f.hours_now.trim()) {
        await api.post(`/api/parts/fleet/machines/${m.id}/hours`, { on: f.hours_on || new Date().toISOString().slice(0, 10), hours: num(f.hours_now), comment: "при вводе в парк" });
      }
      onSaved(m.id, more);
      if (more) setF({ ...blank(f.client_id), origin: f.origin, model_src: f.model_src, equipment_model_id: f.equipment_model_id, other_manufacturer: f.other_manufacturer,
        other_model: f.other_model, delivered_on: f.delivered_on, factory_id: f.factory_id, site_id: f.site_id, site: f.site,
        responsible_id: f.responsible_id, data_source: f.data_source, op_status: f.op_status, warranty_doc: f.warranty_doc });
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  const warrantyBlock = (pfx: "" | "fw_", title: string) => {
    const basisKey = (pfx ? "fw_basis" : "warranty_basis") as keyof F;
    const monthsKey = (pfx ? "fw_months" : "warranty_months") as keyof F;
    const hoursKey = (pfx ? "fw_hours" : "warranty_hours") as keyof F;
    const untilKey = (pfx ? "fw_until" : "warranty_until") as keyof F;
    return (
      <fieldset className="mf-war">
        <legend>{title}</legend>
        <label>Начало
          <select value={String(f[basisKey])} onChange={(e) => set({ [basisKey]: e.target.value } as Partial<F>)}>
            <option value="delivery">с даты поставки</option><option value="commissioning">с ввода в эксплуатацию</option></select></label>
        <label>Месяцев<input inputMode="numeric" value={String(f[monthsKey])} onChange={(e) => set({ [monthsKey]: e.target.value } as Partial<F>)} /></label>
        <label>Ограничение, м·ч<input inputMode="decimal" placeholder="без ограничения" value={String(f[hoursKey])} onChange={(e) => set({ [hoursKey]: e.target.value } as Partial<F>)} /></label>
        <label>Окончание вручную<input type="date" value={String(f[untilKey])} onChange={(e) => set({ [untilKey]: e.target.value } as Partial<F>)} />
          <span className="mf-hint">если срок известен из договора — главнее расчёта</span></label>
      </fieldset>);
  };

  return (
    <div className="card mf">
      <h2>{initial?.id ? "Паспорт машины — правка" : "Машина в парк"}</h2>
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="mf-grid">
        <label className="mf-wide">Клиент
          <select value={f.client_id} onChange={(e) => set({ client_id: e.target.value, site_id: "", site: "" })}>
            <option value="">— выберите —</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label>Модель
          <select value={f.model_src} onChange={(e) => set({ model_src: e.target.value })}>
            <option value="gsho">из каталога BERGHAUS</option><option value="other">другой производитель</option></select></label>
        {f.model_src === "gsho"
          ? <label>Модель из каталога<select value={f.equipment_model_id} onChange={(e) => set({ equipment_model_id: e.target.value })}>
              <option value="">— выберите —</option>{models.gsho.map((m) => <option key={m.id} value={m.id}>{m.title}</option>)}</select></label>
          : <><label>Производитель<input list="mf-makers" value={f.other_manufacturer} onChange={(e) => set({ other_manufacturer: e.target.value })} />
              <datalist id="mf-makers">{[...new Set(models.other.map((o) => o.manufacturer))].map((x) => <option key={x} value={x} />)}</datalist></label>
            <label>Модель<input value={f.other_model} onChange={(e) => set({ other_model: e.target.value })} /></label></>}
        <label>Заводской (серийный) №<input value={f.serial} onChange={(e) => set({ serial: e.target.value })} /></label>
        <label>Год выпуска<input inputMode="numeric" value={f.year_made} onChange={(e) => set({ year_made: e.target.value })} /></label>
        <label>Ответственный по машине (необязательно)<select value={f.responsible_id} onChange={(e) => set({ responsible_id: e.target.value })}>
          <option value="">— не назначен —</option>{(meta?.users || []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>
        <label>Состояние<select value={f.op_status} onChange={(e) => set({ op_status: e.target.value })}>
          {Object.entries(meta?.op_statuses || { unknown: "Не указан" }).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label>Откуда сведения<select value={f.data_source} onChange={(e) => set({ data_source: e.target.value })}>
          {Object.entries(meta?.data_sources || { manual: "Внесено вручную" }).filter(([k]) => k !== "import" || f.data_source === "import").map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label>Откуда машина<select value={f.origin} onChange={(e) => set({ origin: e.target.value })}>{ORIGINS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
        <label>Дата поставки<input type="date" value={f.delivered_on} onChange={(e) => set({ delivered_on: e.target.value })} /></label>
        <label>Ввод в эксплуатацию<input type="date" value={f.commissioned_on} onChange={(e) => set({ commissioned_on: e.target.value })} /></label>
        {sites
          ? <label>Площадка<select value={f.site_id} onChange={(e) => set({ site_id: e.target.value })}><option value="">— не указана —</option>{sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          : <label>Место работы<input value={f.site} onChange={(e) => set({ site: e.target.value })} /></label>}
        <label>Завод-изготовитель (для гарантии)<select value={f.factory_id} onChange={(e) => set({ factory_id: e.target.value })}>
          <option value="">— не указан —</option>{factories.map((x) => <option key={x.id} value={x.id}>{x.short_name || x.name}</option>)}</select></label>
        {!initial?.id && <><label>Моточасы сейчас<input inputMode="decimal" value={f.hours_now} onChange={(e) => set({ hours_now: e.target.value })} /></label>
          <label>на дату<input type="date" value={f.hours_on} onChange={(e) => set({ hours_on: e.target.value })} /></label></>}
      </div>
      <div className="mf-wars">
        {warrantyBlock("", "Гарантия клиенту")}
        <div>
          <label className="mf-same"><input type="checkbox" checked={f.fw_same} onChange={(e) => set({ fw_same: e.target.checked })} /> Гарантия завода — такая же, как клиенту</label>
          {!f.fw_same && warrantyBlock("fw_", "Гарантия завода нам")}
        </div>
      </div>
      <label className="mf-comment">Основание гарантии (договор, пункт)<input placeholder="например: Договор № 12/26 от 10.01.2026, п. 7.1" value={f.warranty_doc} onChange={(e) => set({ warranty_doc: e.target.value })} />
        <span className="mf-hint">Пока условия не сверены с договором, в паспорте гарантия помечается «условия не подтверждены». Сверку отмечают в паспорте машины.</span></label>
      <label className="mf-comment">Комментарий<textarea rows={2} value={f.comment} onChange={(e) => set({ comment: e.target.value })} /></label>
      <div className="row mf-acts">
        <button className="btn primary" disabled={busy} onClick={() => save(false)}>Сохранить</button>
        {!initial?.id && <button className="btn" disabled={busy} onClick={() => save(true)} title="Клиент, модель, дата поставки и завод останутся — удобно вносить партию машин">Сохранить и ещё одну</button>}
        <button className="btn ghost" onClick={onCancel}>Отмена</button>
      </div>
    </div>
  );
}
