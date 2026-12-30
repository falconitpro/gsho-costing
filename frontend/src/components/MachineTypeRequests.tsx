import { useEffect, useState } from "react";
import { api } from "../api";
import { askPrompt } from "./Dialogs";
import MachineTypeSelect, { type MType } from "./MachineTypeSelect";

type Req = { id: string; kind: "new" | "change"; status: string; name: string; from_type: string; section_id: string | null; section_name: string; purpose: string; justification: string; comment: string;
  deal_id: string | null; deal_number: string; position: string; client_type_text: string; attachment_url: string; attachment_name: string; requested_by_name: string;
  similar: { id: string; name: string; status: string }[]; can_decide: boolean; can_edit: boolean };
type Legacy = { deal_id: string; position_id: string; deal: string; machine_type: string; issue: string; suggest: string[] };
type Edit = { name: string; section_id: string; purpose: string; justification: string; replace: string };

/** D-352: заявки на новый тип и на смену типа. В сделке — её заявки, в каталоге — все (ЗГД) или свои. Решает только ЗГД. */
export default function MachineTypeRequests({ dealId, stamp, onChanged }: { dealId?: string; stamp?: unknown; onChanged?: () => void }) {
  const [rows, setRows] = useState<Req[] | null>(null);
  const [secs, setSecs] = useState<{ id: string; name: string; archived?: boolean }[]>([]);
  const [types, setTypes] = useState<MType[]>([]);
  const [old, setOld] = useState<Legacy[]>([]);
  const [edit, setEdit] = useState<Record<string, Partial<Edit>>>({});
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const load = () => api.get<Req[]>(`/api/machine-type-requests?status=open${dealId ? `&deal_id=${dealId}` : ""}`).then(setRows).catch(() => setRows([]));
  useEffect(() => { load(); }, [dealId, stamp]);
  useEffect(() => { if (!dealId) api.get<Legacy[]>("/api/machine-type-requests/legacy-deals").then(setOld).catch(() => setOld([])); }, [dealId]);
  const any = !!rows?.length;
  useEffect(() => {
    if (!any) return;
    api.get<typeof secs>("/api/refs/machine-sections").then((r) => setSecs(r.filter((s) => !s.archived))).catch(() => undefined);
    api.get<MType[]>("/api/refs/machine-types").then(setTypes).catch(() => undefined);
  }, [any]);
  if (!rows || (dealId && !any)) return null;
  const val = (r: Req): Edit => ({ name: r.name, section_id: r.section_id || "", purpose: r.purpose, justification: r.justification, replace: "", ...edit[r.id] });
  const upd = (r: Req, p: Partial<Edit>) => setEdit({ ...edit, [r.id]: { ...edit[r.id], ...p } });
  const run = (p: Promise<unknown>, text: string) => p.then(() => { setMsg({ ok: true, text }); load(); onChanged?.(); }).catch((e) => setMsg({ ok: false, text: (e as Error).message }));
  const act = (r: Req, action: string, body: object, text: string) => run(api.post(`/api/machine-type-requests/${r.id}/${action}`, body), text);
  const withComment = async (r: Req, action: "return" | "reject", ask: string, text: string) => {
    const comment = await askPrompt(ask, "", { multiline: true, required: true });
    if (comment?.trim()) act(r, action, { comment }, text);
  };
  const card = (r: Req) => {
    const v = val(r), fresh = r.kind === "new", form = fresh && (r.can_decide || r.can_edit);
    return (
      <div key={r.id} className="mt-req">
        <div><b>{fresh ? `Новый тип: ${r.name}` : `Смена типа: ${r.from_type} → ${r.name}`}</b> <span className="badge warn">{r.status === "returned" ? "на доработке" : "ждёт ЗГД"}</span>
          <div className="muted">{[r.requested_by_name, r.section_name].filter(Boolean).join(" · ")}{r.deal_id && !dealId && <> · <a href={`/deals/${r.deal_id}?tab=positions`}>{r.deal_number}</a></>}{r.position && ` · ${r.position}`}
            {r.attachment_url && <> · <a href={r.attachment_url} target="_blank" rel="noreferrer">{r.attachment_name}</a></>}</div>
          {r.client_type_text && <div>В ТЗ клиента: «{r.client_type_text}»</div>}
          {r.purpose && !r.can_edit && <div>Назначение: {r.purpose}</div>}
          {r.justification && !r.can_edit && <div>Обоснование: {r.justification}</div>}
          {r.comment && <div>Комментарий ЗГД: {r.comment}</div>}
          {r.similar.length > 0 && <div className="muted">Похожие: {r.similar.map((x) => x.name).join(", ")}</div>}</div>
        {form && <div className="grid cols-2">
          <label className="f">Название<input value={v.name} onChange={(e) => upd(r, { name: e.target.value })} /></label>
          <label className="f">Раздел<select value={v.section_id} onChange={(e) => upd(r, { section_id: e.target.value })}><option value="">— выберите —</option>{secs.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          {r.can_edit && <><label className="f">Назначение<textarea rows={2} value={v.purpose} onChange={(e) => upd(r, { purpose: e.target.value })} /></label>
            <label className="f">Обоснование<textarea rows={2} value={v.justification} onChange={(e) => upd(r, { justification: e.target.value })} /></label></>}
        </div>}
        {r.can_decide && <div className="row">
          <button type="button" className="btn" disabled={fresh && (!v.section_id || !v.name.trim())} onClick={() => act(r, "approve", fresh ? { name: v.name, section_id: v.section_id } : {}, "Утверждено")}>Утвердить</button>
          <button type="button" className="btn ghost" onClick={() => withComment(r, "return", "Что исправить в заявке? Комментарий:", "Возвращено на доработку")}>Вернуть</button>
          <button type="button" className="btn ghost" onClick={() => withComment(r, "reject", "Почему заявка отклонена? Комментарий:", "Отклонено")}>Отклонить</button>
          <span className="mt-replace"><MachineTypeSelect types={types.filter((t) => t.status === "approved")} value={v.replace} onChange={(n) => upd(r, { replace: n })} placeholder="— или выбрать тип каталога —" />
            {v.replace && <button type="button" className="btn secondary" onClick={() => act(r, "replace", { machine_type_id: types.find((t) => t.name === v.replace)?.id }, `Выбран тип «${v.replace}»`)}>Заменить на него</button>}</span>
        </div>}
        {r.can_edit && <div className="row"><button type="button" className="btn" onClick={() => run(api.put(`/api/machine-type-requests/${r.id}`, { name: v.name, section_id: v.section_id || null, purpose: v.purpose, justification: v.justification }), "Отправлено ЗГД")}>Отправить снова</button></div>}
      </div>);
  };
  return (
    <div className="card mt-reqs">
      <h3>{dealId ? "Тип машины на утверждении" : "Типы машин на утверждение"}</h3>
      {msg && <div className={"alert " + (msg.ok ? "ok" : "error")}>{msg.text}</div>}
      {rows.map(card)}
      {!any && <p className="muted">Заявок нет</p>}
      {old.length > 0 && <details><summary>Прежние сделки с типом не из каталога: {old.length}</summary>
        <p className="muted">Они работают как раньше. Тип меняется в самой позиции.</p>
        <div className="table-wrap"><table><thead><tr><th>Сделка</th><th>Тип сейчас</th><th>Что не так</th></tr></thead>
          <tbody>{old.map((x) => <tr key={x.position_id}><td><a href={`/deals/${x.deal_id}?tab=positions`}>{x.deal}</a></td><td>{x.machine_type || "—"}</td><td>{x.issue}{x.suggest.length > 0 && <span className="muted"> · ближе всего «{x.suggest[0]}»</span>}</td></tr>)}</tbody></table></div>
      </details>}
    </div>);
}
