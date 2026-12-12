import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { askConfirm } from "./Dialogs";
import { useUnsaved } from "../unsaved";
import { ErrorState, Loading } from "./States";

// Юридический блок, этап 1: юридические профили контрагента (клиент / поставщик / компания группы) и банковские профили.
// Один владелец — несколько профилей (головная организация, филиал); один по умолчанию. Правки — с историей; банк — статус и подтверждение.

export type Names = { ru: { full: string; short: string }; en: { full: string; short: string }; zh: { full: string; short: string } };
export type Bank = { id: string; title: string; currency: string; country: string; beneficiary: string; bank_name: string; bank_address: string; account: string; bik: string; swift: string;
  corr_account: string; corr_bank: string; purpose: string; status: string; status_title: string; valid_from: string | null; valid_to: string | null;
  verified: boolean; verified_at: string | null; verified_by_name: string; history: Hist[] };
export type Hist = { at: string; by_name: string; action: string; fields: Record<string, [unknown, unknown]> };
export type Profile = { id: string; owner_kind: string; owner_id: string; kind: string; kind_title: string; title: string; is_default: boolean; country: string; names: Names;
  opf: string; reg_number: string; tax_number: string; kpp: string; legal_address: string; actual_address: string; postal_address: string; director: string;
  signatory_name: string; signatory_position: string; signatory_basis: string; contacts: { name: string; position: string; phone: string; email: string }[];
  documents: { id?: string; title: string; number: string; issued_on: string; valid_until: string; file?: { id: string; name: string; size: number; uploaded_at: string } }[]; powers_of_attorney: { person: string; number: string; issued_on: string; valid_until: string; scope: string; contact_id?: string | null; status?: string }[];
  org_phone: string; org_email: string; contacts_readonly?: boolean;
  extra: Record<string, string>; check_status: string; check_status_title: string; checked_at: string | null; checked_by_name: string; lawyer_comment: string; is_active: boolean;
  country_fields: { key: string; title: string }[]; banks: Bank[]; summary: string; history: Hist[] };
type Resp = { owner_name: string; items: Profile[]; can_edit: boolean; can_check: boolean; can_verify_bank: boolean; can_delete?: boolean; lock_filled?: boolean; can_change_filled?: boolean };
const filled = (v: unknown) => !(v == null || v === "" || v === false);
type Dicts = { profile_kinds: Record<string, string>; check_status: Record<string, string>; country_fields: Record<string, { key: string; title: string }[]> };

const FIELD_T: Record<string, string> = { kind: "тип", title: "название", is_default: "по умолчанию", country: "страна", names: "наименования", opf: "ОПФ", reg_number: "рег. номер", tax_number: "налоговый номер",
  kpp: "КПП", legal_address: "юр. адрес", actual_address: "факт. адрес", postal_address: "почтовый адрес", director: "руководитель", signatory_name: "подписант", signatory_position: "должность",
  signatory_basis: "основание", org_phone: "телефон организации", org_email: "почта организации", contacts: "контакты", documents: "документы", powers_of_attorney: "доверенности", extra: "страновые поля", lawyer_comment: "комментарий юриста", is_active: "активен",
  check_status: "проверка", currency: "валюта", beneficiary: "получатель", bank_name: "банк", bank_address: "адрес банка", account: "счёт", bik: "БИК", swift: "SWIFT", corr_account: "к/с",
  corr_bank: "банк-корреспондент", purpose: "назначение", status: "статус", valid_from: "с", valid_to: "по" };
const ACTION_T: Record<string, string> = { auto_created: "создан из карточки", created: "создан", update: "изменение", check: "проверка", archived: "в архив", verified: "реквизиты подтверждены" };
const str = (v: unknown) => (v == null || v === "" ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v));

const EMPTY_BANK: Partial<Bank> = { title: "", currency: "RUB", country: "", beneficiary: "", bank_name: "", bank_address: "", account: "", bik: "", swift: "", corr_account: "", corr_bank: "", purpose: "", status: "active" };

function History({ items }: { items: Hist[] }) {
  if (!items.length) return null;
  return (
    <details style={{ fontSize: 12, marginTop: 6 }}><summary className="muted" style={{ cursor: "pointer" }}>История изменений · {items.length}</summary>
      <table style={{ fontSize: 12, marginTop: 4 }}><tbody>{items.map((h, i) => (
        <tr key={i}><td style={{ whiteSpace: "nowrap" }}>{fmtDate(h.at)}</td><td>{h.by_name || "система"}</td><td>{ACTION_T[h.action] || h.action}</td>
          <td>{Object.entries(h.fields || {}).map(([k, [a, b]]) => <div key={k}><span className="muted">{FIELD_T[k] || k}:</span> {str(a)} → <b>{str(b)}</b></div>)}</td></tr>))}</tbody></table>
    </details>);
}

/** Карточка одного банковского профиля: просмотр, правка, архив, подтверждение. */
function BankCard({ b, canEdit, canVerify, onSaved, onMsg, locked = false }: { b: Bank; canEdit: boolean; canVerify: boolean; onSaved: () => void; onMsg: (m: string) => void; locked?: boolean }) {
  const [edit, setEdit] = useState(false);
  const [f, setF] = useState<Partial<Bank>>(b);
  useEffect(() => setF(b), [b]);
  const save = () => api.put(`/api/legal/banks/${b.id}`, f).then(() => { setEdit(false); onSaved(); }).catch((e) => onMsg((e as Error).message));
  const inp = (k: keyof Bank, t: string, w = 160) => <label className="f">{t}<input style={{ width: w }} value={String(f[k] ?? "")} disabled={locked && filled(b[k])} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  const archived = b.status === "archived";
  return (
    <div style={{ border: "1px solid var(--line)", borderLeft: `4px solid ${archived ? "var(--line)" : b.verified ? "var(--ok)" : "var(--warn)"}`, borderRadius: 8, padding: "8px 12px", marginBottom: 6, opacity: archived ? .7 : 1, background: "#fff" }}>
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <div><b>{b.title || b.bank_name}</b> <span className="badge" style={{ marginLeft: 4 }}>{b.currency}</span>
          {archived ? <span className="badge" style={{ marginLeft: 4 }}>архив</span> : b.verified ? <span className="badge ok" style={{ marginLeft: 4 }} title={`${b.verified_by_name} · ${fmtDate(b.verified_at)}`}>реквизиты подтверждены</span> : <span className="badge warn" style={{ marginLeft: 4 }}>не подтверждены</span>}
          <div className="muted" style={{ fontSize: 12 }}>{[b.bank_name, b.account && `счёт ${b.account}`, b.bik && `БИК ${b.bik}`, b.swift && `SWIFT ${b.swift}`, b.corr_account && `к/с ${b.corr_account}`, b.purpose].filter(Boolean).join(" · ")}</div></div>
        <div className="row" style={{ gap: 6 }}>
          {!archived && canVerify && !b.verified && <button className="btn ghost" style={{ padding: "3px 10px", fontSize: 12 }} onClick={() => api.post(`/api/legal/banks/${b.id}/verify`).then(onSaved).catch((e) => onMsg((e as Error).message))}>Подтвердить</button>}
          {canEdit && !archived && <button className="btn ghost" style={{ padding: "3px 10px", fontSize: 12 }} onClick={() => setEdit(!edit)}>{edit ? "свернуть" : locked ? "дополнить" : "изменить"}</button>}
          {canEdit && !archived && !locked && <button className="btn ghost" style={{ padding: "3px 10px", fontSize: 12, color: "var(--muted)", borderColor: "var(--line)" }} onClick={async () => { if ((await askConfirm("Перевести реквизиты в архив? В новые документы они подставляться не будут."))) api.post(`/api/legal/banks/${b.id}/archive`).then(onSaved).catch((e) => onMsg((e as Error).message)); }}>в архив</button>}
        </div>
      </div>
      {edit && (
        <div style={{ marginTop: 8 }}>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>{inp("title", "Название", 150)}{inp("currency", "Валюта", 60)}{inp("country", "Страна", 70)}{inp("beneficiary", "Получатель платежа", 220)}{inp("bank_name", "Банк", 220)}{inp("bank_address", "Адрес банка", 260)}
            {inp("account", "Счёт", 200)}{inp("bik", "БИК", 100)}{inp("swift", "SWIFT", 110)}{inp("corr_account", "Корр. счёт", 200)}{inp("corr_bank", "Банк-корреспондент", 200)}{inp("purpose", "Назначение", 220)}
            <label className="f">Действует с<input type="date" value={String(f.valid_from || "").slice(0, 10)} disabled={locked && filled(b.valid_from)} onChange={(e) => setF({ ...f, valid_from: e.target.value || null })} /></label>
            <label className="f">по<input type="date" value={String(f.valid_to || "").slice(0, 10)} disabled={locked && filled(b.valid_to)} onChange={(e) => setF({ ...f, valid_to: e.target.value || null })} /></label></div>
          <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>Изменение счёта, банка, БИК/SWIFT снимает отметку «подтверждены» — ФД или юрист подтвердит заново.</div>
          <div className="row" style={{ marginTop: 6, gap: 6 }}><button className="btn" onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => { setEdit(false); setF(b); }}>Отмена</button></div>
        </div>)}
      <History items={b.history} />
    </div>);
}

/** Один юридический профиль: форма по группам полей, банковские профили, проверка юристом, история. */
function ProfileCard({ p, dicts, canEdit, canCheck, canVerify, canDelete, onSaved, onMsg, open, onToggle, lockFilled = false, canChangeFilled = true }: { p: Profile; dicts: Dicts; canEdit: boolean; canCheck: boolean; canVerify: boolean; canDelete: boolean; onSaved: () => void; onMsg: (m: string) => void; open: boolean; onToggle: () => void; lockFilled?: boolean; canChangeFilled?: boolean }) {
  const [f, setF] = useState<Profile>(p);
  const [unlocked, setUnlocked] = useState(false);
  // компании группы: заполненное защищено; «Изменить» — ЗГД, ФД, юрист, КД; пустые поля, новые строки и сканы — все, кто ведёт карточку
  const locked = lockFilled && !unlocked;
  const ro = (orig: unknown) => !canEdit || (locked && filled(orig));
  const od = (id?: string) => (p.documents || []).find((x) => x.id === id);
  const [dirty, setDirty] = useState(false);
  useUnsaved(dirty, "юридический профиль");
  const [newBank, setNewBank] = useState<Partial<Bank> | null>(null);
  const [branches, setBranches] = useState<{ kpp: string; name: string; address: string }[]>([]);
  const fillByInn = (kpp = "") => api.post<{ profile: Profile; registry_status: string; branches: { kpp: string; name: string; address: string }[] }>(`/api/legal/profiles/${p.id}/fill-by-inn`, { inn: f.tax_number, kpp })
    .then((r) => { setBranches(r.branches || []); onSaved(); onMsg(`Заполнено из реестра${r.registry_status && r.registry_status !== "ACTIVE" ? ` · внимание: статус организации ${r.registry_status}` : ""}${r.branches?.length ? ` · у организации есть филиалы (${r.branches.length}) — можно выбрать ниже` : ""}`); })
    .catch((e) => onMsg((e as Error).message));
  useEffect(() => { setF(p); setDirty(false); }, [p]);
  const set = (x: Partial<Profile>) => { setF({ ...f, ...x }); setDirty(true); };
  const setName = (lang: keyof Names, k: "full" | "short", v: string) => set({ names: { ...f.names, [lang]: { ...f.names[lang], [k]: v } } });
  const save = () => {
    const { id, owner_kind, owner_id, kind_title, check_status, check_status_title, checked_at, checked_by_name, country_fields, banks, summary, history, ...body } = f;
    void id; void owner_kind; void owner_id; void kind_title; void check_status; void check_status_title; void checked_at; void checked_by_name; void country_fields; void banks; void summary; void history;
    api.put(`/api/legal/profiles/${p.id}`, body).then(() => { setDirty(false); setUnlocked(false); onSaved(); onMsg("Профиль сохранён"); }).catch((e) => onMsg((e as Error).message));
  };
  const inp = (k: keyof Profile, t: string, ph = "") => <label className="f">{t}<input value={String(f[k] ?? "")} placeholder={ph} disabled={ro(p[k])} onChange={(e) => set({ [k]: e.target.value } as Partial<Profile>)} /></label>;
  const isRu = f.kind === "ru_customer" || f.kind === "own" || f.country === "RU";
  const isCn = f.kind === "cn_factory";
  const checkColor = p.check_status === "checked" ? "ok" : p.check_status === "issues" ? "bad" : "warn";
  return (
    <div style={{ border: "1px solid var(--line)", borderLeft: `4px solid ${p.is_default ? "var(--ok)" : "var(--line)"}`, borderRadius: 8, padding: "8px 12px", marginBottom: 8, background: "#fff", opacity: p.is_active ? 1 : .6 }}>
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8, cursor: "pointer" }} onClick={onToggle}>
        <div><b>{p.title || p.names.ru.short || p.names.ru.full || "Профиль"}</b> <span className="badge info" style={{ marginLeft: 4 }}>{p.kind_title}</span>
          {p.is_default && <span className="badge ok" style={{ marginLeft: 4 }}>по умолчанию</span>}{!p.is_active && <span className="badge" style={{ marginLeft: 4 }}>архив</span>}
          <span className={`badge ${checkColor}`} style={{ marginLeft: 4 }} title={p.checked_at ? `${p.checked_by_name} · ${fmtDate(p.checked_at)}` : ""}>{p.check_status_title}</span>
          <div className="muted" style={{ fontSize: 12 }}>{p.summary || "реквизиты не заполнены"}{p.banks.filter((b) => b.status === "active").length ? ` · банк: ${p.banks.filter((b) => b.status === "active").map((b) => `${b.currency}${b.verified ? " ✓" : ""}`).join(", ")}` : " · банковских реквизитов нет"}</div></div>
        <span className="muted" style={{ fontSize: 12 }}>{open ? "свернуть ▴" : "подробнее ▾"}</span>
      </div>
      {open && (
        <div style={{ marginTop: 8 }}>
          {lockFilled && canEdit && <div className={`lp-lock${locked ? "" : " open"}`}>
            {locked ? <span>Заполненные поля защищены от правки. Пустые поля можно заполнить, добавить документ, скан или счёт.</span>
              : <span>Режим изменения: заполненные поля открыты. Изменения попадут в историю, проверка юриста снимется.</span>}
            {canChangeFilled ? <button type="button" className="btn ghost" onClick={() => { if (!locked) { setF(p); setDirty(false); } setUnlocked(!unlocked); }}>{locked ? "Изменить" : "Завершить изменение"}</button>
              : <span className="muted">Изменить заполненное могут ЗГД, ФД, юрист или КД.</span>}
          </div>}
          <div className="grid cols-3">
            {inp("title", "Название профиля", "Головной офис / Филиал …")}
            <label className="f">Тип контрагента<select value={f.kind} disabled={ro(p.kind)} onChange={(e) => set({ kind: e.target.value })}>{Object.entries(dicts.profile_kinds).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
            <label className="f">Страна / по умолчанию<div className="row"><input style={{ width: 70 }} value={f.country} disabled={ro(p.country)} onChange={(e) => set({ country: e.target.value.toUpperCase() })} />
              <label className="row" style={{ fontSize: 12 }}><input type="checkbox" checked={f.is_default} disabled={ro(p.is_default)} onChange={(e) => set({ is_default: e.target.checked })} /> подставлять в договоры</label></div></label>
          </div>
          <div className="muted" style={{ fontSize: 11, letterSpacing: ".4px", textTransform: "uppercase", margin: "8px 0 2px" }}>Наименования</div>
          <div className="grid cols-3">
            <label className="f">Полное (RU)<input value={f.names.ru.full} disabled={ro(p.names?.ru?.full)} onChange={(e) => setName("ru", "full", e.target.value)} /></label>
            <label className="f">Краткое (RU)<input value={f.names.ru.short} disabled={ro(p.names?.ru?.short)} onChange={(e) => setName("ru", "short", e.target.value)} /></label>
            {inp("opf", "Организационно-правовая форма", "ООО / АО / Co., Ltd.")}
            <label className="f">Полное (EN)<input value={f.names.en.full} disabled={ro(p.names?.en?.full)} onChange={(e) => setName("en", "full", e.target.value)} /></label>
            <label className="f">Краткое (EN)<input value={f.names.en.short} disabled={ro(p.names?.en?.short)} onChange={(e) => setName("en", "short", e.target.value)} /></label>
            <label className="f">Наименование (中文)<input value={f.names.zh.full} disabled={ro(p.names?.zh?.full)} onChange={(e) => setName("zh", "full", e.target.value)} /></label>
          </div>
          <div className="muted" style={{ fontSize: 11, letterSpacing: ".4px", textTransform: "uppercase", margin: "8px 0 2px" }}>Регистрация</div>
          <div className="grid cols-3">
            {inp("tax_number", isRu ? "ИНН" : isCn ? "Единый код соц. кредита (统一社会信用代码)" : "Налоговый номер")}
            {isRu ? inp("kpp", "КПП") : inp("reg_number", isCn ? "Регистрационный номер (если отличается)" : "Регистрационный номер")}
            {isRu && inp("reg_number", "ОГРН / ОГРНИП")}
            {inp("legal_address", "Юридический адрес")}{inp("actual_address", isCn ? "Адрес (中文)" : "Фактический адрес")}{inp("postal_address", "Почтовый адрес")}
            {(dicts.country_fields[f.kind] || []).map((cf) => <label key={cf.key} className="f">{cf.title}<input value={f.extra[cf.key] || ""} disabled={ro((p.extra || {})[cf.key])} onChange={(e) => set({ extra: { ...f.extra, [cf.key]: e.target.value } })} /></label>)}
          </div>
          <div className="muted" style={{ fontSize: 11, letterSpacing: ".4px", textTransform: "uppercase", margin: "8px 0 2px" }}>Руководитель и подписант</div>
          <div className="grid cols-3">
            {inp("director", isCn ? "Законный представитель / руководитель" : "Руководитель")}{inp("signatory_name", "ФИО подписанта")}{inp("signatory_position", "Должность подписанта")}
            {inp("signatory_basis", "Действует на основании", "Устава / доверенности № … от …")}
          </div>
          <div className="muted lp-sect">Телефон и почта организации — для договоров</div>
          <div className="grid cols-3">{inp("org_phone", "Телефон организации")}{inp("org_email", "Почта организации")}</div>
          <div className="muted" style={{ fontSize: 11, letterSpacing: ".4px", textTransform: "uppercase", margin: "8px 0 2px" }}>Доверенности и регистрационные документы</div>
          <table className="lp-scroll" style={{ fontSize: 12 }}><thead><tr><th>Доверенность: кому</th><th>№</th><th>Выдана</th><th>Действует до</th><th>Полномочия</th><th>Статус и контакт</th>{canEdit && <th />}</tr></thead>
            <tbody>{(f.powers_of_attorney || []).map((d, i) => <tr key={i}>
              {(["person", "number", "issued_on", "valid_until", "scope"] as const).map((k) => <td key={k}><input type={k.includes("_on") || k.includes("until") ? "date" : "text"} value={d[k] || ""} disabled={ro((p.powers_of_attorney || [])[i]?.[k])} style={{ width: k === "scope" ? 220 : k === "person" ? 180 : 120 }}
                onChange={(e) => set({ powers_of_attorney: f.powers_of_attorney.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)) })} /></td>)}
              <td className="lp-poa">{d.status === "expired" ? <span className="badge bad" title="полномочия по этой доверенности не действуют">истекла</span>
                : d.status === "active" ? <span className="badge ok">действует</span> : <span className="badge warn">срок не указан</span>}
                {f.contacts_readonly && <ContactPick clientId={p.owner_id} value={d.contact_id || ""} disabled={!canEdit}
                  onChange={(cid, name) => set({ powers_of_attorney: f.powers_of_attorney.map((x, j) => (j === i ? { ...x, contact_id: cid || null, person: x.person || name } : x)) })} />}</td>
              {canEdit && <td>{(!locked || !(p.powers_of_attorney || [])[i]) && <button className="btn ghost" style={{ padding: "0 6px" }} onClick={() => set({ powers_of_attorney: f.powers_of_attorney.filter((_, j) => j !== i) })}>×</button>}</td>}</tr>)}
              {canEdit && <tr><td colSpan={7}><button className="btn ghost" style={{ padding: "2px 8px", fontSize: 12 }} onClick={() => set({ powers_of_attorney: [...(f.powers_of_attorney || []), { person: "", number: "", issued_on: "", valid_until: "", scope: "" }] })}>+ доверенность</button></td></tr>}</tbody></table>
          <table className="lp-scroll" style={{ fontSize: 12, marginTop: 4 }}><thead><tr><th>Документ</th><th>№</th><th>Дата</th><th>Действует до</th><th>Скан</th>{canEdit && <th />}</tr></thead>
            <tbody>{(f.documents || []).map((d, i) => <tr key={d.id || i}>
              {(["title", "number", "issued_on", "valid_until"] as const).map((k) => <td key={k}><input type={k.includes("_on") || k.includes("until") ? "date" : "text"} value={d[k] || ""} disabled={ro(od(d.id)?.[k])} style={{ width: k === "title" ? 240 : 120 }}
                onChange={(e) => set({ documents: f.documents.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)) })} /></td>)}
              <td style={{ whiteSpace: "nowrap" }}>{d.file ? <><a href={`/api/legal/profiles/${p.id}/documents/${d.file.id}`} target="_blank" rel="noreferrer">{d.file.name}</a><span className="muted"> · {Math.max(1, Math.round(d.file.size / 1024))} КБ</span>
                  {canEdit && !locked && <button className="btn ghost" style={{ padding: "0 6px", marginLeft: 4 }} title="убрать файл" onClick={() => api.del(`/api/legal/profiles/${p.id}/documents/${d.file!.id}`).then(onSaved).catch((e) => onMsg((e as Error).message))}>×</button>}</>
                : canEdit && d.id ? <label className="btn ghost" style={{ padding: "1px 8px", fontSize: 11, cursor: "pointer" }}>приложить<input type="file" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.docx,.zip" style={{ display: "none" }}
                  onChange={(e) => { const fl = e.target.files?.[0]; if (fl) api.upload(`/api/legal/profiles/${p.id}/documents`, fl, { doc_id: d.id!, title: d.title }).then(onSaved).catch((er) => onMsg((er as Error).message)); e.target.value = ""; }} /></label>
                : canEdit ? <span className="muted" title="сначала сохраните профиль">после сохранения</span> : <span className="muted">—</span>}</td>
              {canEdit && <td>{(!locked || !od(d.id)) && <button className="btn ghost" style={{ padding: "0 6px" }} onClick={() => set({ documents: f.documents.filter((_, j) => j !== i) })}>×</button>}</td>}</tr>)}
              {canEdit && <tr><td colSpan={6}><div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                <button className="btn ghost" style={{ padding: "2px 8px", fontSize: 12 }} onClick={() => set({ documents: [...(f.documents || []), { id: crypto.randomUUID().replace(/-/g, ""), title: "", number: "", issued_on: "", valid_until: "" }] })}>+ документ (устав, свидетельство, лицензия…)</button>
                <label className="btn ghost" style={{ padding: "2px 8px", fontSize: 12, cursor: "pointer" }} title="загрузить скан — строка документа создастся по имени файла">+ скан файлом<input type="file" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.docx,.zip" style={{ display: "none" }}
                  onChange={(e) => { const fl = e.target.files?.[0]; if (fl) api.upload(`/api/legal/profiles/${p.id}/documents`, fl, {}).then(onSaved).catch((er) => onMsg((er as Error).message)); e.target.value = ""; }} /></label></div></td></tr>}</tbody></table>
          {f.contacts_readonly ? <ClientLegalContacts clientId={p.owner_id} legacy={f.contacts || []} /> : <>
          <div className="muted" style={{ fontSize: 11, letterSpacing: ".4px", textTransform: "uppercase", margin: "8px 0 2px" }}>Контактные лица</div>
          <table className="lp-scroll" style={{ fontSize: 12 }}><tbody>{(f.contacts || []).map((c, i) => <tr key={i}>
            {(["name", "position", "phone", "email"] as const).map((k) => <td key={k}><input placeholder={{ name: "имя", position: "должность", phone: "телефон", email: "e-mail" }[k]} value={c[k] || ""} disabled={ro((p.contacts || [])[i]?.[k])} style={{ width: 170 }}
              onChange={(e) => set({ contacts: f.contacts.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)) })} /></td>)}
            {canEdit && <td>{(!locked || !(p.contacts || [])[i]) && <button className="btn ghost" style={{ padding: "0 6px" }} onClick={() => set({ contacts: f.contacts.filter((_, j) => j !== i) })}>×</button>}</td>}</tr>)}
            {canEdit && <tr><td colSpan={5}><button className="btn ghost" style={{ padding: "2px 8px", fontSize: 12 }} onClick={() => set({ contacts: [...(f.contacts || []), { name: "", position: "", phone: "", email: "" }] })}>+ контакт</button></td></tr>}</tbody></table>
          </>}
          <label className="f" style={{ marginTop: 6 }}>Комментарий юриста<textarea rows={2} value={f.lawyer_comment} disabled={!canEdit && !canCheck} onChange={(e) => set({ lawyer_comment: e.target.value })} /></label>
          <div className="row" style={{ marginTop: 8, gap: 6, flexWrap: "wrap" }}>
            {canEdit && <button className="btn" disabled={!dirty} onClick={save}>Сохранить профиль</button>}
            {canEdit && isRu && !locked && <button className="btn secondary" title="заполнить наименования, ОГРН, КПП, адрес и руководителя из ЕГРЮЛ/ЕГРИП по ИНН" disabled={!/^\d{10}$|^\d{12}$/.test(f.tax_number)} onClick={() => fillByInn()}>Заполнить по ИНН</button>}
            <a className="btn ghost" href={`/api/legal/profiles/${p.id}/card`} title="карточка компании с реквизитами и счетами — DOCX для отправки контрагенту">Карточка DOCX</a>
            <a className="btn ghost" href={`/api/legal/profiles/${p.id}/card?fmt=pdf`} target="_blank" rel="noreferrer">Карточка PDF</a>
            {canCheck && <>
              <button className="btn secondary" onClick={() => api.post(`/api/legal/profiles/${p.id}/check`, { status: "checked", comment: f.lawyer_comment }).then(onSaved).catch((e) => onMsg((e as Error).message))}>Проверен юристом</button>
              <button className="btn ghost" style={{ color: "var(--bad)" }} onClick={() => api.post(`/api/legal/profiles/${p.id}/check`, { status: "issues", comment: f.lawyer_comment }).then(onSaved).catch((e) => onMsg((e as Error).message))}>Есть замечания</button></>}
            {canEdit && p.is_active && !locked && <button className="btn ghost" style={{ marginLeft: "auto", color: "var(--muted)", borderColor: "var(--line)" }} onClick={async () => { if ((await askConfirm("Перевести профиль в архив? В новые договоры он подставляться не будет."))) api.put(`/api/legal/profiles/${p.id}`, { is_active: false, is_default: false }).then(onSaved).catch((e) => onMsg((e as Error).message)); }}>в архив</button>}
            {canDelete && <button className="btn ghost" style={{ color: "var(--bad)", marginLeft: p.is_active && canEdit ? 0 : "auto" }} title="только ЗГД; профиль, использованный в пакетах или реквизитах контракта, удалить нельзя"
              onClick={async () => { if ((await askConfirm(`Удалить профиль «${p.title || "без названия"}» вместе со счетами и сканами? Действие необратимо.`))) api.del<{ message: string }>(`/api/legal/profiles/${p.id}`).then((r) => { onSaved(); onMsg(r.message); }).catch((e) => onMsg((e as Error).message)); }}>Удалить</button>}
          </div>
          {branches.length > 0 && <div style={{ fontSize: 12, marginTop: 6 }}><span className="muted">Филиалы в реестре — подставить вместо головной: </span>
            {branches.map((b) => <button key={b.kpp} className="btn ghost" style={{ padding: "1px 8px", fontSize: 11, marginRight: 4 }} title={b.address} onClick={() => fillByInn(b.kpp)}>{b.name} · КПП {b.kpp}</button>)}
            <button className="btn ghost" style={{ padding: "1px 8px", fontSize: 11, color: "var(--muted)", borderColor: "var(--line)" }} onClick={() => setBranches([])}>скрыть</button></div>}
          <div className="row" style={{ justifyContent: "space-between", margin: "12px 0 4px" }}>
            <b style={{ fontSize: 13 }}>Банковские реквизиты <span className="muted" style={{ fontWeight: 400 }}>· {p.banks.length || "нет"}</span></b>
            {canEdit && <button className="btn add" style={{ padding: "3px 10px", fontSize: 12 }} onClick={() => setNewBank({ ...EMPTY_BANK, currency: isRu ? "RUB" : isCn ? "CNY" : "USD", country: f.country })}>Счёт</button>}
          </div>
          {newBank && (
            <div style={{ border: "1px dashed var(--info)", borderRadius: 8, padding: 10, marginBottom: 6 }}>
              <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
                {(["title", "currency", "country", "beneficiary", "bank_name", "bank_address", "account", "bik", "swift", "corr_account", "corr_bank", "purpose"] as const).map((k) => (
                  <label key={k} className="f">{FIELD_T[k] ? FIELD_T[k][0].toUpperCase() + FIELD_T[k].slice(1) : k}<input style={{ width: k === "currency" ? 60 : k === "country" ? 70 : ["bank_name", "bank_address", "beneficiary", "purpose"].includes(k) ? 220 : 150 }} value={String(newBank[k] ?? "")} onChange={(e) => setNewBank({ ...newBank, [k]: e.target.value })} /></label>))}
              </div>
              <div className="row" style={{ marginTop: 6, gap: 6 }}>
                <button className="btn" disabled={!newBank.bank_name && !newBank.account} onClick={() => api.post(`/api/legal/profiles/${p.id}/banks`, newBank).then(() => { setNewBank(null); onSaved(); }).catch((e) => onMsg((e as Error).message))}>Добавить счёт</button>
                <button className="btn ghost" onClick={() => setNewBank(null)}>Отмена</button></div>
            </div>)}
          {p.banks.map((b) => <BankCard key={b.id} b={b} canEdit={canEdit} canVerify={canVerify} onSaved={onSaved} onMsg={onMsg} locked={locked} />)}
          <History items={p.history} />
        </div>)}
    </div>);
}

export default function LegalProfileBlock({ ownerKind, ownerId, title = "Юридический профиль" }: { ownerKind: "client" | "factory" | "own"; ownerId: string; title?: string }) {
  const [data, setData] = useState<Resp | null>(null);
  const [dicts, setDicts] = useState<Dicts | null>(null);
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const load = () => api.get<Resp>(`/api/legal/profiles?owner_kind=${ownerKind}&owner_id=${ownerId}`).then((r) => { setData(r); if (open === null && r.items.length === 1) setOpen(r.items[0].id); })
    .catch((e) => { if ((e as { status?: number }).status === 403) setDenied(true); else setMsg((e as Error).message); });
  useEffect(() => { setOpen(null); load(); }, [ownerKind, ownerId]);
  const [site, setSite] = useState<{card:{country:string;site:string};pending:{deal:string;number:string;model:string;values:{site:string;country:string}}[]}>();
  useEffect(() => {
    let active = true;
    setSite(undefined);
    if (ownerKind === "factory") api.get<NonNullable<typeof site>>("/api/technical-sites/" + ownerId)
      .then(x => { if (active) setSite(x); }).catch(e => { if (active) setMsg(e.message); });
    return () => { active = false; };
  }, [ownerKind, ownerId]);
  const loadDicts = () => api.get<Dicts>("/api/legal/dictionaries").then(setDicts).catch((e) => setMsg((e as Error).message));   // D-220: не молча
  useEffect(() => { loadDicts(); }, []);
  if (denied) return null;
  if (!data || !dicts) return msg ? <ErrorState title="Не удалось загрузить юридический профиль" hint={msg} onRetry={() => { setMsg(""); load(); loadDicts(); }} /> : <Loading card text="Загрузка юридического профиля…" />;
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <h2 style={{ margin: 0 }}>{title} <span className="muted" style={{ fontWeight: 400, fontSize: 13 }}>· {data.items.filter((p) => p.is_active).length || "нет"}</span></h2>
        {data.can_edit && <button className="btn add" onClick={() => api.post<Profile>("/api/legal/profiles", { owner_kind: ownerKind, owner_id: ownerId, title: "Новый профиль", kind: data.items[0]?.kind || "other", country: data.items[0]?.country || "RU" })
          .then((p) => { setOpen(p.id); load(); }).catch((e) => setMsg((e as Error).message))}>Профиль</button>}
      </div>
      <p className="muted" style={{ margin: "4px 0 8px", fontSize: 12 }}>Юрлицо, регистрация, адреса, подписант и доверенности, банковские реквизиты со статусом и подтверждением. Профиль «по умолчанию» подставляется в договоры; первый профиль создан из карточки автоматически.</p>
      {site && <div className="alert info"><b>Производственная площадка</b> · {site.card.country} · {site.card.site || "Уточнить"}
        {site.pending.map((x,i) => <p key={i}>Не подтверждено · {x.values.country} · {x.values.site} ·
          <a href={"/deals/" + x.deal + "?tab=technique"}> Проверка ЗГД: {x.number} · {x.model}</a></p>)}</div>}
      {msg && <div className="muted" style={{ fontSize: 12 }}>{msg}</div>}
      {data.items.map((p) => <ProfileCard key={p.id} p={p} dicts={dicts} canEdit={data.can_edit} canCheck={data.can_check} canVerify={data.can_verify_bank} canDelete={!!data.can_delete} onSaved={load} onMsg={setMsg} lockFilled={!!data.lock_filled} canChangeFilled={data.can_change_filled !== false} open={open === p.id} onToggle={() => setOpen(open === p.id ? null : p.id)} />)}
    </div>);
}

/** D-189: контакты клиента с юридическими ролями — из единого справочника (правка — в карточке клиента, «Контактные лица»). */
function ClientLegalContacts({ clientId, legacy }: { clientId: string; legacy: { name: string; position: string; phone: string; email: string }[] }) {
  type C = { id: string; full_name: string; position: string; work_phone: string; work_email: string; roles_titles: string[] };
  const [items, setItems] = useState<C[] | null>(null);
  useEffect(() => { api.get<{ items: C[] }>(`/api/clients/contacts?client_id=${clientId}&role=legal_any`).then((r) => setItems(r.items)).catch(() => setItems(null)); }, [clientId]);
  return (
    <div className="lp-contacts">
      <div className="muted lp-sect">Контакты с юридическими ролями</div>
      {items === null ? <p className="muted">Нет доступа к контактам клиента.</p>
        : items.length === 0 ? <p className="muted">Контактов с юридическими ролями нет. Роли («Руководитель», «Представитель по доверенности», «Договоры и документы»…) назначаются в карточке клиента.</p>
        : <ul className="lp-list">{items.map((c) => <li key={c.id}><b>{c.full_name}</b>{c.position && <span className="muted"> · {c.position}</span>} {c.roles_titles.map((t) => <span key={t} className="badge">{t}</span>)}
          <div className="muted">{[c.work_phone, c.work_email].filter(Boolean).join(" · ")}</div></li>)}</ul>}
      <a href={`/legal?tab=counterparties&type=clients&client=${clientId}`}>Открыть контакты в карточке клиента</a>
      {legacy.length > 0 && <details className="lp-legacy"><summary className="muted">прежний список профиля · {legacy.length} — только просмотр</summary>
        <ul className="lp-list">{legacy.map((c, i) => <li key={i}>{c.name}{c.position && ` · ${c.position}`}<div className="muted">{[c.phone, c.email].filter(Boolean).join(" · ")}</div></li>)}</ul></details>}
    </div>);
}

function ContactPick({ clientId, value, disabled, onChange }: { clientId: string; value: string; disabled: boolean; onChange: (id: string, name: string) => void }) {
  const [opts, setOpts] = useState<{ id: string; full_name: string }[]>([]);
  useEffect(() => { api.get<{ items: { id: string; full_name: string }[] }>(`/api/clients/contacts?client_id=${clientId}&role=poa`).then((r) => setOpts(r.items)).catch(() => setOpts([])); }, [clientId]);
  return <select aria-label="Контакт-представитель" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value, opts.find((o) => o.id === e.target.value)?.full_name || "")}>
    <option value="">— контакт не выбран —</option>{opts.map((o) => <option key={o.id} value={o.id}>{o.full_name}</option>)}</select>;
}
