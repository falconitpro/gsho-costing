import { useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";

type Pending = { dispatch_key: string; subject: string; started_at: string; file_hash: string; revision_no: number;
  recipients: {kind: string; email: string}[] };

export default function KpReconciliation({ id, allowed, reload }: { id: string; allowed: boolean; reload: () => void }) {
  const [record, setRecord] = useState<Pending | null>(null);
  const [reason, setReason] = useState("");
  const [messageId, setMessageId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = "/api/deals/" + id + "/kp/";
  async function inspect() {
    setBusy(true);
    try {
      const r = await api.get<{pending: Pending | null}>(path + "pending");
      setRecord(r.pending);
      if (!r.pending) reload();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function decide(delivered: boolean) {
    if (!record || !await askConfirm(delivered ? "Почта подтверждает отправку именно этого КП?" :
      "Почтовая система подтверждает, что отправки не было? После снятия блокировки менеджер сможет отправить КП.")) return;
    setBusy(true);
    try {
      await api.post(path + "reconcile", { dispatch_key: record.dispatch_key, delivered, reason, message_id: messageId });
      reload();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <section className="alert warn" aria-label="Сверка отправки">
    <strong>Результат отправки КП неизвестен</strong>
    <p>Повторная отправка заблокирована. КД или ЗГД должен проверить журнал почтовой системы.</p>
    {allowed && !record && <button className="btn secondary" disabled={busy} onClick={inspect}>Открыть сверку</button>}
    {record && <>
      <p>{new Date(record.started_at).toLocaleString("ru-RU")} · {record.subject} · редакция {record.revision_no} · SHA-256 {record.file_hash.slice(0,16)}…</p>
      {record.recipients.map(r => <div key={r.email}>{r.kind === "cc" ? "Копия" : "Кому"} — {r.email}</div>)}
      <label className="f">Основание решения<textarea maxLength={500} value={reason} onChange={e => setReason(e.target.value)} /></label>
      <label className="f">Идентификатор отправленного письма<input maxLength={255} value={messageId} onChange={e => setMessageId(e.target.value)} /></label>
      <div className="row">
        <button className="btn" disabled={busy || reason.trim().length < 5 || !messageId.trim()} onClick={() => decide(true)}>Подтвердить отправку</button>
        <button className="btn secondary" disabled={busy || reason.trim().length < 5 || !!messageId.trim()} onClick={() => decide(false)}>Подтвердить отсутствие отправки</button>
      </div>
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
