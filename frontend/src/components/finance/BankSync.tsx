import { useEffect, useState } from "react";
import { api } from "../../api";

/** D-266: автоматическая загрузка выписки из банка по каждому счёту. D-268: режим «авто» — исправные строки проводятся сами,
 *  спорные (нет контрагента в справочнике, договор не найден, ошибки) — в предпросмотр; режим «проверка» — всё в предпросмотр.
 *  Подключают ФД и ЗГД; «Обновить сейчас» — все, кто вносит банковский факт. */
type Conn = { account_id: string; account_title: string; connected: boolean; id?: string; provider?: string; provider_title?: string; enabled?: boolean; mode?: string;
  provider_ready?: boolean; provider_note?: string; authorized?: boolean; needs_oauth?: boolean; loaded_through?: string | null; last_sync_at?: string | null;
  last_ok_at?: string | null; last_error?: string; last_batch_id?: string | null };
type Data = { items: Conn[]; providers: { code: string; title: string; ready: boolean; note: string }[]; can_manage: boolean; can_sync: boolean };
const dt = (s?: string | null) => (s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—");

export default function BankSync({ onImport }: { onImport: (batchId: string) => void }) {
  const [d, setD] = useState<Data | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState(() => { const b = new URLSearchParams(window.location.search).get("bank");
    return b === "ok" ? "Доступ к выписке в СберБизнес получен — загрузка пойдёт по расписанию" : b === "error" ? "Сбер не выдал доступ — попробуйте ещё раз или проверьте настройки на сервере" : ""; });
  const load = () => api.get<Data>("/api/finance/bank-connections").then(setD).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, []);
  if (!d) return null;
  const set = (c: Conn, provider: string, enabled: boolean, mode = c.mode || "auto") => {
    setBusy(c.account_id);
    api.put(`/api/finance/bank-connections/${c.account_id}`, { provider, enabled, mode }).then(load).catch((e) => setMsg((e as Error).message)).finally(() => setBusy(""));
  };
  const sync = (c: Conn) => {
    setBusy(c.account_id);
    api.post<Conn & { result: { batches: string[]; error: string; auto_posted?: number } }>(`/api/finance/bank-connections/${c.account_id}/sync`)
      .then((r) => {
        load();
        const auto = r.result.auto_posted ? `Проведено автоматически: ${r.result.auto_posted}. ` : "";
        if (r.result.error) setMsg(r.result.error);
        else if (r.result.batches.length) { setMsg(auto + "Остальные операции — на проверку: проверьте и проведите"); onImport(r.result.batches[r.result.batches.length - 1]); }
        else setMsg(auto ? auto + "Спорных операций нет" : "Новых операций нет");
      })
      .catch((e) => setMsg((e as Error).message)).finally(() => setBusy(""));
  };
  const authorize = (c: Conn) => api.get<{ url: string }>(`/api/finance/bank-connections/${c.account_id}/sber/authorize`).then((r) => { window.location.href = r.url; })
    .catch((e) => setMsg((e as Error).message));
  return (
    <div className="card bs-card">
      <div className="section-head"><h2>Автозагрузка выписок</h2><span className="muted bs-note">выписка из банка загружается раз в час в рабочее время и за вчера утром; в режиме «авто» исправные операции проводятся сами, спорные — на проверку бухгалтеру</span></div>
      {msg && <div className="alert info" role="status" onClick={() => setMsg("")}>{msg}</div>}
      <div className="pf-table-wrap"><table className="mp-plan bs-tbl">
        <thead><tr><th>Счёт</th><th>Банк</th><th>Режим</th><th>Состояние</th><th>Последняя загрузка</th><th /></tr></thead>
        <tbody>{d.items.map((c) => (
          <tr key={c.account_id}>
            <td>{c.account_title}</td>
            <td>{d.can_manage ? <select aria-label={`Банк для счёта ${c.account_title}`} value={c.provider || ""} disabled={busy === c.account_id}
              onChange={(e) => e.target.value ? set(c, e.target.value, !!c.enabled) : undefined}>
              <option value="">— не подключён —</option>{d.providers.map((p) => <option key={p.code} value={p.code}>{p.title}</option>)}</select>
              : c.provider_title || <span className="muted">не подключён</span>}</td>
            <td>{!c.connected ? "—" : d.can_manage ? <select aria-label={`Режим для счёта ${c.account_title}`} value={c.mode || "auto"} disabled={busy === c.account_id}
              onChange={(e) => set(c, c.provider || "", !!c.enabled, e.target.value)}>
              <option value="auto">авто: спорные — на проверку</option><option value="preview">всё на проверку</option></select>
              : c.mode === "auto" ? "авто: спорные — на проверку" : "всё на проверку"}</td>
            <td>{!c.connected ? <span className="muted">загрузка файлом</span> : <>
              {!c.provider_ready ? <span className="bs-bad">банк не настроен на сервере: {c.provider_note}</span>
                : c.needs_oauth && !c.authorized ? <span className="bs-warn">нужен вход уполномоченного лица в банк</span>
                  : c.enabled ? <span className="bs-ok">включена</span> : <span className="muted">выключена</span>}
              {c.last_error && <div className="bs-bad">{c.last_error}</div>}</>}</td>
            <td>{c.connected ? <>{dt(c.last_ok_at)}{c.loaded_through && <div className="muted">полностью по {new Date(c.loaded_through).toLocaleDateString("ru-RU")}</div>}</> : "—"}</td>
            <td className="bs-acts">{c.connected && <>
              {d.can_manage && <label className="bs-toggle"><input type="checkbox" checked={!!c.enabled} disabled={busy === c.account_id} onChange={(e) => set(c, c.provider || "", e.target.checked)} /> по расписанию</label>}
              {d.can_manage && c.needs_oauth && c.provider_ready && <button className="btn ghost" onClick={() => authorize(c)}>{c.authorized ? "Переподключить" : "Подключить к банку"}</button>}
              {d.can_sync && <button className="btn ghost" disabled={busy === c.account_id || !c.provider_ready} onClick={() => sync(c)}>{busy === c.account_id ? "Загружаю…" : "Обновить сейчас"}</button>}
              {c.last_batch_id && <button className="btn ghost" onClick={() => onImport(c.last_batch_id || "")}>Последняя выписка</button>}</>}</td>
          </tr>))}</tbody>
      </table></div>
    </div>);
}
