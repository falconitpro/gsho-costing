import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { toast } from "../toast";

/** D-317 (этап 5б): опросник заводу по всем позициям и решения по отклонениям ответа завода от ТЗ клиента. */
type Item = {
  position_id: string; position: string; row_id: string; no: number; name: string; unit: string; requirement: string; value: string;
  comment: string; required: boolean; state: "unknown" | "mismatch" | "no_answer" | "resolved" | "local_ru"; source_ref: { file?: string; page?: number; sheet?: string; quote?: string };
  decision: string; decision_title: string; decision_comment: string; by_name: string; at: string | null; stale: boolean; stale_value: string | null; pending: boolean;
};
type Data = { items: Item[]; pending: number; decisions: Record<string, string>; can_edit: boolean; warnings: string[] };

const STATE: Record<string, string> = { unknown: "нужна ручная проверка", mismatch: "не соответствует", no_answer: "завод не ответил", resolved: "соответствует", local_ru: "в опциях РФ" };

function where(s: Item["source_ref"]): string {
  if (!s || !s.file) return "";
  return [s.file, s.page ? `стр. ${s.page}` : "", s.sheet ? `лист «${s.sheet}»` : ""].filter(Boolean).join(", ");
}

export default function DeviationsPanel({ dealId, factories }: { dealId: string; factories: Record<string, string> }) {
  const [data, setData] = useState<Data | null>(null);
  const [edit, setEdit] = useState<{ row: string; decision: string; comment: string; cost: string; supplier: string } | null>(null);
  const [fid, setFid] = useState("");
  const [busy, setBusy] = useState(false);
  const [mail, setMail] = useState<{ to: string; cc: string; note: string; live: boolean } | null>(null);
  const load = useCallback(() => { api.get<Data>(`/api/deals/${dealId}/deviations`).then(setData).catch(() => setData(null)); }, [dealId]);
  useEffect(load, [load]);
  if (!data) return null;

  async function save() {
    if (!edit) return;
    setBusy(true);
    try {
      const option = edit.decision === "local_ru" ? { cost: Number(edit.cost.replace(",", ".")) || 0, supplier: edit.supplier } : undefined;
      await api.post(`/api/deals/${dealId}/deviations/${edit.row}`, { decision: edit.decision, comment: edit.comment, option });
      toast(edit.decision === "local_ru" ? "Решение сохранено, опция РФ добавлена в позицию" : "Решение сохранено");
      setEdit(null); load();
    } catch (e) { toast((e as Error).message); } finally { setBusy(false); }
  }
  async function clear(row: string) {
    setBusy(true);
    try { await api.post(`/api/deals/${dealId}/deviations/${row}`, { decision: "" }); load(); }
    catch (e) { toast((e as Error).message); } finally { setBusy(false); }
  }

  async function openMail() {
    try {
      const r = await api.get<{ to: string[]; mail_live: boolean }>(`/api/deals/${dealId}/questionnaire/recipients?factory_id=${fid}`);
      setMail({ to: r.to.join(", "), cc: "", note: "", live: r.mail_live });
    } catch (e) { toast((e as Error).message); }
  }
  async function sendMail() {
    if (!mail) return;
    const split = (v: string) => v.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean);
    setBusy(true);
    try {
      const r = await api.post<{ to: string[]; files: number }>(`/api/deals/${dealId}/questionnaire/send`, { factory_id: fid, to: split(mail.to), cc: split(mail.cc), note: mail.note });
      toast(`Опросник отправлен: ${r.to.join(", ")} (файлов: ${r.files})`);
      setMail(null);
    } catch (e) { toast((e as Error).message); } finally { setBusy(false); }
  }

  const facs = Object.entries(factories).sort((a, b) => a[1].localeCompare(b[1]));
  return (
    <div className="card dev-card">
      <div className="section-head">
        <h2>Отклонения от ТЗ {data.pending > 0 ? <span className="badge warn">без решения: {data.pending}</span> : data.items.length > 0 && <span className="badge ok">все решены</span>}</h2>
      </div>
      <div className="row dev-q">
        <span>Опросник заводу по всем позициям (Excel RU-CN, требования из ТЗ):</span>
        <select value={fid} onChange={(e) => setFid(e.target.value)}>
          <option value="">— завод —</option>
          {facs.map(([id, n]) => <option key={id} value={id}>{n}</option>)}
        </select>
        <a className={`btn ghost${fid ? "" : " disabled"}`} aria-disabled={!fid} href={fid ? `/api/deals/${dealId}/questionnaire?factory_id=${fid}` : undefined}>Скачать опросник</a>
        {data.can_edit && <button className="btn ghost" disabled={!fid || busy} onClick={openMail}>Отправить письмом</button>}
      </div>
      {mail && (
        <div className="card dev-mail">
          {!mail.live && <p className="badge warn">Почта системы не подключена — письмо не уйдёт, скачайте опросник и отправьте вручную</p>}
          <label>Кому<input value={mail.to} onChange={(e) => setMail({ ...mail, to: e.target.value })} placeholder="адреса через запятую" /></label>
          {!mail.to && <p className="muted">В карточке завода нет e-mail — укажите адрес</p>}
          <label>Копия<input value={mail.cc} onChange={(e) => setMail({ ...mail, cc: e.target.value })} /></label>
          <label>Текст в начале письма<textarea rows={3} value={mail.note} onChange={(e) => setMail({ ...mail, note: e.target.value })} /></label>
          <p className="muted">Вложения — опросник Excel RU-CN на каждую позицию. Письмо уходит через почту Microsoft 365 компании, ответ завода придёт на ваш адрес.</p>
          <div className="row">
            <button className="btn" disabled={busy || !mail.live || !mail.to.trim()} onClick={sendMail}>Отправить</button>
            <button className="btn ghost" disabled={busy} onClick={() => setMail(null)}>Отмена</button>
          </div>
        </div>)}
      {data.items.length === 0 ? <p className="muted">Отклонений нет: требования заказчика либо выполнены, либо завод ещё не ответил.</p> : (
        <div className="dev-scroll"><table className="no-cards dev-table">
          <thead><tr><th>Позиция</th><th>Параметр</th><th>Требование клиента</th><th>У завода</th><th>Статус</th><th>Решение</th><th /></tr></thead>
          <tbody>{data.items.map((x) => (
            <tr key={x.row_id} className={`${x.pending ? "dev-open" : ""}${edit?.row === x.row_id ? " dev-sel" : ""}`}>
              <td>{x.position}</td>
              <td>{x.no}. {x.name}{x.unit ? `, ${x.unit}` : ""}{x.required && <span className="badge"> обяз.</span>}</td>
              <td>{x.requirement}{where(x.source_ref) && <div className="muted dev-src">{where(x.source_ref)}</div>}</td>
              <td>{x.value || <span className="muted">—</span>}{x.comment && <div className="muted">{x.comment}</div>}</td>
              <td><span className={`badge ${["resolved", "local_ru"].includes(x.state) ? "ok" : "warn"}`}>{STATE[x.state]}</span></td>
              <td>{x.decision ? <>
                <b>{x.decision_title}</b>{x.decision_comment && <> — {x.decision_comment}</>}<div className="muted">{x.by_name}{x.at ? `, ${new Date(x.at).toLocaleDateString("ru-RU")}` : ""}</div>
                {x.stale && <div className="badge warn">решение принято к значению «{x.stale_value || "—"}», завод прислал другое — решите заново</div>}
              </> : <span className="muted">нет решения</span>}</td>
              <td>{data.can_edit && <div className="dev-tools">
                <button className="btn small ghost" disabled={busy} onClick={() => setEdit({ row: x.row_id, decision: x.decision || "agreed", comment: x.decision_comment, cost: "", supplier: "" })}>{x.decision ? "Изменить" : "Решить"}</button>
                {x.decision && <button className="btn small ghost" disabled={busy} onClick={() => clear(x.row_id)}>Снять</button>}
              </div>}</td>
            </tr>))}</tbody>
        </table></div>)}
      {edit && (
        <div className="dev-edit">
          {(() => { const it = data.items.find((i) => i.row_id === edit.row); return it && <b>Решение: {it.position} — {it.name} (нужно «{it.requirement}», у завода «{it.value || "нет ответа"}»)</b>; })()}
          <div className="dev-opts">{Object.entries(data.decisions).map(([k, t]) => (
            <label key={k} className="row"><input type="radio" name="dev" checked={edit.decision === k} onChange={() => setEdit({ ...edit, decision: k })} />{t}</label>))}</div>
          {edit.decision === "local_ru" && <div className="row dev-local">
            <input placeholder="поставщик в РФ" value={edit.supplier} onChange={(e) => setEdit({ ...edit, supplier: e.target.value })} />
            <input placeholder="стоимость за 1 машину, RUB" value={edit.cost} onChange={(e) => setEdit({ ...edit, cost: e.target.value })} />
            <span className="muted">опция появится в блоке «Опции РФ» позиции, строка уйдёт из запроса заводу</span></div>}
          <label className="f">Комментарий{["agreed", "cannot"].includes(edit.decision) ? " (обязательно: с кем и как согласовано / почему не можем)" : ""}
            <textarea rows={2} value={edit.comment} onChange={(e) => setEdit({ ...edit, comment: e.target.value })} /></label>
          <div className="row dev-tools-row">
            <button className="btn primary" disabled={busy} onClick={save}>Сохранить решение</button>
            <button className="btn ghost" disabled={busy} onClick={() => setEdit(null)}>Отмена</button>
          </div>
        </div>)}
    </div>
  );
}
