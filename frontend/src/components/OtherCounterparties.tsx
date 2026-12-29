import { TurnoverLink } from "./finance/Turnover";
import type { Me } from "../types";
import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { askConfirm } from "./Dialogs";

/** D-265: «Прочие контрагенты» хозяйственной деятельности с группами — перевозчики, брокеры, подрядчики, аренда, банки, связь,
 *  госорганы и т. п. Реквизиты — по ИНН (DaData или сервис ФНС). Ссылка на карточку: /legal?tab=counterparties&type=other&cp=… */
export type Cp = { id: string; group: string; group_title: string; name: string; full_name: string; inn: string; kpp: string; ogrn: string; address: string;
  director: string; legal_status: string; okved: string; phone: string; email: string; website: string; comment: string; is_active: boolean;
  bank_details: { bank?: string; bik?: string; account?: string; corr_account?: string; swift?: string }; can_edit?: boolean;
  is_foreign: boolean; tax_number: string; source?: string; needs_review?: boolean; suggested_kind?: string; registry_fill?: { status: string; error: string } | null };
type Group = { key: string; title: string; count?: number };
type Found = { inn: string; name: string; full_name: string; kpp: string; ogrn: string; address: string; director: string; status: string; okved: string; source: string };

const EMPTY = { group: "other", name: "", full_name: "", inn: "", kpp: "", ogrn: "", address: "", director: "", legal_status: "", okved: "", phone: "", email: "",
  website: "", comment: "", is_foreign: false, tax_number: "", bank_details: {} as Cp["bank_details"], registry: {} as Record<string, unknown> };
const TYPES: [string, string][] = [["gsho", "поставщик ГШО"], ["parts", "поставщик запасных частей"], ["both", "поставщик ГШО и запасных частей"], ["client", "клиент"]];
const FILL_RU: Record<string, string> = { pending: "ждут загрузки из реестра по ИНН", not_found: "ИНН не найден в реестре — заполните вручную" };
const STATUS_RU: Record<string, string> = { ACTIVE: "действует", LIQUIDATING: "ликвидируется", LIQUIDATED: "ликвидирована", BANKRUPT: "банкротство", REORGANIZING: "реорганизация" };

/** Реквизиты по ИНН: подставляет найденное в форму; сообщает, если ИНН уже есть в справочниках. */
export async function lookupInn(inn: string): Promise<{ found?: Found; existing?: { kind: string; name: string; url: string } | null; message: string }> {
  try {
    const r = await api.get<{ results: Found[]; existing: { kind: string; name: string; url: string } | null }>(`/api/refs/counterparties/lookup?inn=${inn.trim()}`);
    const head = r.results[0];
    if (r.existing) return { existing: r.existing, found: head, message: `ИНН уже есть в справочнике: ${r.existing.name}` };
    if (!head) return { message: "По этому ИНН в реестре ничего не найдено — заполните вручную" };
    const src = head.source === "fns" ? "сервис ФНС" : "DaData";
    return { found: head, message: `Реквизиты из реестра (${src}): ${head.name}${head.status && head.status !== "ACTIVE" ? ` — внимание: ${STATUS_RU[head.status] || head.status}` : ""}` };
  } catch (e) {
    return { message: (e as ApiError).status === 503 ? "Источник реквизитов не подключён — заполните вручную" : (e as Error).message };
  }
}

function Form({ init, groups, onSaved, onCancel }: { init: typeof EMPTY & { id?: string }; groups: Group[]; onSaved: (c: Cp) => void; onCancel: () => void }) {
  const [v, setV] = useState(init);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<typeof EMPTY>) => setV({ ...v, ...p });
  const fill = async () => {
    setBusy(true);
    const r = await lookupInn(v.inn);
    setBusy(false); setMsg(r.message);
    const f = r.found;
    if (f && !r.existing) setV({ ...v, name: f.name || v.name, full_name: f.full_name, kpp: f.kpp, ogrn: f.ogrn, address: f.address || v.address, director: f.director,
      legal_status: f.status, okved: f.okved, registry: f as unknown as Record<string, unknown> });
  };
  const save = async () => {
    setBusy(true); setMsg("");
    try { onSaved(v.id ? await api.put<Cp>(`/api/refs/counterparties/${v.id}`, v) : await api.post<Cp>("/api/refs/counterparties", v)); }
    catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="card oc-form">
      <div className="oc-grid">
        <label className="f">Группа<select value={v.group} onChange={(e) => set({ group: e.target.value })}>{groups.map((g) => <option key={g.key} value={g.key}>{g.title}</option>)}</select></label>
        <label className="f">Страна<select value={v.is_foreign ? "x" : "ru"} onChange={(e) => set(e.target.value === "x" ? { is_foreign: true, inn: "", kpp: "", ogrn: "" } : { is_foreign: false, tax_number: "" })}>
          <option value="ru">Россия</option><option value="x">иностранный контрагент</option></select></label>
        {v.is_foreign ? <label className="f">Налоговый номер<input value={v.tax_number} maxLength={32} onChange={(e) => set({ tax_number: e.target.value })} /></label>
        : <label className="f">ИНН<span className="oc-inn"><input value={v.inn} inputMode="numeric" maxLength={12} onChange={(e) => set({ inn: e.target.value.replace(/\D/g, "") })} />
          <button type="button" className="btn ghost" disabled={busy || !/^\d{10}$|^\d{12}$/.test(v.inn)} onClick={fill}>Заполнить по ИНН</button></span></label>}
        <label className="f">Наименование *<input value={v.name} onChange={(e) => set({ name: e.target.value })} /></label>
        {!v.is_foreign && <><label className="f">КПП<input value={v.kpp} onChange={(e) => set({ kpp: e.target.value })} /></label>
        <label className="f">ОГРН<input value={v.ogrn} onChange={(e) => set({ ogrn: e.target.value })} /></label></>}
        <label className="f">Руководитель<input value={v.director} onChange={(e) => set({ director: e.target.value })} /></label>
        <label className="f oc-wide">Полное наименование<input value={v.full_name} onChange={(e) => set({ full_name: e.target.value })} /></label>
        <label className="f oc-wide">Адрес<input value={v.address} onChange={(e) => set({ address: e.target.value })} /></label>
        <label className="f">Телефон<input value={v.phone} onChange={(e) => set({ phone: e.target.value })} /></label>
        <label className="f">E-mail<input value={v.email} onChange={(e) => set({ email: e.target.value })} /></label>
        <label className="f">Сайт<input value={v.website} onChange={(e) => set({ website: e.target.value })} /></label>
        <label className="f">Банк<input value={v.bank_details.bank || ""} onChange={(e) => set({ bank_details: { ...v.bank_details, bank: e.target.value } })} /></label>
        {v.is_foreign ? <label className="f">SWIFT<input value={v.bank_details.swift || ""} onChange={(e) => set({ bank_details: { ...v.bank_details, swift: e.target.value } })} /></label>
          : <label className="f">БИК<input value={v.bank_details.bik || ""} onChange={(e) => set({ bank_details: { ...v.bank_details, bik: e.target.value } })} /></label>}
        <label className="f">Расчётный счёт<input value={v.bank_details.account || ""} onChange={(e) => set({ bank_details: { ...v.bank_details, account: e.target.value } })} /></label>
        {!v.is_foreign && <label className="f">Корр. счёт<input value={v.bank_details.corr_account || ""} onChange={(e) => set({ bank_details: { ...v.bank_details, corr_account: e.target.value } })} /></label>}
        <label className="f oc-wide">Комментарий<input value={v.comment} onChange={(e) => set({ comment: e.target.value })} /></label>
      </div>
      {msg && <div className="muted oc-msg" role="status">{msg}</div>}
      <div className="row"><button className="btn primary" disabled={busy || !v.name.trim()} onClick={save}>{v.id ? "Сохранить" : "Добавить"}</button>
        <button className="btn ghost" onClick={onCancel}>Отмена</button></div>
    </div>);
}

export default function OtherCounterparties({ me }: { me: Me }) {
  const qs = new URLSearchParams(window.location.search);
  const [data, setData] = useState<{ items: Cp[]; groups: Group[]; review_count: number; can_edit: boolean } | null>(null);
  const [group, setGroup] = useState("");
  const [review, setReview] = useState(false);
  const [kind, setKind] = useState("other");
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [edit, setEdit] = useState<(typeof EMPTY & { id?: string }) | null>(null);
  const [open, setOpen] = useState<string>(qs.get("cp") || "");
  const [msg, setMsg] = useState("");
  const load = () => api.get<typeof data>(`/api/refs/counterparties?group=${group}&review=${review}&q=${encodeURIComponent(q)}`).then(setData).catch((e) => setMsg((e as Error).message));
  useEffect(() => { const t = setTimeout(load, 200); return () => clearTimeout(t); }, [group, q, review]);
  useEffect(() => setKind("other"), [open]);
  if (!data) return msg ? <div className="alert error">{msg}</div> : null;
  const act = async (path: string, body: object, done: (r: { name: string; pending?: boolean }) => string) => {
    setBusy(true);
    try { const r = await api.post<{ name: string; pending?: boolean }>(`/api/refs/counterparties/${open}/${path}`, body); setMsg(done(r)); if (path === "convert") setOpen(""); await load(); }
    catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  const convert = async (c: Cp) => {
    const t = TYPES.find(([k]) => k === kind);
    if (!t || !(await askConfirm(`${c.name}: тип карточки — «${t[1]}»? Реквизиты, договоры и операции перейдут в новую карточку, эта уйдёт в архив.`))) return;
    act("convert", kind === "client" ? { to: "client" } : { to: "factory", supplies: kind === "both" ? ["gsho", "parts"] : [kind] },
      (r) => `${r.name}: сохранено, теперь это ${t[1]}${r.pending ? " — ждёт утверждения КД или ЗГД" : ""}`);
  };
  const cur = data.items.find((x) => x.id === open);
  return (
    <div>
      <div className="oc-head">
        <div className="oc-chips">
          <button type="button" className={"dl-chip" + (group === "" && !review ? " on" : "")} onClick={() => { setGroup(""); setReview(false); }}>Все</button>
          {(data.review_count > 0 || review) && <button type="button" className={"dl-chip" + (review ? " on" : "")} onClick={() => setReview(!review)}>Проверить <span className="muted">{data.review_count}</span></button>}
          {data.groups.filter((g) => g.count || g.key === group).map((g) => <button key={g.key} type="button" className={"dl-chip" + (group === g.key ? " on" : "")} onClick={() => setGroup(g.key)}>{g.title} <span className="muted">{g.count}</span></button>)}
        </div>
        <div className="row">
          <input placeholder="наименование или ИНН" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Поиск контрагента" />
          <button className="btn add" onClick={() => { setEdit({ ...EMPTY, group: group || "other" }); setOpen(""); }}>Контрагент</button>
        </div>
      </div>
      <p className="muted oc-note">Перевозчики, брокеры, подрядчики, аренда, банки, связь, госорганы и другие стороны платежей и договоров, кроме клиентов и поставщиков техники.
        Из банковских выписок карточки создаются сами — проверьте их и при необходимости смените тип: поставщик ГШО, поставщик запасных частей или клиент.</p>
      {msg && <div className="alert info" onClick={() => setMsg("")}>{msg}</div>}
      {edit && <Form init={edit} groups={data.groups} onCancel={() => setEdit(null)} onSaved={(c) => { setEdit(null); setOpen(c.id); setMsg(`Сохранено: ${c.name}`); load(); }} />}
      {cur && !edit && <div className="card oc-card">
        <div className="oc-card-head"><b>{cur.name}</b> <span className="badge">{cur.group_title}</span>{cur.is_foreign && <span className="badge info">иностранный контрагент</span>}{cur.needs_review && <span className="badge warn">из выписки, проверить</span>}{!cur.is_active && <span className="badge">в архиве</span>}
          <span className="oc-acts">
            {cur.needs_review && data.can_edit && <button className="btn primary" disabled={busy} onClick={() => act("reviewed", {}, (r) => `Проверено: ${r.name}`)}>Проверено</button>}
            <TurnoverLink me={me} card={`other:${cur.id}`} />
            <button className="btn ghost" onClick={() => setEdit({ ...EMPTY, ...cur, registry: {} })}>Изменить</button>
            {data.can_edit && <button className="btn ghost" onClick={async () => { if (await askConfirm(`Перенести «${cur.name}» в архив?`)) api.post(`/api/refs/counterparties/${cur.id}/archive`).then(() => { setOpen(""); load(); }).catch((e) => setMsg((e as Error).message)); }}>В архив</button>}
            <button className="btn ghost" onClick={() => setOpen("")}>Закрыть</button></span></div>
        {data.can_edit && cur.is_active && (cur.inn || cur.is_foreign) && <div className="row oc-type">
          <label>Тип карточки <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="other">прочий контрагент</option>
            {TYPES.filter(([k]) => k !== "client" || !cur.is_foreign).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
          {kind !== "other" && <button className="btn primary" disabled={busy} onClick={() => convert(cur)}>Сохранить тип</button>}</div>}
        {cur.needs_review && cur.suggested_kind === "client" && !cur.is_foreign && <div className="muted oc-msg">Все операции — поступления: похоже, это клиент.</div>}
        {cur.registry_fill && FILL_RU[cur.registry_fill.status] && <div className="muted oc-msg">Реквизиты: {FILL_RU[cur.registry_fill.status]}{cur.registry_fill.error && ` (последняя попытка: ${cur.registry_fill.error})`}</div>}
        <dl className="oc-dl">
          {([["ИНН", cur.inn], ["Налоговый номер", cur.tax_number], ["КПП", cur.kpp], ["ОГРН", cur.ogrn], ["Полное наименование", cur.full_name], ["Адрес", cur.address], ["Руководитель", cur.director],
            ["Статус по реестру", STATUS_RU[cur.legal_status] || cur.legal_status], ["Телефон", cur.phone], ["E-mail", cur.email], ["Сайт", cur.website],
            ["Банк", [cur.bank_details.bank, cur.bank_details.bik && `БИК ${cur.bank_details.bik}`, cur.bank_details.account && `${cur.is_foreign ? "счёт" : "р/с"} ${cur.bank_details.account}`, cur.bank_details.corr_account && `к/с ${cur.bank_details.corr_account}`, cur.bank_details.swift && `SWIFT ${cur.bank_details.swift}`].filter(Boolean).join(", ")],
            ["Комментарий", cur.comment]] as [string, string][]).filter(([, x]) => x).map(([k, x]) => <div key={k}><dt>{k}</dt><dd>{x}</dd></div>)}
        </dl>
      </div>}
      {data.items.length === 0 ? <div className="muted oc-empty">{review ? "Все карточки проверены." : "Контрагентов в этой группе пока нет."}</div> : (
        <div className="pf-table-wrap"><table className="mp-plan oc-tbl"><thead><tr><th>Наименование</th><th>Группа</th><th>ИНН</th><th>Телефон</th></tr></thead>
          <tbody>{data.items.map((x) => <tr key={x.id} className={x.id === open ? "oc-on" : ""} onClick={() => { setOpen(x.id); setEdit(null); }}>
            <td><b>{x.name}</b>{x.is_foreign && <span className="badge info oc-tag">иностранный</span>}{x.needs_review && !review && <span className="badge warn oc-tag">проверить</span>}</td><td>{x.group_title}</td><td>{x.inn || x.tax_number || "—"}</td><td>{x.phone || "—"}</td></tr>)}</tbody></table></div>)}
    </div>);
}
