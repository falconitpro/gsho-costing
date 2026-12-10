import { Fragment, useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import type { Deal } from "../types";
import { askPrompt } from "./Dialogs";
import { toast } from "../toast";

/** D-316 (этап 5а): запрос клиента — файлы ТЗ → проверяемый список машин → позиции сделки.
 *  ИИ предлагает черновик; подтверждает человек (при включённой настройке — КД или ЗГД). Новая версия ТЗ — построчное сравнение. */
interface Src { file?: string; page?: number | null; sheet?: string; quote?: string; qty_quote?: string; verified?: boolean; manual?: boolean }
interface Req { key: string; name: string; unit: string; value: string; quote: string; file: string; page: number | null; sheet: string; required: boolean; disputed: boolean; verified: boolean; note: string }
interface Item { id: string; no: number; client_text: string; machine_type: string; proposed_model: string; qty: number | null; site: string; source: Src; flags: string[]; requirements: Req[]; removed: boolean; position_id: string | null }
interface Change { id: string; kind: string; title: string; field_title?: string; old?: unknown; new?: unknown; item?: { qty: number | null; machine_type: string }; quote?: string; source?: Src; decision: string; by_name?: string; at?: string }
interface Conflict { id: string; text: string; quotes: (Src & { quote: string })[]; resolved: boolean; comment: string; by_name?: string }
interface Version {
  id: string; version: number; status: string; status_title: string; files: { name: string; pages?: number; sheets?: number }[]; unread: { file: string; page: number | null; sheet: string; reason: string }[];
  incomplete: boolean; incomplete_ack: string; conflicts: Conflict[]; changes: Change[]; total_qty: number | null; summary: string; model: string; needs_approval: boolean;
  submitted_by: string; confirmed_by: string; confirmed_at: string | null; return_comment: string; created_at: string; items: Item[]; blockers: string[]; warnings: string[]; can_approve: boolean;
}
interface ListOut { versions: Version[]; approval_required: boolean; machine_types: string[]; can_edit: boolean }
interface FileRow { id: string; name: string; category: string }

const KIND: Record<string, string> = { add: "новая машина", remove: "машина исключена", field: "изменено", req_add: "новое требование", req_change: "требование изменено", req_remove: "требование снято" };
const where = (s?: Src) => !s ? "" : [s.file, s.page ? `стр. ${s.page}` : "", s.sheet ? `лист «${s.sheet}»` : ""].filter(Boolean).join(", ");
const val = (v: unknown) => v === null || v === undefined || v === "" ? "—" : typeof v === "object" ? String((v as { value?: string }).value ?? "") : String(v);

export default function ClientRequestTab({ deal, reload }: { deal: Deal; reload: () => void }) {
  const [data, setData] = useState<ListOut | null>(null);
  const [files, setFiles] = useState<FileRow[]>([]);
  const [pick, setPick] = useState<string[]>([]);
  const [upl, setUpl] = useState<File[]>([]);
  const [vid, setVid] = useState<string>("");
  const [open, setOpen] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const base = `/api/deals/${deal.id}/client-requests`;

  const load = () => api.get<ListOut>(base).then((d) => { setData(d); setVid((v) => (d.versions.some((x) => x.id === v) ? v : d.versions[0]?.id || "")); }).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); api.get<FileRow[]>(`/api/deal-spec/deals/${deal.id}/files`).then(setFiles).catch(() => setFiles([])); }, [deal.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true); setErr("");
    try { const r = await fn(); if (r && typeof r === "object" && "versions" in (r as object)) setData(r as ListOut); await load(); if (done) toast(done); return r; }
    catch (e) { setErr((e as Error).message); return null; }
    finally { setBusy(false); }
  };
  if (!data) return <div className="card">{err ? <div className="alert error">{err}</div> : "Загрузка…"}</div>;
  const v = data.versions.find((x) => x.id === vid) || data.versions[0];
  const draft = v && v.status === "draft" && data.can_edit;
  const busyNew = data.versions.some((x) => x.status === "draft" || x.status === "approval");
  const live = v ? v.items.filter((i) => !i.removed) : [];
  const total = live.reduce((a, i) => a + (i.qty || 0), 0);

  const parse = () => run(async () => {
    const fd = new FormData();
    fd.append("attachment_ids", pick.join(","));
    upl.forEach((f) => fd.append("files", f));
    const r = await api.form<Version>(`${base}/parse`, fd);
    setVid(r.id); setPick([]); setUpl([]);
  }, "Черновик запроса создан — проверьте строки");
  const patch = (it: Item, body: Partial<Item>) => run(() => api.patch(`${base}/${v!.id}/items/${it.id}`, body));
  const decide = (c: Change, decision: "accept" | "reject") => run(() => api.post(`${base}/${v!.id}/changes/${c.id}`, { decision }));
  const resolve = async (c: Conflict) => { const t = await askPrompt(`Противоречие: ${c.text}\n\nКакое значение берём и почему (например, «уточнили у клиента письмом от …»):`); if (t) run(() => api.post(`${base}/${v!.id}/conflicts/${c.id}`, { comment: t })); };
  const submit = () => run(async () => {
    const r = await api.post<Version & { result: { created: string[]; updated: string[] } | null }>(`${base}/${v!.id}/submit`);
    if (r.result) reload();
  }, v && v.needs_approval && !v.can_approve ? "Отправлено на подтверждение КД / ЗГД" : "Позиции созданы");
  const approve = () => run(async () => { await api.post(`${base}/${v!.id}/approve`); reload(); }, "Подтверждено, позиции созданы");
  const back = async () => { const t = await askPrompt("Что исправить менеджеру?"); if (t) run(() => api.post(`${base}/${v!.id}/return`, { comment: t }), "Возвращено на доработку"); };
  const addRow = () => run(() => api.post(`${base}/${v!.id}/items`, { client_text: "Новая машина" }));
  const setReq = (it: Item, i: number, p: Partial<Req>) => patch(it, { requirements: it.requirements.map((r, k) => (k === i ? { ...r, ...p } : r)) });
  const addReq = async (it: Item) => { const n = await askPrompt("Параметр (например, «Грузоподъёмность»):"); if (n) patch(it, { requirements: [...it.requirements, { name: n, value: "", unit: "", quote: "", file: "", page: null, sheet: "", required: false, disputed: false, verified: false, note: "", key: "" }] }); };

  return (
    <>
      {err && <div className="alert error">{err}</div>}
      <div className="card">
        <div className="section-head">
          <h2>Запрос клиента</h2>
          {data.versions.length > 0 && <select className="creq-ver" value={v?.id} onChange={(e) => setVid(e.target.value)} aria-label="Версия запроса">
            {data.versions.map((x) => <option key={x.id} value={x.id}>v{x.version} · {x.status_title} · {fmtDate(x.created_at)}</option>)}
          </select>}
        </div>
        <p className="muted">ТЗ клиента разбирается в список машин: как написал клиент, вид техники по каталогу и предложенная модель, количество и требования
          со ссылкой на страницу или лист. ИИ готовит черновик, позиции создаются только после подтверждения{data.approval_required ? " КД или ЗГД" : " менеджером"}.</p>
        {data.can_edit && !busyNew && (
          <div className="creq-new">
            <div className="creq-files">
              {files.length === 0 && <span className="muted">В сделке нет файлов клиента — загрузите их здесь или во вкладке «Документы».</span>}
              {files.map((f) => <label key={f.id} className="chk"><input type="checkbox" checked={pick.includes(f.id)} onChange={(e) => setPick(e.target.checked ? [...pick, f.id] : pick.filter((x) => x !== f.id))} /> {f.name}</label>)}
              <label className="btn">Загрузить файлы<input type="file" multiple hidden onChange={(e) => setUpl([...upl, ...Array.from(e.target.files || [])])} /></label>
              {upl.map((f) => <span key={f.name} className="badge">{f.name}</span>)}
            </div>
            <div className="row creq-actions">
              <button className="btn primary" disabled={busy || (pick.length === 0 && upl.length === 0)} onClick={parse}>{busy ? "Разбираю…" : data.versions.length ? "Разобрать новую версию ТЗ" : "Разобрать ТЗ"}</button>
              <button className="btn secondary" disabled={busy} onClick={() => run(async () => { const r = await api.post<Version>(`${base}/manual`); setVid(r.id); })}>Список вручную</button>
            </div>
          </div>
        )}
        {!v && <p className="muted">Версий запроса пока нет.</p>}
      </div>

      {v && (
        <div className="card">
          <div className="section-head">
            <h3>Версия {v.version} — <span className={`badge ${v.status === "confirmed" ? "ok" : v.status === "approval" ? "warn" : v.status === "draft" ? "info" : ""}`}>{v.status_title}</span></h3>
            <span className="muted">строк: {live.length} · машин: {total}{v.total_qty !== null ? ` · в ТЗ названо ${v.total_qty}` : ""}{v.confirmed_by ? ` · подтвердил ${v.confirmed_by}` : ""}</span>
          </div>
          {v.summary && <p>{v.summary}</p>}
          {v.files.length > 0 && <p className="muted">Файлы: {v.files.map((f) => f.name + (f.pages ? ` (${f.pages} стр.)` : f.sheets ? ` (${f.sheets} лист.)` : "")).join("; ")}</p>}
          {v.return_comment && <div className="alert warn">Возвращено на доработку: {v.return_comment}</div>}
          {v.incomplete && (
            <div className="alert warn">
              <b>Проверка неполная.</b> Не прочитано: {v.unread.map((u) => `${u.file}${u.page ? `, стр. ${u.page}` : ""}${u.sheet ? `, лист «${u.sheet}»` : ""} — ${u.reason}`).join("; ")}.
              {v.incomplete_ack ? <> Проверено вручную: {v.incomplete_ack}.</> : draft && <> <button className="btn small" onClick={() => run(() => api.post(`${base}/${v.id}/ack-incomplete`))}>Я проверил эти страницы вручную</button></>}
            </div>
          )}
          {v.conflicts.length > 0 && (
            <div className="creq-block">
              <h4>Противоречия в ТЗ</h4>
              <ul className="creq-list">{v.conflicts.map((c) => (
                <li key={c.id} className={c.resolved ? "" : "creq-open"}>
                  <b>{c.text}</b>
                  {c.quotes.map((q, i) => <div key={i} className="creq-quote">«{q.quote}» <span className="muted">{where(q)}</span></div>)}
                  {c.resolved ? <div className="muted">Решение: {c.comment}{c.by_name ? ` — ${c.by_name}` : ""}</div> : draft && <button className="btn small" onClick={() => resolve(c)}>Решение</button>}
                </li>))}</ul>
            </div>
          )}
          {v.changes.length > 0 && (
            <div className="creq-block">
              <h4>Отличия от прежней версии</h4>
              <div className="creq-scroll"><table className="no-cards creq-table">
                <thead><tr><th>Что</th><th>Строка</th><th>Было</th><th>Стало</th><th>Источник</th><th>Решение</th></tr></thead>
                <tbody>{v.changes.map((c) => (
                  <tr key={c.id}>
                    <td>{KIND[c.kind] || c.kind}{c.field_title ? `: ${c.field_title}` : ""}</td>
                    <td>{c.title}</td>
                    <td>{c.kind === "add" ? "—" : val(c.old)}</td>
                    <td>{c.kind === "add" ? `${c.item?.machine_type || "вид не распознан"}, ${c.item?.qty ?? "?"} шт.` : c.kind === "remove" ? "исключить" : val(c.new)}</td>
                    <td>{c.quote ? <>«{c.quote}»<br /></> : null}<span className="muted">{where(c.source)}</span></td>
                    <td>{c.decision === "pending" ? (draft ? <span className="row creq-dec"><button className="btn small primary" disabled={busy} onClick={() => decide(c, "accept")}>Применить</button><button className="btn small ghost" disabled={busy} onClick={() => decide(c, "reject")}>Оставить прежнее</button></span> : <span className="badge warn">ждёт решения</span>)
                      : <span className={`badge ${c.decision === "accepted" ? "ok" : ""}`}>{c.decision === "accepted" ? "применено" : "оставлено прежнее"}{c.by_name ? ` · ${c.by_name}` : ""}</span>}</td>
                  </tr>))}</tbody>
              </table></div>
            </div>
          )}

          <div className="creq-scroll"><table className="no-cards creq-table">
            <thead><tr><th>№</th><th>Как написал клиент</th><th>Вид техники по каталогу</th><th>Предложенная модель</th><th className="num">Кол-во</th><th>Источник</th><th>Проверить</th><th /></tr></thead>
            <tbody>{v.items.map((it) => (
              <Fragment key={it.id}>
                <tr className={it.removed ? "creq-removed" : ""}>
                  <td>{it.no}</td>
                  <td>{draft ? <input defaultValue={it.client_text} onBlur={(e) => e.target.value !== it.client_text && patch(it, { client_text: e.target.value })} aria-label="Как написал клиент" /> : it.client_text}</td>
                  <td>{draft ? <select value={it.machine_type} onChange={(e) => patch(it, { machine_type: e.target.value })} aria-label="Вид техники">
                    <option value="">— выберите —</option>{data.machine_types.map((t) => <option key={t} value={t}>{t}</option>)}</select> : it.machine_type || "—"}</td>
                  <td>{draft ? <input defaultValue={it.proposed_model} onBlur={(e) => e.target.value !== it.proposed_model && patch(it, { proposed_model: e.target.value })} aria-label="Модель" /> : it.proposed_model || "—"}</td>
                  <td className="num">{draft ? <input className="creq-qty" type="number" min={1} defaultValue={it.qty ?? ""} onBlur={(e) => Number(e.target.value) !== it.qty && Number(e.target.value) > 0 && patch(it, { qty: Number(e.target.value) })} aria-label="Количество" /> : it.qty ?? "—"}</td>
                  <td>{it.source?.quote ? <span className="creq-quote">«{it.source.quote}»</span> : null} <span className="muted">{it.source?.manual ? "введено вручную" : where(it.source)}</span></td>
                  <td>{it.removed ? <span className="badge">исключена</span> : it.flags.map((f) => <div key={f} className="badge warn creq-flag">{f}</div>)}{it.position_id && <span className="badge ok">позиция создана</span>}</td>
                  <td className="creq-tools">
                    <button className="btn small ghost" onClick={() => setOpen(open === it.id ? "" : it.id)}>Требования ({it.requirements.length})</button>
                    {draft && <button className="btn small ghost" onClick={() => patch(it, { removed: !it.removed })}>{it.removed ? "Вернуть" : "Исключить"}</button>}
                  </td>
                </tr>
                {open === it.id && (
                  <tr className="creq-reqs"><td colSpan={8}>
                    <table className="no-cards creq-table">
                      <thead><tr><th>Параметр</th><th>Требование клиента</th><th>Ед.</th><th>Обяз.</th><th>Спорное</th><th>Источник</th></tr></thead>
                      <tbody>{it.requirements.map((r, i) => (
                        <tr key={r.key || i} className={r.disputed ? "creq-open" : ""}>
                          <td>{r.name}</td>
                          <td>{draft ? <input defaultValue={r.value} onBlur={(e) => e.target.value !== r.value && setReq(it, i, { value: e.target.value })} aria-label="Требование" /> : r.value}
                            {!r.verified && r.quote && <div className="badge warn creq-flag">{r.note || "не подтверждено"}</div>}</td>
                          <td>{r.unit}</td>
                          <td><input type="checkbox" disabled={!draft} checked={r.required} onChange={(e) => setReq(it, i, { required: e.target.checked })} aria-label="Обязательное" /></td>
                          <td><input type="checkbox" disabled={!draft} checked={r.disputed} onChange={(e) => setReq(it, i, { disputed: e.target.checked })} aria-label="Спорное" /></td>
                          <td>{r.quote ? <span className="creq-quote">«{r.quote}»</span> : <span className="muted">вручную</span>} <span className="muted">{where(r)}</span></td>
                        </tr>))}</tbody>
                    </table>
                    {draft && <button className="btn small add" onClick={() => addReq(it)}>Добавить требование</button>}
                  </td></tr>
                )}
              </Fragment>
            ))}</tbody>
          </table></div>
          {draft && <button className="btn add" disabled={busy} onClick={addRow}>Добавить машину</button>}

          {v.warnings.length > 0 && <div className="alert warn">Проверьте: {v.warnings.join("; ")}</div>}
          {(draft || v.status === "approval") && v.blockers.length > 0 && <div className="alert info">До подтверждения: {v.blockers.join("; ")}</div>}
          <div className="row creq-actions">
            {draft && <button className="btn primary" disabled={busy || v.blockers.length > 0} onClick={submit}>
              {v.needs_approval && !v.can_approve ? "Отправить на подтверждение КД / ЗГД" : v.version > 1 ? "Подтвердить и обновить позиции" : "Подтвердить и создать позиции"}</button>}
            {draft && <button className="btn ghost" disabled={busy} onClick={() => run(() => api.del(`${base}/${v.id}`), "Черновик удалён")}>Удалить черновик</button>}
            {v.status === "approval" && v.can_approve && <><button className="btn primary" disabled={busy || v.blockers.length > 0} onClick={approve}>Подтвердить список и создать позиции</button>
              <button className="btn secondary" disabled={busy} onClick={back}>Вернуть менеджеру</button></>}
            {v.status === "approval" && !v.can_approve && <span className="muted">Ждёт подтверждения КД или ЗГД (отправил {v.submitted_by}).</span>}
          </div>
          {v.model && <p className="muted small">Черновик подготовлен ИИ ({v.model}); значения и статусы подтверждает человек.</p>}
        </div>
      )}
    </>
  );
}
