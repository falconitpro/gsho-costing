import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { askConfirm } from "./Dialogs";
import { ErrorState, Loading } from "./States";

/** D-219: Настройки → «Прежний вид» (ЗГД, администратор): дата отключения и кто ещё работает в прежнем виде. */
type U = { id: string; name: string; roles: string[]; mode: "" | "new" | "legacy"; on: string };
type D = { legacy_until: string; legacy_allowed: boolean; days_left: number; users: U[] };

export default function LegacyUiSettings() {
  const [d, setD] = useState<D | null>(null);
  const [err, setErr] = useState("");
  const [date, setDate] = useState("");
  const [msg, setMsg] = useState("");
  const load = () => { setErr(""); api.get<D>("/api/ui-mode").then((r) => { setD(r); setDate(r.legacy_until); }).catch((e) => setErr((e as Error).message)); };
  useEffect(load, []);
  if (!d) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading card />;
  const save = async (v: string) => {
    try { const r = await api.put<D>("/api/ui-mode", { legacy_until: v }); setD(r); setDate(r.legacy_until); setMsg(r.legacy_allowed ? `Дата отключения: ${fmtDate(r.legacy_until)}` : "Прежний вид отключён"); }
    catch (e) { setMsg((e as Error).message); }
  };
  const legacy = d.users.filter((u) => u.mode === "legacy");
  const unknown = d.users.filter((u) => !u.mode);
  return (
    <div className="card">
      <h2>Прежний вид интерфейса</h2>
      <p>{d.legacy_allowed
        ? <>Прежний вид доступен переключателем до <b>{fmtDate(d.legacy_until)}</b> (осталось дней: {d.days_left}). С этой даты у всех будет только новый вид, переключатель исчезнет.</>
        : <>Прежний вид <b>отключён</b> с {fmtDate(d.legacy_until)}: у всех новый вид.</>}</p>
      {msg && <div className="alert info" role="status">{msg}</div>}
      <div className="row legacy-ctl">
        <label className="f">Дата отключения<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        <button className="btn" disabled={!date || date === d.legacy_until} onClick={() => save(date)}>Сохранить дату</button>
        {d.legacy_allowed && <button className="btn ghost" onClick={async () => { if (await askConfirm("Отключить прежний вид сейчас? У всех сотрудников сразу откроется новый вид.", { ok: "Отключить сейчас", danger: true })) save(new Date().toISOString().slice(0, 10)); }}>Отключить сейчас</button>}
      </div>
      <h3>Сейчас в прежнем виде: {legacy.length}</h3>
      {legacy.length === 0 ? <p className="muted">Никого — все, кто заходил, работают в новом виде.</p> : (
        <table><thead><tr><th>Сотрудник</th><th>Роль</th><th>Последний вход в прежнем виде</th></tr></thead>
          <tbody>{legacy.map((u) => <tr key={u.id}><td>{u.name}</td><td>{u.roles.join(", ")}</td><td>{u.on ? fmtDate(u.on) : "—"}</td></tr>)}</tbody></table>)}
      {unknown.length > 0 && <p className="muted">Ещё не заходили после обновления: {unknown.map((u) => u.name).join(", ")}.</p>}
    </div>
  );
}
