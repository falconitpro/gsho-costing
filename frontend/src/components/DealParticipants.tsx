// D-342: «Участники сделки» — доступ сотрудника к этой сделке сверх его роли. Выдают, меняют и снимают КД и ЗГД.
// «Просмотр» — открыть и читать сделку; «Полный» — работать в сделке как ответственный менеджер. Срок — включительно.
import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { askPrompt } from "./Dialogs";

// должность — только если её нет в имени («Гордеев Павел (инженер сервиса)»), чтобы не повторять
const roleNote = (name: string, roles: string[]) => roles.filter((x) => !name.toLowerCase().includes(x.toLowerCase())).join(", ");
type Row = { id: string; user_id: string; user_name: string; user_roles: string[]; user_active: boolean; level: "view" | "full"; level_title: string;
  valid_to: string | null; comment: string; created_by_name: string; created_at: string | null; revoked_at: string | null; revoked_by_name: string;
  revoke_reason: string; state: "active" | "expired" | "revoked" };
type Resp = { manager_id: string; manager_name: string; can_manage: boolean; my_access: "" | "view" | "full"; items: Row[]; history: Row[];
  candidates?: { id: string; name: string; roles: string[] }[] };

const HINT: Record<string, string> = { view: "открыть и читать сделку", full: "работать в сделке как ответственный менеджер" };

export default function DealParticipants({ dealId, onChanged }: { dealId: string; onChanged?: () => void }) {
  const [d, setD] = useState<Resp | null>(null);
  const [err, setErr] = useState("");
  const [add, setAdd] = useState<{ user_id: string; level: "view" | "full"; valid_to: string; comment: string } | null>(null);
  const [hist, setHist] = useState(false);
  const load = () => api.get<Resp>(`/api/deals/${dealId}/participants`).then(setD).catch((e) => setErr((e as Error).message));
  useEffect(() => { void load(); }, [dealId]);
  if (!d) return null;
  // без участников и без права выдавать доступ блок не показывается — меньше шума на экране
  if (!d.can_manage && !d.items.length) return null;

  async function run(p: Promise<Resp>) {
    try { setD(await p); setErr(""); onChanged?.(); } catch (e) { setErr((e as Error).message); }
  }
  const grant = () => add && run(api.post<Resp>(`/api/deals/${dealId}/participants`, { ...add, valid_to: add.valid_to || null }).then((r) => { setAdd(null); return r; }));
  const change = (r: Row, body: Record<string, unknown>) => run(api.patch<Resp>(`/api/deals/${dealId}/participants/${r.id}`, body));
  const revoke = (r: Row) => {
    void askPrompt(`Снять доступ к сделке: ${r.user_name}. Причина (необязательно):`, "").then((reason) => {
      if (reason !== null) void run(api.del<Resp>(`/api/deals/${dealId}/participants/${r.id}`, { reason }));
    });
  };
  const today = new Date().toISOString().slice(0, 10);

  return (
    <div className="card">
      <h2 className="dp-title">Участники сделки</h2>
      <p className="muted dp-note dp-lead">Ответственный менеджер: {d.manager_name || "—"}.
        {d.my_access && <> У вас доступ: <b>{d.my_access === "full" ? "полный" : "просмотр"}</b>.</>}</p>
      {d.items.length > 0 ? (
        <div className="dpp-list">
          {d.items.map((r) => (
            <div key={r.id} className="dpp-row">
              <div className="dpp-who">{r.user_name}
                {roleNote(r.user_name, r.user_roles) && <div className="muted dp-note">{roleNote(r.user_name, r.user_roles)}</div>}
                {r.comment && <div className="muted dp-note">{r.comment}</div>}</div>
              <div className="dpp-ctl">
                {d.can_manage ? (
                  <select value={r.level} onChange={(e) => change(r, { level: e.target.value })} aria-label="Уровень доступа">
                    <option value="view">Просмотр</option><option value="full">Полный</option></select>
                ) : <span className={"badge" + (r.level === "full" ? " ok" : "")}>{r.level_title}</span>}
                {r.state === "expired" && <span className="badge warn">срок истёк</span>}
                {d.can_manage ? (
                  <input type="date" className="dpp-date" min={today} value={r.valid_to || ""} title="Доступ до (включительно); пусто — без срока" aria-label="Доступ до"
                    onChange={(e) => change(r, e.target.value ? { valid_to: e.target.value } : { clear_valid_to: true })} />
                ) : <span className="dp-note">{r.valid_to ? `до ${fmtDate(r.valid_to)}` : "без срока"}</span>}
                {d.can_manage && <button className="btn ghost" onClick={() => revoke(r)}>Снять</button>}
              </div>
            </div>))}
        </div>
      ) : <p className="muted dp-note">Кроме ответственного менеджера, доступ к сделке никому не выдан.</p>}

      {d.can_manage && !add && <button className="btn secondary dp-gap" disabled={!d.candidates?.length}
        onClick={() => setAdd({ user_id: "", level: "view", valid_to: "", comment: "" })}>Выдать доступ</button>}
      {d.can_manage && add && (
        <div className="dp-gap">
          <div className="row">
            <label className="f dpp-user">Сотрудник
              <select value={add.user_id} onChange={(e) => setAdd({ ...add, user_id: e.target.value })}>
                <option value="">— выберите сотрудника —</option>
                {(d.candidates || []).map((c) => <option key={c.id} value={c.id}>{c.name}{roleNote(c.name, c.roles) ? ` — ${roleNote(c.name, c.roles)}` : ""}</option>)}</select></label>
            <label className="f">Доступ
              <select value={add.level} onChange={(e) => setAdd({ ...add, level: e.target.value as "view" | "full" })}>
                <option value="view">Просмотр</option><option value="full">Полный</option></select></label>
            <label className="f">Срок, включительно
              <input type="date" min={today} value={add.valid_to} onChange={(e) => setAdd({ ...add, valid_to: e.target.value })} /></label>
          </div>
          <p className="muted dp-note dp-tight">{add.level === "full" ? "Полный" : "Просмотр"}: {HINT[add.level]}.{!add.valid_to && " Без срока — до снятия вручную."}</p>
          <label className="f">Комментарий (необязательно)
            <input value={add.comment} maxLength={500} onChange={(e) => setAdd({ ...add, comment: e.target.value })} placeholder="Например: подготовка документов по поставке" /></label>
          <div className="row dp-gap">
            <button className="btn" disabled={!add.user_id} onClick={grant}>Выдать</button>
            <button className="btn ghost" onClick={() => setAdd(null)}>Отмена</button>
          </div>
        </div>)}

      {d.can_manage && d.history.length > 0 && (
        <div className="dp-gap">
          <button className="btn ghost" onClick={() => setHist(!hist)}>{hist ? "Скрыть историю" : `История доступа (${d.history.length})`}</button>
          {hist && <table className="no-cards dp-gap dpp-hist"><tbody>
            {d.history.map((r) => <tr key={r.id}><td>{r.user_name}</td><td>{r.level_title}</td>
              <td className="muted dp-note">выдал {r.created_by_name || "—"} {fmtDate(r.created_at)}; снял {r.revoked_by_name || "система"} {fmtDate(r.revoked_at)}{r.revoke_reason ? ` — ${r.revoke_reason}` : ""}</td></tr>)}
          </tbody></table>}
        </div>)}
      {err && <div className="alert error">{err}</div>}
    </div>
  );
}
