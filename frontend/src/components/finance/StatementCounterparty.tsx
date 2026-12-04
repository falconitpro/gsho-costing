import { useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../../api";

/** D-262: контрагент банковской операции по ИНН. Есть в справочнике — ссылка на карточку; нет — «+ Новый контрагент»
 *  с ИНН и наименованием из выписки: клиент (по умолчанию для поступлений) или поставщик (для списаний). */
export type CpMatch = { kind: "client" | "factory"; id: string; name: string; url: string; pending?: boolean; archived?: boolean } | null;
type Found = { inn: string; name: string; full_name: string; kpp: string; ogrn: string; address: string; director: string; status: string; okved: string };

/** Наименование из выписки без приписки «(ИНН …)» и префикса «ИНН …». */
export const cleanName = (s: string) => (s || "").replace(/\(?\s*ИНН[\s:№]*\d{10,12}\s*\)?/gi, "").replace(/\s{2,}/g, " ").trim();

export function CpBadge({ m }: { m: CpMatch }) {
  if (!m) return null;
  return <div className="sc-match">
    <span className="sc-kind">{m.kind === "client" ? "клиент" : "поставщик"}</span> <Link to={m.url}>{m.name}</Link>
    {m.pending && <span className="muted"> · ждёт утверждения КД/ЗГД</span>}{m.archived && <span className="muted"> · в архиве</span>}</div>;
}

export default function NewCounterparty({ inn, name, direction, canClient, onCreated }:
  { inn: string; name: string; direction: string; canClient: boolean; onCreated: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<"client" | "factory">(direction === "out" || !canClient ? "factory" : "client");
  const [v, setV] = useState({ inn, name: cleanName(name), full_name: "", kpp: "", ogrn: "", address: "", director: "", legal_status: "", okved: "" });
  const [reg, setReg] = useState<Found | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const innOk = /^\d{10}$|^\d{12}$/.test(v.inn.trim());
  const lookup = async () => {
    setBusy(true); setMsg("");
    try {
      const url = kind === "client" ? `/api/refs/clients/lookup?inn=${v.inn.trim()}` : `/api/refs/factories/lookup?inn=${v.inn.trim()}`;
      const r = await api.get<{ results: Found[]; existing_client_id?: string | null; existing_factory_id?: string | null }>(url);
      if (r.existing_client_id || r.existing_factory_id) { setMsg("Контрагент с этим ИНН уже есть в справочнике — обновите выписку"); return; }
      const f = r.results[0];
      if (!f) { setMsg("В реестре по этому ИНН ничего не найдено — проверьте наименование и сохраните"); return; }
      setReg(f);
      setV({ ...v, name: f.name || v.name, full_name: f.full_name, kpp: f.kpp, ogrn: f.ogrn, address: f.address, director: f.director, legal_status: f.status, okved: f.okved });
      setMsg(`Реквизиты из реестра: ${f.name}${f.status && f.status !== "ACTIVE" ? " — внимание: организация не действующая" : ""}`);
    } catch (e) {
      setMsg((e as ApiError).status === 503 ? "Источник реквизитов не подключён — сохраните с наименованием из выписки" : (e as Error).message);
    } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true); setMsg("");
    try {
      if (kind === "client") {
        await api.post("/api/refs/clients", { ...v, inn: v.inn.trim(), name: v.name.trim(), registry: reg || {} });
        onCreated(`Клиент «${v.name.trim()}» заведён — операции с ИНН ${v.inn.trim()} связаны с ним`);
      } else {
        await api.post("/api/refs/factories", { name: v.name.trim(), short_name: v.name.trim(), inn: v.inn.trim(), kpp: v.kpp, ogrn: v.ogrn, address: v.address,
          country: "RU", default_currency: "RUB" });
        onCreated(`Поставщик «${v.name.trim()}» заведён — операции с ИНН ${v.inn.trim()} связаны с ним`);
      }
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
      </div>
      <label>ИНН<input value={v.inn} inputMode="numeric" maxLength={12} onChange={(e) => { setV({ ...v, inn: e.target.value.replace(/\D/g, "") }); setReg(null); }} /></label>
      <label>Наименование<input value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></label>
      {kind === "factory" && <div className="muted sc-hint">Новый поставщик ждёт утверждения КД или ЗГД; связь с операциями по ИНН работает сразу.</div>}
      {msg && <div className="muted sc-hint" role="status">{msg}</div>}
      <div className="sc-acts">
        <button type="button" className="btn ghost" disabled={!innOk || busy} onClick={lookup}>Из реестра</button>
        <button type="button" className="btn primary" disabled={!innOk || !v.name.trim() || busy} onClick={save}>{busy ? "Сохраняю…" : "Завести"}</button>
        <button type="button" className="btn ghost" onClick={() => setOpen(false)}>Отмена</button>
      </div>
    </div>);
}
