import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";

/** D-263: договор из назначения платежа в строке выписки — найден, похож, нет в реестре; решения «Да / Нет», «Внести сейчас»,
 *  «Позже», «Это не договор». Без решения при проведении договор вносится сам с отметкой «не подтверждён». */
export type CBrief = { id: string; number: string; cp_number: string; signed_on: string | null; unconfirmed: boolean; url: string };
export type RowContract = { status: "found" | "maybe" | "missing"; ref: { number: string; on: string | null; raw?: string }; contract?: CBrief;
  candidates?: CBrief[]; why?: string; choice?: "link" | "create" | "later" | "not_contract" } | null;

const day = (s?: string | null) => (s ? new Date(s).toLocaleDateString("ru-RU") : "");
const refText = (r: { number: string; on: string | null }) => `№ ${r.number || "—"}${r.on ? ` от ${day(r.on)}` : ""}`.replace("№ — от", "от");
const KINDS_IN: [string, string][] = [["client_supply", "поставка ГШО"], ["client_parts", "запасные части"], ["client_service", "сервис"], ["other", "прочий"]];
const KINDS_OUT: [string, string][] = [["supplier", "поставщик / завод"], ["logistics", "перевозка"], ["customs", "таможенный брокер"], ["works", "подряд"],
  ["services", "услуги"], ["lease", "аренда"], ["other", "прочий"]];

export default function StatementContract({ importId, n, direction, c, preview, onChanged }:
  { importId: string; n: number; direction: string; c: RowContract; preview: boolean; onChanged: (imp: unknown, msg?: string) => void }) {
  const [form, setForm] = useState(false);
  const [v, setV] = useState({ number: c?.ref.number || "", signed_on: c?.ref.on || "", kind: "", subject: "" });
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!c) return null;
  const choose = (action: string, contract_id?: string) => {
    setBusy(true); setErr("");
    api.post(`/api/finance/imports/${importId}/rows/${n}/contract`, { action, contract_id }).then((x) => onChanged(x)).catch((e) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  const create = () => {
    setBusy(true); setErr("");
    const extra: Record<string, string> = { number: v.number, kind: v.kind, subject: v.subject };
    if (v.signed_on) extra.signed_on = v.signed_on;
    api.upload<{ created_contract: { number: string; cp_number: string; unconfirmed: boolean; missing: string[] } }>(`/api/finance/imports/${importId}/rows/${n}/contract/create`, file, extra)
      .then((x) => { setForm(false); const cc = x.created_contract;
        onChanged(x, `Договор ${cc.cp_number || cc.number} внесён в реестр` + (cc.unconfirmed ? ` — не подтверждён${cc.missing.length ? `, не хватает: ${cc.missing.join(", ")}` : ""}` : " и подтверждён")); })
      .catch((e) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  const link = (b: CBrief) => <Link to={b.url}>{b.number}{b.cp_number ? ` (№ ${b.cp_number}${b.signed_on ? ` от ${day(b.signed_on)}` : ""})` : ""}</Link>;
  return (
    <div className="stc" onClick={(e) => e.stopPropagation()}>
      {c.status === "found" && c.contract && <div><span className="stc-tag ok">договор</span> {link(c.contract)}{c.contract.unconfirmed && <span className="muted"> · не подтверждён</span>}
        {preview && c.choice && <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => choose("clear")}>Отменить выбор</button>}</div>}
      {c.status === "maybe" && <div>
        <span className="stc-tag warn">похоже</span> в выписке {refText(c.ref)}; в реестре — {c.why}:
        {(c.candidates || []).map((x) => <div key={x.id} className="stc-row">{link(x)}
          {preview && <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => choose("link", x.id)}>Да, это он</button>}</div>)}
        {preview && <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => setForm(true)}>Нет — внести новый</button>}</div>}
      {c.status === "missing" && <div>
        <span className="stc-tag bad">нет в реестре</span> Договор {refText(c.ref)}
        {c.choice === "later" && <span className="muted"> · при проведении внесётся с отметкой «не подтверждён», ответственному — напоминание</span>}
        {c.choice === "not_contract" && <span className="muted"> · отмечено «это не договор»</span>}
        {!c.choice && preview && <span className="muted"> · если не решить — внесётся при проведении с отметкой «не подтверждён»</span>}
        {preview && !form && <div className="stc-acts">
          <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => setForm(true)}>Внести сейчас</button>
          {c.choice !== "later" && <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => choose("later")}>Позже</button>}
          {c.choice !== "not_contract" && <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => choose("not_contract")}>Это не договор</button>}
          {c.choice && <button type="button" className="btn ghost stc-btn" disabled={busy} onClick={() => choose("clear")}>Отменить</button>}
        </div>}</div>}
      {form && preview && <div className="sc-form stc-form" role="group" aria-label="Договор из выписки">
        <div className="stc-grid">
          <label>Номер договора<input value={v.number} onChange={(e) => setV({ ...v, number: e.target.value })} /></label>
          <label>Дата<input type="date" value={v.signed_on} onChange={(e) => setV({ ...v, signed_on: e.target.value })} /></label>
          <label>Вид<select value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value })}><option value="">определить автоматически</option>
            {(direction === "out" ? KINDS_OUT : KINDS_IN).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        </div>
        <label>Предмет договора<input value={v.subject} placeholder="например: поставка ковша ЭКГ-10" onChange={(e) => setV({ ...v, subject: e.target.value })} /></label>
        <label>Подписанный скан<input type="file" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff" onChange={(e) => setFile(e.target.files?.[0] || null)} /></label>
        <div className="muted sc-hint">Контрагент — по ИНН из выписки. Со сканом и предметом договор подтверждается сразу, если вы юрист, ЗГД или ответственный; иначе — ждёт подтверждения.</div>
        {err && <div className="fi-err">{err}</div>}
        <div className="sc-acts">
          <button type="button" className="btn primary" disabled={busy || (!v.number.trim() && !v.signed_on)} onClick={create}>{busy ? "Сохраняю…" : "Внести в реестр"}</button>
          <button type="button" className="btn ghost" onClick={() => setForm(false)}>Отмена</button>
        </div>
      </div>}
      {err && !form && <div className="fi-err">{err}</div>}
    </div>);
}

/** Отметка договора у банковской операции (список операций). */
export function TxContract({ c }: { c: { id: string; number: string; cp_number: string; unconfirmed: boolean; url: string } | null | undefined }) {
  if (!c) return null;
  return <div className="stc"><span className="stc-tag ok">договор</span> <Link to={c.url} onClick={(e) => e.stopPropagation()}>{c.cp_number ? `№ ${c.cp_number}` : c.number}</Link>
    {c.unconfirmed && <span className="muted"> · не подтверждён</span>}</div>;
}
