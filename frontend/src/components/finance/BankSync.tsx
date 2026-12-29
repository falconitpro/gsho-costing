import { useEffect, useRef, useState } from "react";
import { api } from "../../api";

/** D-266: автоматическая загрузка выписки из банка по каждому счёту. D-268: режим «авто» — исправные строки проводятся сами,
 *  спорные (нет контрагента в справочнике, договор не найден, ошибки) — в предпросмотр; режим «проверка» — всё в предпросмотр.
 *  Подключают ФД и ЗГД; «Обновить сейчас» — все, кто вносит банковский факт. */
type Conn = { account_id: string; account_title: string; connected: boolean; id?: string; provider?: string; provider_title?: string; enabled?: boolean; mode?: string;
  provider_ready?: boolean; provider_note?: string; authorized?: boolean; needs_oauth?: boolean; loaded_through?: string | null; last_sync_at?: string | null;
  last_ok_at?: string | null; last_error?: string; last_batch_id?: string | null };
type Data = { items: Conn[]; providers: { code: string; title: string; ready: boolean; note: string }[]; can_manage: boolean; can_sync: boolean };
const dt = (s?: string | null) => (s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—");

type Account = { id: string; legal_entity_id: string; legal_entity: string; currency: string; account_masked: string };

function state(c: Conn, today: string) {
  if (!c.connected) return { label: "Файлом", issue: false };
  const date = c.loaded_through?.split("-").reverse().join(".");
  const yesterday = new Date(Date.parse(today) - 86400000).toISOString().slice(0, 10);
  const issue = !c.provider_ready ? "Банк не настроен" : c.needs_oauth && !c.authorized ? "Нужен вход"
    : c.last_error ? "Ошибка загрузки" : c.enabled && c.loaded_through && c.loaded_through < yesterday ? "Данные устарели" : "";
  const label = issue || (!c.enabled ? "Выключено" : date ? "Авто · по " + date : "Ждём загрузку");
  return { label, issue: !!issue };
}

export function useStatements(stamp: number, today: string, entity: string) {
  const [d, setD] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [panel, open] = useState<string | null>(() => entity ? "" : null);
  const [message, notify] = useState(() => {
    const result = new URLSearchParams(window.location.search).get("bank");
    return result === "ok" ? "Доступ к выписке получен" : result === "error" ? "Банк не выдал доступ к выписке" : "";
  });
  useEffect(() => {
    let active = true;
    api.get<Data>("/api/finance/bank-connections").then(r => {
      if (active) { setD(r); setError(""); }
    }).catch(e => { if (active) { setError(e.message); setD(null); } });
    return () => { active = false; };
  }, [stamp, retry]);
  const items = (d?.items || []).map(c => ({ ...c, ...state(c, today) })).sort((a, b) => Number(b.issue) - Number(a.issue));
  const issues = items.filter(c => c.issue).length;
  const link = (id: string) => {
    const c = items.find(x => x.account_id === id);
    return c && <button className={"bs-link" + (c.issue ? " bs-warn" : "")} aria-haspopup="dialog"
      aria-label={"Выписки: " + c.account_title + ", " + c.label} onClick={() => open(id)}>{c.label}</button>;
  };
  const trigger = <button className="btn ghost" onClick={() => open("")} aria-haspopup="dialog">Выписки
    {issues > 0 && <span className="bs-warn"> · На проверку: {issues}</span>}{error && " · Ошибка"}</button>;
  const replace = (row: Conn) => setD(prev => prev && ({ ...prev, items: prev.items.map(x => x.account_id === row.account_id ? row : x) }));
  return { d, error, panel, open, items, link, trigger, message, notify, replace, reload: () => setRetry(x => x + 1) };
}

type Props = { bank: ReturnType<typeof useStatements>; accounts: Account[] | null; entity: string; close: () => void;
  onImport: (id: string) => void; onChanged: () => void };

export default function BankSync({ bank, accounts, entity, close, onImport, onChanged }: Props) {
  const { d, panel, open, items, error, reload, notify } = bank;
  const ref = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState("");
  const [msg, setMsg] = useState("");
  const [batches, setBatches] = useState<string[]>([]);
  useEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  const account = (id: string) => accounts?.find(a => a.id === id);
  const visible = items.filter(x => !entity || account(x.account_id)?.legal_entity_id === entity);
  const c = visible.find(x => x.account_id === panel);
  const a = account(panel || "");
  const run = async (action: () => Promise<void>) => {
    setBusy(true); setMsg(""); setBatches([]);
    try { await action(); } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  const save = (row: Conn, provider: string, enabled: boolean, mode = row.mode || "auto") => run(async () => {
    const saved = await api.put<Conn>("/api/finance/bank-connections/" + row.account_id, { provider, enabled, mode });
    bank.replace(saved);
    setPending("");
  });
  const sync = (row: Conn) => run(async () => {
    const { result } = await api.post<{ result: { batches: string[]; error: string; auto_posted?: number } }>(
      "/api/finance/bank-connections/" + row.account_id + "/sync");
    onChanged();
    setBatches(result.batches);
    setMsg([result.auto_posted && "Проведено автоматически: " + result.auto_posted, result.error,
      result.batches.length && "Есть операции на проверку"].filter(Boolean).join(". ") || "Новых операций нет");
  });
  const authorize = (row: Conn) => run(async () => {
    const r = await api.get<{ url: string }>("/api/finance/bank-connections/" + row.account_id + "/sber/authorize");
    window.location.href = r.url;
  });
  const leave = () => { if (msg) notify(msg); close(); };
  return <dialog className="bs-panel" ref={ref} aria-labelledby="bs-title" onCancel={e => { e.preventDefault(); if (!busy) leave(); }}
    onClick={e => { if (e.target === ref.current && !busy && e.clientX < ref.current.getBoundingClientRect().left) leave(); }}>
    <header><h2 id="bs-title">{c ? "Выписки по счёту" : "Выписки"}</h2>
      <button className="btn ghost" disabled={busy} onClick={leave} aria-label="Закрыть">×</button></header>
    {error ? <div role="alert">{error} <button className="btn ghost" onClick={reload}>Повторить</button></div>
    : !d || !accounts ? <p>Загружаю счета…</p> : !c ? <>
      <p className="muted">{entity ? account(visible[0]?.account_id)?.legal_entity || "Компания группы" : "Все компании"} · Счетов: {visible.length}</p>
      {!visible.length && <p>Нет доступных счетов.</p>}
      {visible.map(row => {
        const acc = account(row.account_id);
        return <button key={row.account_id} className="bs-row" onClick={() => { open(row.account_id); setMsg(""); setBatches([]); }}>
          <span><b>{row.account_title} {acc?.account_masked} · {acc?.currency}</b><small>{acc?.legal_entity}</small></span>
          <span className={row.issue ? "bs-warn" : ""}>{row.label} ›</span>
        </button>;
      })}
    </> : <>
      <button className="bs-link" disabled={busy} onClick={() => { setPending(""); setMsg(""); setBatches([]); open(""); }}>‹ К списку счетов</button>
      <div className="bs-account"><b>{c.account_title} {a?.account_masked} · {a?.currency}</b><small>{a?.legal_entity}</small></div>
      <div className={c.issue ? "bs-warn" : "muted"}>{c.label}</div>
      {c.last_error && <p className="bs-bad">{c.last_error}</p>}
      {d.can_manage && <label>Банк для автозагрузки<select disabled={busy} value={pending || c.provider || ""}
        onChange={e => c.connected ? setPending(e.target.value === c.provider ? "" : e.target.value) : save(c, e.target.value, false)}>
        <option value="" disabled>Выберите банк</option>
        {d.providers.map(p => <option key={p.code} value={p.code}>{p.title}</option>)}</select></label>}
      {!c.connected && <p className="muted">Выписки загружаются файлом в разделе «Операции».</p>}
      {pending && <div className="bs-warn"><p>При смене банка прежний доступ сбросится. Новый банк потребуется подключить заново.</p>
        <button className="btn" disabled={busy} onClick={() => save(c, pending, !!c.enabled)}>Сменить банк</button>
        <button className="btn ghost" disabled={busy} onClick={() => setPending("")}>Отмена</button></div>}
      {c.connected && !pending && <>
        {!d.can_manage && <p>{c.provider_title} · {c.mode === "auto" ? "Автопроведение" : "Всё на проверку"}</p>}
        {!c.provider_ready && <p className="bs-warn">{c.provider_note}</p>}
        {d.can_manage && <>
          <label>Режим<select disabled={busy} value={c.mode || "auto"} onChange={e => save(c, c.provider || "", !!c.enabled, e.target.value)}>
            <option value="auto">Авто: спорные на проверку</option><option value="preview">Всё на проверку</option></select></label>
          <label><input type="checkbox" checked={!!c.enabled} disabled={busy} onChange={e => save(c, c.provider || "", e.target.checked)} /> По расписанию</label>
          <small>Каждый час в рабочее время, за вчерашний день утром.</small>
          {c.needs_oauth && c.provider_ready && <button className="btn ghost" disabled={busy} onClick={() => authorize(c)}>{c.authorized ? "Переподключить" : "Подключить к банку"}</button>}
        </>}
        <div className="bs-account">Последняя успешная загрузка: {dt(c.last_ok_at)}
          <small>Полностью по: {c.loaded_through?.split("-").reverse().join(".") || "нет данных"}</small></div>
        {d.can_sync && <button className="btn" disabled={busy || !c.provider_ready} onClick={() => sync(c)}>Обновить сейчас</button>}
        {c.last_batch_id && !batches.length && <button className="btn ghost" disabled={busy} onClick={() => onImport(c.last_batch_id!)}>Последняя выписка</button>}
      </>}
    </>}
    {busy && <p role="status">Выполняется…</p>}
    {msg && <p role="status">{msg}</p>}
    {batches.map((id, i) => <button key={id} className="btn ghost" onClick={() => onImport(id)}>Выписка {i + 1}</button>)}
  </dialog>;
}
