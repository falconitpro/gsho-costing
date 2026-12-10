import { useCallback, useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { toast } from "../toast";
import { askPrompt } from "./Dialogs";

/** D-318 (этап 5в): замечания юриста — ответственный, критичность, срок, ответ и закрытие. */
type Item = {
  id: string; no: number; clause: string; text: string; proposal: string; from_package: boolean;
  severity: string; severity_title: string; owner_role: string; owner_role_title: string; owner_id: string | null; owner_name: string;
  due: string | null; overdue_days: number; status: "open" | "answered" | "closed"; status_title: string;
  answer: string; answered_by_name: string; answered_at: string | null; resolution: string; closed_by_name: string; closed_at: string | null;
  can_answer: boolean;
};
type Data = {
  items: Item[]; counts: { open: number; answered: number; closed: number; critical_open: number };
  severities: Record<string, string>; owners: Record<string, string>; can_edit: boolean;
  people: { id: string; name: string; roles: string[] }[]; package: { id: string; version_no: number; findings: number } | null;
};
type Form = { text: string; clause: string; proposal: string; severity: string; owner_role: string; owner_id: string };
const EMPTY: Form = { text: "", clause: "", proposal: "", severity: "major", owner_role: "manager", owner_id: "" };
const SEV_BADGE: Record<string, string> = { critical: "bad", major: "warn", minor: "" };
const ST_BADGE: Record<string, string> = { open: "warn", answered: "info", closed: "ok" };

export default function LegalRemarksPanel({ dealId, onChanged }: { dealId: string; onChanged?: () => void }) {
  const base = `/api/deals/${dealId}/legal-remarks`;
  const [d, setD] = useState<Data | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [showClosed, setShowClosed] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => { api.get<Data>(base).then(setD).catch(() => setD(null)); }, [base]);
  useEffect(load, [load]);
  if (!d) return null;

  async function run(fn: () => Promise<Data>, done?: string) {
    setBusy(true);
    try { setD(await fn()); if (done) toast(done); onChanged?.(); }
    catch (e) { toast((e as Error).message); } finally { setBusy(false); }
  }
  const add = () => form && run(() => api.post<Data>(base, { ...form, owner_id: form.owner_id || null }), "Замечание добавлено, ответственный получил задачу").then(() => setForm(null));
  const importPkg = () => run(async () => {
    const r = await api.post<Data & { result: { added: number; skipped: number } }>(`${base}/import`, {});
    toast(r.result.added ? `Перенесено замечаний: ${r.result.added}` : "Новых замечаний в протоколе нет");
    return r;
  });
  async function answer(x: Item) {
    const t = await askPrompt(`Ответ на замечание №${x.no}: что сделано или что предлагаем клиенту`, "", { title: "Ответ на замечание юриста", multiline: true, required: true });
    if (t) run(() => api.post<Data>(`${base}/${x.id}/answer`, { text: t }), "Ответ отправлен юристу");
  }
  async function close(x: Item) {
    const t = await askPrompt(`Итог по замечанию №${x.no}: принято клиентом, снято, риск принят…`, x.answer ? "принято" : "", { title: "Закрыть замечание", required: true });
    if (t) run(() => api.post<Data>(`${base}/${x.id}/close`, { text: t }), "Замечание закрыто");
  }
  const reopen = (x: Item) => run(() => api.post<Data>(`${base}/${x.id}/reopen`, {}), "Замечание снова в работе");
  const reassign = (x: Item, role: string, owner: string) => run(() => api.patch<Data>(`${base}/${x.id}`, { owner_role: role, owner_id: owner || null }), "Ответственный изменён");

  const people = (role: string) => d.people.filter((p) => p.roles.includes(role));
  const shown = d.items.filter((x) => showClosed || x.status !== "closed");
  const c = d.counts;
  return (
    <div className="card lrm-card">
      <div className="section-head lrm-head">
        <h2>Замечания юриста{" "}
          {c.critical_open > 0 && <span className="badge bad">критичных: {c.critical_open}</span>}{" "}
          {c.open > 0 && <span className="badge warn">ждут ответа: {c.open}</span>}{" "}
          {c.answered > 0 && <span className="badge info">проверить ответ: {c.answered}</span>}{" "}
          {d.items.length > 0 && c.open + c.answered === 0 && <span className="badge ok">все закрыты</span>}
        </h2>
        {d.can_edit && <div className="row lrm-actions">
          {d.package && d.package.findings > 0 && <button className="btn ghost" disabled={busy} onClick={importPkg}
            title="Замечания протокола разногласий получат ответственных по разделу договора; уже перенесённые не дублируются">Перенести из протокола v{d.package.version_no} ({d.package.findings})</button>}
          <button className="btn secondary" disabled={busy} onClick={() => setForm(form ? null : { ...EMPTY })}>{form ? "Отмена" : "Добавить замечание"}</button>
        </div>}
      </div>

      {form && (
        <div className="lrm-form">
          <textarea placeholder="Замечание: что не так в документе клиента (обязательно)" value={form.text} onChange={(e) => setForm({ ...form, text: e.target.value })} />
          <div className="row lrm-form-row">
            <input placeholder="пункт (например, 8.2)" value={form.clause} onChange={(e) => setForm({ ...form, clause: e.target.value })} />
            <select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
              {Object.entries(d.severities).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <select value={form.owner_role} onChange={(e) => setForm({ ...form, owner_role: e.target.value, owner_id: "" })}>
              {Object.entries(d.owners).map(([k, v]) => <option key={k} value={k}>отвечает: {v}</option>)}
            </select>
            {people(form.owner_role).length > 0 && <select value={form.owner_id} onChange={(e) => setForm({ ...form, owner_id: e.target.value })}>
              <option value="">{form.owner_role === "manager" ? "менеджер сделки" : "любой с ролью"}</option>
              {people(form.owner_role).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>}
          </div>
          <textarea placeholder="Наша редакция или что предложить клиенту" value={form.proposal} onChange={(e) => setForm({ ...form, proposal: e.target.value })} />
          <div><button className="btn" disabled={busy || !form.text.trim()} onClick={add}>Сохранить и поставить задачу</button></div>
        </div>)}

      {d.items.length === 0 ? <p className="muted">Замечаний нет. Юрист вносит их по пунктам или переносит из протокола разногласий — у каждого будет ответственный и срок.</p> : (
        <div className="lrm-scroll">
          <table className="lrm-table">
            <thead><tr><th>№</th><th>Замечание</th><th>Ответственный</th><th>Срок</th><th>Статус</th><th /></tr></thead>
            <tbody>{shown.map((x) => (
              <tr key={x.id} className={x.status === "closed" ? "lrm-closed" : x.overdue_days > 0 ? "lrm-late" : ""}>
                <td>{x.no}</td>
                <td>
                  <div><span className={"badge " + (SEV_BADGE[x.severity] || "")}>{x.severity_title}</span>{x.clause && <b> п. {x.clause}</b>} {x.text}</div>
                  {x.proposal && <div className="muted lrm-sub">Предлагаем: {x.proposal}</div>}
                  {x.answer && <div className="lrm-sub">Ответ ({x.answered_by_name}{x.answered_at ? `, ${fmtDate(x.answered_at)}` : ""}): {x.answer}</div>}
                  {x.resolution && <div className="lrm-sub">Итог ({x.closed_by_name}{x.closed_at ? `, ${fmtDate(x.closed_at)}` : ""}): {x.resolution}</div>}
                </td>
                <td>
                  {d.can_edit && x.status === "open" ? (
                    <select value={x.owner_role} disabled={busy} onChange={(e) => reassign(x, e.target.value, "")} aria-label="ответственный">
                      {Object.entries(d.owners).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>) : x.owner_role_title}
                  {x.owner_name && <div className="muted lrm-sub">{x.owner_name}</div>}
                </td>
                <td className="lrm-due">{x.due ? fmtDate(x.due) : ""}{x.overdue_days > 0 && <div className="badge bad">просрочено {x.overdue_days} дн.</div>}</td>
                <td><span className={"badge " + (ST_BADGE[x.status] || "")}>{x.status_title}</span></td>
                <td className="lrm-tools">
                  {x.can_answer && <button className="btn ghost" disabled={busy} onClick={() => answer(x)}>Ответить</button>}
                  {d.can_edit && x.status !== "closed" && <button className="btn ghost" disabled={busy} onClick={() => close(x)}>Закрыть</button>}
                  {d.can_edit && x.status === "closed" && <button className="btn ghost" disabled={busy} onClick={() => reopen(x)}>Вернуть</button>}
                </td>
              </tr>))}</tbody>
          </table>
        </div>)}
      {c.closed > 0 && <button className="btn ghost lrm-more" onClick={() => setShowClosed(!showClosed)}>{showClosed ? "Скрыть закрытые" : `Показать закрытые (${c.closed})`}</button>}
    </div>
  );
}
