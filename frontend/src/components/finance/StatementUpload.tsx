import { useRef, useState, type ReactNode } from "react";
import { api, ApiError, fmtDate, fmtMoney, newKey } from "../../api";
import { askConfirm } from "../Dialogs";

/** D-345: одно поле «Выписки». Файлы из любых банков — разом; счёт, банк и компанию CRM берёт по номеру счёта из файла.
 *  Не нашлось точного совпадения — счёт выбирает человек. До подтверждения ничего не проводится. */
type Sum = { count: number; in: string; out: string };
export type StatementSummary = Record<"total" | "valid" | "duplicate" | "review" | "error", Sum>;
export type StatementAccount = { id: string; title: string; currency: string; legal_entity: string; bank_name: string; account_masked: string };
type Done = { created?: number; undecided?: number };
type Imp = { id: string; status: string; account_id: string; summary: StatementSummary; result: Done; mapping: { warnings?: string[] } };
type Item = { status: "ready" | "empty" | "no_account" | "unknown" | "choose" | "error"; message?: string; number?: string; account_masked?: string; bank?: string; company?: string;
  currency?: string; from?: string; to?: string; account_id?: string; bank_profile_id?: string; legal_entity_id?: string; options?: string[]; import_id?: string; summary?: StatementSummary; warnings?: string[] };
type Row = Item & { key: string; file: File; confirmKey: string; done?: Done };
const text = (e: unknown) => (e instanceof ApiError && typeof e.detail === "string" ? e.detail : (e as Error).message);
const ACCEPT = ".txt,.csv,.xlsx,.xls,.xml,.sta,.940,.mt940";

export default function StatementUpload({ accounts, onDone, openForm }: { accounts: StatementAccount[]; onDone: () => void;
  openForm: (p: { importId?: string; file?: File; accountId?: string; number?: string; onDone: (i?: unknown) => void }) => ReactNode }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState("");
  const [busy, setBusy] = useState("");
  const [over, setOver] = useState(false);
  const [err, setErr] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const patch = (key: string, p: Partial<Row>) => setRows((all) => all.map((r) => (r.key === key ? { ...r, ...p } : r)));

  const add = async (files: File[]) => {
    if (!files.length || busy) return;
    setErr("");
    for (const file of files) {
      setBusy(`Разбираю ${file.name}…`);
      let items: Item[];
      try {
        const fd = new FormData();
        fd.append("file", file);
        items = (await api.form<{ items: Item[] }>("/api/finance/imports/upload", fd)).items;
      } catch (e) { items = [{ status: "error", message: text(e) }]; }
      const next = items.map((x) => ({ ...x, key: newKey(), confirmKey: newKey(), file }));
      setRows((all) => [...all.filter((r) => r.file.name !== file.name || r.done), ...next]);   // тот же файл ещё раз — вместо прежнего разбора
    }
    setBusy("");
  };
  /** Счёт выбран человеком или только что заведён — предпросмотр по нему. */
  const previewTo = async (r: Row, accountId: string) => {
    setBusy(`Разбираю ${r.file.name}…`); setErr("");
    const a = accounts.find((x) => x.id === accountId);
    const known: Partial<Row> = { account_id: accountId, ...(a ? { bank: a.bank_name || r.bank, company: a.legal_entity, currency: a.currency, account_masked: a.account_masked } : {}) };
    try {
      const fd = new FormData();
      fd.append("file", r.file); fd.append("account_id", accountId); fd.append("number", r.number || "");
      const b = await api.form<Imp>("/api/finance/imports/preview", fd);
      patch(r.key, { ...known, status: "ready", message: undefined, import_id: b.id, summary: b.summary, warnings: b.mapping.warnings });
    } catch (e) {   // заголовки таблицы не распознаны — открываем сопоставление колонок
      patch(r.key, { ...known, status: "choose", message: text(e) }); setOpen(r.key);
    } finally { setBusy(""); }
  };
  const createAccount = async (r: Row) => {
    if (!(await askConfirm(`Добавить в «Финансы» счёт ${r.account_masked} ${r.currency} — ${r.bank}, ${r.company}?`, { ok: "Добавить счёт" }))) return;
    setBusy("Добавляю счёт…");
    try {
      const a = await api.post<{ id: string }>("/api/finance/accounts", { legal_entity_id: r.legal_entity_id, bank_profile_id: r.bank_profile_id, title: "" });
      onDone();
      await previewTo(r, a.id);
    } catch (e) { setErr(text(e)); } finally { setBusy(""); }
  };
  const isClean = (r: Row) => r.status === "ready" && !r.done && !!r.summary && r.summary.valid.count > 0 && !r.summary.review.count && !r.summary.error.count && !(r.warnings || []).length;
  const clean = rows.filter(isClean);
  const cleanN = clean.reduce((n, r) => n + (r.summary?.valid.count || 0), 0);
  const loadAll = async () => {
    if (!(await askConfirm(`Загрузить и провести операций: ${cleanN}, счетов: ${clean.length}?`, { ok: "Загрузить" }))) return;
    setErr("");
    for (const r of clean) {
      setBusy(`Загружаю ${r.bank || r.file.name} ${r.account_masked || ""}…`);
      try { patch(r.key, { done: (await api.postIdem<Imp>(`/api/finance/imports/${r.import_id}/confirm`, {}, r.confirmKey)).result }); }
      catch (e) { setErr(`${r.file.name}: ${text(e)}`); }
    }
    setBusy(""); setOpen(""); onDone();
  };
  const shown = rows.filter((r) => r.status !== "empty"), empty = rows.filter((r) => r.status === "empty");
  const status = (r: Row) => {
    if (r.done) return <><span className="badge ok">загружено {r.done.created || 0}</span>{!!r.done.undecided && <span className="badge warn">не решено {r.done.undecided}</span>}</>;
    if (r.status !== "ready" || !r.summary) return <span className={r.status === "error" ? "su-err" : "su-msg"}>{r.message}</span>;
    const s = r.summary;
    return <>{s.valid.count > 0 && <span className="badge ok">к загрузке {s.valid.count}</span>}{s.duplicate.count > 0 && <span className="badge">уже есть {s.duplicate.count}</span>}
      {s.review.count > 0 && <span className="badge warn">возможный дубль {s.review.count}</span>}{s.error.count > 0 && <span className="badge bad">ошибки {s.error.count}</span>}
      {(r.warnings || []).length > 0 && <span className="badge warn">есть замечание</span>}</>;
  };
  const action = (r: Row) => {
    if (r.done || r.status === "error") return null;
    if (r.status === "ready") return <button className="btn ghost" onClick={() => setOpen(open === r.key ? "" : r.key)}>{open === r.key ? "Свернуть" : "Открыть"}</button>;
    if (r.status === "no_account") return <button className="btn secondary" disabled={!!busy} onClick={() => createAccount(r)}>Добавить счёт</button>;
    const list = r.options?.length ? accounts.filter((a) => r.options?.includes(a.id)) : accounts;
    return <select aria-label={`Счёт для файла ${r.file.name}`} value={r.account_id || ""} disabled={!!busy} onChange={(e) => e.target.value && previewTo(r, e.target.value)}>
      <option value="">— выберите счёт —</option>{list.map((a) => <option key={a.id} value={a.id}>{a.account_masked} {a.currency} · {a.legal_entity} · {a.bank_name || a.title}</option>)}</select>;
  };
  return (
    <div className="card su-card">
      <div className={`su-drop${over ? " over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); add([...e.dataTransfer.files]); }}>
        <b>Выписки</b><span className="muted">Перетащите файлы из любых банков — банк и счёт определятся сами</span>
        <button className="btn secondary" disabled={!!busy} onClick={() => input.current?.click()}>Выбрать файлы</button>
        <input ref={input} type="file" multiple hidden accept={ACCEPT} aria-label="Файлы выписок" onChange={(e) => { add([...(e.target.files || [])]); e.target.value = ""; }} />
      </div>
      <div className="muted su-note">Подходят выгрузка «в 1С» (.txt), Excel, CSV, MT940 и camt.053. До подтверждения ничего не проводится.</div>
      {busy && <div className="muted su-note" role="status">{busy}</div>}
      {err && <div className="alert error">{err}</div>}
      {shown.length > 0 && <div className="su-wrap"><table className="su-tbl">
        <thead><tr><th>Счёт</th><th>Период</th><th className="num">Операций</th><th className="num">Поступления</th><th className="num">Списания</th><th>Состояние</th><th /></tr></thead>
        <tbody>{shown.map((r) => <tr key={r.key} className={open === r.key ? "su-open" : undefined}>
          <td>{r.account_masked ? <><b>{r.account_masked} {r.currency}</b> {r.bank}</> : <b>Счёт не определён</b>}<div className="muted su-file">{r.company ? `${r.company} · ` : ""}{r.file.name}</div></td>
          <td className="su-per">{r.from ? `${fmtDate(r.from)} – ${fmtDate(r.to || r.from)}` : "—"}</td>
          <td className="num" data-l="Операций">{r.summary?.total.count ?? "—"}</td><td className="num" data-l="Поступления">{r.summary ? fmtMoney(r.summary.total.in) : "—"}</td><td className="num" data-l="Списания">{r.summary ? fmtMoney(r.summary.total.out) : "—"}</td>
          <td><div className="su-st">{status(r)}</div></td><td>{action(r)}</td></tr>)}</tbody>
      </table></div>}
      {empty.length > 0 && <div className="muted su-note">Без операций за период: {empty.map((r) => `${r.account_masked} ${r.currency || ""}`.trim()).join(", ")}</div>}
      {clean.length > 0 && <button className="btn su-all" disabled={!!busy} onClick={loadAll}>Загрузить всё без замечаний ({cleanN})</button>}
      {shown.filter((r) => r.key === open && !r.done).map((r) => <div key={r.key + (r.import_id || "")}>{openForm({ importId: r.import_id, file: r.import_id ? undefined : r.file, accountId: r.account_id, number: r.number,
        onDone: (i) => { const b = i as Imp | undefined; if (b?.status === "confirmed") patch(r.key, { status: "ready", import_id: b.id, summary: b.summary, done: b.result }); onDone(); } })}</div>)}
    </div>
  );
}
