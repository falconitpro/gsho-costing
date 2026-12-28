import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";
import { lookupInn } from "../OtherCounterparties";

/** D-262/D-265: контрагент банковской операции по ИНН. Есть в справочнике — ссылка на карточку; нет — «+ Новый контрагент»:
 *  клиент, поставщик или прочий контрагент с группой (подсказка — по назначению платежа). Реквизиты подставляются по ИНН сразу
 *  при открытии формы. Если ИНН в выписке не было — его можно ввести: он запишется в строку выписки (операцию) и свяжет её с карточкой. */
export type CpMatch = { kind: "client" | "factory" | "other" | "own"; foreign?: boolean; review?: boolean; id: string; name: string; url: string; pending?: boolean; archived?: boolean; group_title?: string } | null;
type Group = { key: string; title: string };
type Kind = "client" | "factory" | "other";

/** Наименование из выписки без приписки «(ИНН …)», «ИНН/КПП …» и префикса «ИНН …». */
export const cleanName = (s: string) => (s || "").replace(/\(?\s*ИНН(?:\s*\/\s*КПП)?[\s:№]*\d{10,12}(?:\s*\/\s*\d{9})?\s*\)?/gi, "").replace(/\s{2,}/g, " ").trim();

const KIND_TITLE: Record<Kind, string> = { client: "клиент", factory: "поставщик", other: "прочий" };

export function CpBadge({ m }: { m: CpMatch }) {
  if (!m) return null;
  if (m.kind === "own") return <div className="sc-match"><span className="sc-kind">компания группы</span> {m.name}</div>;
  return <div className="sc-match">
    <span className="sc-kind">{m.foreign ? "иностранный контрагент" : m.kind === "other" ? m.group_title || "прочий" : KIND_TITLE[m.kind]}</span> <Link to={m.url}>{m.name}</Link>
    {m.pending && <span className="muted"> · ждёт утверждения КД/ЗГД</span>}{m.archived && <span className="muted"> · в архиве</span>}{m.review && <span className="muted"> · проверить</span>}</div>;
}

let groupsCache: Group[] | null = null;

export default function NewCounterparty({ inn, name, direction, canClient, groupHint, onSetInn, onCreated }:
  { inn: string; name: string; direction: string; canClient: boolean; groupHint?: string; onSetInn?: (inn: string) => Promise<unknown>; onCreated: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const hinted = groupHint && groupHint !== "other";
  const [kind, setKind] = useState<Kind>(hinted ? "other" : direction === "out" || !canClient ? "factory" : "client");
  const [group, setGroup] = useState(groupHint || "other");
  const [groups, setGroups] = useState<Group[]>(groupsCache || []);
  const [v, setV] = useState({ inn, name: cleanName(name), full_name: "", kpp: "", ogrn: "", address: "", director: "", legal_status: "", okved: "" });
  const [reg, setReg] = useState<Record<string, unknown> | null>(null);
  const [existing, setExisting] = useState<{ name: string; url: string } | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const innOk = /^\d{10}$|^\d{12}$/.test(v.inn.trim());
  useEffect(() => {
    if (open && !groupsCache) api.get<{ items: Group[] }>("/api/refs/counterparties/groups").then((r) => { groupsCache = r.items; setGroups(r.items); }).catch(() => setGroups([]));
  }, [open]);
  const lookup = async (code: string) => {
    setBusy(true); setMsg("");
    const r = await lookupInn(code);
    setBusy(false); setMsg(r.message); setExisting(r.existing || null);
    const f = r.found;
    if (f && !r.existing) {
      setReg(f as unknown as Record<string, unknown>);
      setV((x) => ({ ...x, inn: code, name: f.name || x.name, full_name: f.full_name, kpp: f.kpp, ogrn: f.ogrn, address: f.address, director: f.director, legal_status: f.status, okved: f.okved }));
    }
  };
  // реквизиты по ИНН — сразу при открытии формы (ИНН из выписки)
  useEffect(() => { if (open && /^\d{10}$|^\d{12}$/.test(inn)) void lookup(inn); }, [open]);
  const linkExisting = async () => {   // ИНН уже есть в справочнике, а в выписке его не было — записать ИНН в строку
    if (!onSetInn) return;
    setBusy(true);
    try { await onSetInn(v.inn.trim()); onCreated(`Операции связаны с контрагентом «${existing?.name}» по ИНН ${v.inn.trim()}`); setOpen(false); }
    catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true); setMsg("");
    const code = v.inn.trim(), nm = v.name.trim();
    try {
      if (kind === "client") await api.post("/api/refs/clients", { ...v, inn: code, name: nm, registry: reg || {} });
      else if (kind === "factory") await api.post("/api/refs/factories", { name: nm, short_name: nm, inn: code, kpp: v.kpp, ogrn: v.ogrn, address: v.address, country: "RU", default_currency: "RUB" });
      else await api.post("/api/refs/counterparties", { ...v, group, inn: code, name: nm, registry: reg || {} });
      if (code && code !== inn && onSetInn) await onSetInn(code);   // ИНН введён вручную — записать его в строку выписки (операцию)
      onCreated(`${kind === "client" ? "Клиент" : kind === "factory" ? "Поставщик" : "Контрагент"} «${nm}» заведён${code ? ` — операции с ИНН ${code} связаны с ним` : ""}`);
      setOpen(false);
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  if (!open) return <button type="button" className="btn ghost sc-add" onClick={() => setOpen(true)}
    title={inn ? `В справочнике нет контрагента с ИНН ${inn}` : "В выписке нет ИНН — укажите его, чтобы связать операции"}>+ Новый контрагент</button>;
  return (
    <div className="sc-form" role="group" aria-label="Новый контрагент">
      <div className="sc-kinds">
        {canClient && <label><input type="radio" checked={kind === "client"} onChange={() => setKind("client")} /> клиент</label>}
        <label><input type="radio" checked={kind === "factory"} onChange={() => setKind("factory")} /> поставщик</label>
        <label><input type="radio" checked={kind === "other"} onChange={() => setKind("other")} /> прочий</label>
      </div>
      {kind === "other" && <label>Группа<select value={group} onChange={(e) => setGroup(e.target.value)}>{(groups.length ? groups : [{ key: group, title: "…" }]).map((g) => <option key={g.key} value={g.key}>{g.title}</option>)}</select></label>}
      <label>ИНН<span className="sc-hint-row">
        <input value={v.inn} inputMode="numeric" maxLength={12} onChange={(e) => { setV({ ...v, inn: e.target.value.replace(/\D/g, "") }); setReg(null); setExisting(null); }} />
        <button type="button" className="btn ghost" disabled={!innOk || busy} onClick={() => lookup(v.inn.trim())}>{busy ? "Ищу…" : "Заполнить по ИНН"}</button></span></label>
      <label>Наименование<input value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></label>
      {(v.kpp || v.address || v.director) && <div className="muted sc-hint">{[v.kpp && `КПП ${v.kpp}`, v.ogrn && `ОГРН ${v.ogrn}`, v.director, v.address].filter(Boolean).join(" · ")}</div>}
      {kind === "factory" && <div className="muted sc-hint">Новый поставщик ждёт утверждения КД или ЗГД; связь с операциями по ИНН работает сразу.</div>}
      {msg && <div className="muted sc-hint" role="status">{msg}{existing && <> — <Link to={existing.url}>открыть карточку</Link></>}</div>}
      <div className="sc-acts">
        {existing ? (onSetInn && v.inn.trim() !== inn && <button type="button" className="btn primary" disabled={busy} onClick={linkExisting}>Связать операции с ним</button>)
          : <button type="button" className="btn primary" disabled={!v.name.trim() || (kind !== "other" && !innOk) || busy} onClick={save}>{busy ? "Сохраняю…" : "Завести"}</button>}
        <button type="button" className="btn ghost" onClick={() => setOpen(false)}>Отмена</button>
      </div>
    </div>);
}
