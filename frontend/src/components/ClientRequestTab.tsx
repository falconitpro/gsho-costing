import { Fragment, useEffect, useState } from "react";
import NewMachineType from "./NewMachineType";
import { api, fmtDate } from "../api";
import type { Deal } from "../types";
import { askPrompt } from "./Dialogs";
import { toast } from "../toast";
import "./clientRequest.css";

/** D-316 (этап 5а): запрос клиента — файлы ТЗ → проверяемый список машин → позиции сделки.
 *  ИИ предлагает черновик; подтверждает человек (при включённой настройке — КД или ЗГД). Новая версия ТЗ — построчное сравнение. */
interface Src { file?: string; page?: number | null; sheet?: string; quote?: string; qty_quote?: string; verified?: boolean; manual?: boolean; pick?: { model: string; factory: string; origin: string; carry: number } }
interface Req { key: string; name: string; unit: string; value: string; quote: string; file: string; page: number | null; sheet: string; required: boolean; disputed: boolean; verified: boolean; note: string; field?: string; field_name?: string; hint?: string; unlinked?: boolean; shared?: boolean }
interface Item { id: string; no: number; client_text: string; machine_type: string; proposed_model: string; qty: number | null; site: string; source: Src; flags: string[]; requirements: Req[]; removed: boolean; profile: string; position_id: string | null }
interface Change { id: string; kind: string; title: string; field_title?: string; old?: unknown; new?: unknown; item?: { qty: number | null; machine_type: string }; quote?: string; source?: Src; decision: string; by_name?: string; at?: string }
interface Conflict { id: string; text: string; auto?: string; options?: string[]; quotes: (Src & { quote: string })[]; resolved: boolean; comment: string; by_name?: string }
interface Version {
  id: string; version: number; status: string; status_title: string; files: { name: string; pages?: number; sheets?: number }[]; unread: { file: string; page: number | null; sheet: string; reason: string }[];
  incomplete: boolean; incomplete_ack: string; conflicts: Conflict[]; changes: Change[]; total_qty: number | null; summary: string; model: string; needs_approval: boolean;
  submitted_by: string; confirmed_by: string; confirmed_at: string | null; return_comment: string; created_at: string; items: Item[]; blockers: string[]; warnings: string[]; can_approve: boolean; kind_title: string;
  analysis: { ai?: boolean; note?: string; common?: { rows: Req[]; state: string; added?: number; by_name?: string }; terms?: (Src & { quote: string })[]; journal?: { file: string; parts: number; chars: number; ocr: number; unread: number; status: string }[] };
  review: { machines: number; units: number; requirements: number; auto: number; check: number; linked: number; attention: number; conflicts: number; changes: number; simple: number; unread: number; common: number;
    items: Record<string, { check: string[]; reqs: { no: number; reason: string }[] }> };
}
interface ListOut { versions: Version[]; approval_required: boolean; machine_types: string[]; can_edit: boolean; profiles: Record<string, string> }
interface Model { ref: string; model: string; factory: string; trademark: string; catalog: boolean; deals: number; origin: string; carry: number;
  fit: { ok: number; off: number; none: number; total: number }; deviations: { name: string; requirement: string; value: string }[] }
interface Questions { items: { kind: string; text: string }[]; letter: string }
interface FileRow { id: string; name: string; category: string }

const KIND: Record<string, string> = { add: "новая машина", remove: "машина исключена", field: "изменено", req_add: "новое требование", req_change: "требование изменено", req_remove: "требование снято" };
const where = (s?: Src) => !s ? "" : [s.file, s.page ? `стр. ${s.page}` : "", s.sheet ? `лист «${s.sheet}»` : ""].filter(Boolean).join(", ");
const val = (v: unknown) => v === null || v === undefined || v === "" ? "—" : typeof v === "object" ? String((v as { value?: string }).value ?? "") : String(v);

export default function ClientRequestTab({ deal, reload }: { deal: Deal; reload: () => void }) {
  const [data, setData] = useState<ListOut | null>(null);
  const [files, setFiles] = useState<FileRow[]>([]);
  const [pick, setPick] = useState<string[]>([]);
  const [upl, setUpl] = useState<File[]>([]);
  const [text, setText] = useState("");
  const [vid, setVid] = useState<string>("");
  const [open, setOpen] = useState<string>("");
  const [full, setFull] = useState(false);
  const [asked, ask] = useState(false);
  const [qs, setQs] = useState<Questions | null>(null);
  const [sug, setSug] = useState<{ id: string; rows: Model[] } | null>(null);
  const [newType, setNewType] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const base = `/api/deals/${deal.id}/client-requests`;

  const load = () => api.get<ListOut>(base).then((d) => { setData(d); setVid((v) => (d.versions.some((x) => x.id === v) ? v : d.versions[0]?.id || "")); }).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); api.get<FileRow[]>(`/api/deal-spec/deals/${deal.id}/files`).then(setFiles).catch(() => setFiles([])); }, [deal.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  const current = data?.versions.find((x) => x.id === vid) || data?.versions[0];
  useEffect(() => {
    if (!asked || !current) return;
    let live = true;
    api.get<Questions>(`${base}/${current.id}/questions`).then((q) => live && setQs(q)).catch(() => live && setQs({ items: [], letter: "" }));
    return () => { live = false; };
  }, [asked, current, base]);

  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true); setErr("");
    try { const r = await fn(); await load(); if (done) toast(done); return r; }
    catch (e) { setErr((e as Error).message); return null; }
    finally { setBusy(false); }
  };
  if (!data) return <div className="creq"><p role="status">{err || "Загрузка…"}</p></div>;
  const v = current;
  const draft = !!v && v.status === "draft" && data.can_edit;
  const busyNew = data.versions.some((x) => x.status === "draft" || x.status === "approval");
  const rv = v?.review;
  const todo = rv ? rv.check + rv.attention + rv.conflicts + rv.changes + (rv.unread ? 1 : 0) + (rv.common ? 1 : 0) : 0;
  const shared = v?.analysis.common;

  const parse = () => run(async () => {
    const fd = new FormData();
    fd.append("attachment_ids", pick.join(","));
    fd.append("text", text);
    upl.forEach((f) => fd.append("files", f));
    const r = await api.form<Version>(`${base}/parse`, fd);
    setVid(r.id); setPick([]); setUpl([]); setText(""); setOpen("");
  }, "Черновик готов — проверьте только отмеченное");
  const patch = (it: Item, body: Partial<Item> & { pick?: string }) => run(() => api.patch(`${base}/${v!.id}/items/${it.id}`, body));
  const decide = (c: Change, decision: "accept" | "reject") => run(() => api.post(`${base}/${v!.id}/changes/${c.id}`, { decision }));
  const resolve = async (c: Conflict) => { const t = await askPrompt(`Противоречие: ${c.text}\n\nКакое значение берём и почему (например, «уточнили у клиента письмом от …»)?`); if (t) run(() => api.post(`${base}/${v!.id}/conflicts/${c.id}`, { comment: t })); };
  const take = (c: Conflict, value: string) => run(() => api.post(`${base}/${v!.id}/conflicts/${c.id}`, { value }), "Значение выбрано, второе убрано из списка");
  const common = (action: "apply" | "skip") => run(() => api.post(`${base}/${v!.id}/common`, { action }), action === "apply" ? "Общие условия добавлены в машины" : "Общие условия оставлены без переноса");
  const submit = () => run(async () => {
    const r = await api.post<Version & { result: { created: string[]; updated: string[] } | null }>(`${base}/${v!.id}/submit`);
    if (r.result) reload();
  }, v && v.needs_approval && !v.can_approve ? "Отправлено на подтверждение КД / ЗГД" : "Позиции созданы — можно переходить в «Технику»");
  const approve = () => run(async () => { await api.post(`${base}/${v!.id}/approve`); reload(); }, "Подтверждено, позиции созданы");
  const back = async () => { const t = await askPrompt("Что исправить менеджеру?"); if (t) run(() => api.post(`${base}/${v!.id}/return`, { comment: t }), "Возвращено на доработку"); };
  const addRow = () => run(() => api.post(`${base}/${v!.id}/items`, { client_text: "Новая машина" }));
  const setReq = (it: Item, i: number, p: Partial<Req>) => patch(it, { requirements: it.requirements.map((r, k) => (k === i ? { ...r, ...p } : r)) });
  const addReq = async (it: Item) => { const n = await askPrompt("Параметр (например, «Грузоподъёмность»):"); if (n) patch(it, { requirements: [...it.requirements, { name: n, value: "", unit: "", quote: "", file: "", page: null, sheet: "", required: false, disputed: false, verified: true, note: "", key: "" }] }); };
  const suggest = (it: Item) => sug?.id === it.id ? setSug(null) : api.get<Model[]>(`${base}/${v!.id}/items/${it.id}/models`).then((rows) => setSug({ id: it.id, rows })).catch((e) => setErr((e as Error).message));
  const copy = () => navigator.clipboard.writeText(qs?.letter || "").then(() => toast("Текст письма скопирован"), () => setErr("Не удалось скопировать — выделите текст вручную"));
  const pending = v ? v.changes.filter((c) => c.decision === "pending") : [];
  const settled = v ? v.changes.filter((c) => c.decision !== "pending") : [];

  return (
    <div className="creq">
      {err && <p className="creqErr" role="alert">{err}</p>}
      <header className="creqHead">
        <h2>Запрос клиента</h2>
        {data.versions.length > 0 && <select value={v?.id} onChange={(e) => { setVid(e.target.value); setQs(null); setOpen(""); }} aria-label="Версия запроса">
          {data.versions.map((x) => <option key={x.id} value={x.id}>Версия {x.version} · {x.status_title} · {fmtDate(x.created_at)}</option>)}
        </select>}
      </header>

      {data.can_edit && !busyNew && (
        <section className="creqIn" aria-label="Входящий пакет клиента">
          <textarea rows={3} value={text} maxLength={150000} onChange={(e) => setText(e.target.value)} aria-label="Текст письма клиента"
            placeholder="Вставьте текст письма или сообщения клиента. Файлы можно приложить ниже — вместе с текстом или вместо него." />
          <div className="creqFiles">
            {files.map((f) => <label key={f.id}><input type="checkbox" checked={pick.includes(f.id)} onChange={(e) => setPick(e.target.checked ? [...pick, f.id] : pick.filter((x) => x !== f.id))} /> {f.name}</label>)}
            <label className="creqBtn">Приложить файлы<input type="file" multiple hidden onChange={(e) => setUpl([...upl, ...Array.from(e.target.files || [])].slice(0, 10))} /></label>
            {upl.map((f, i) => <span key={f.name + i} className="creqChip">{f.name} <button type="button" aria-label={"Убрать " + f.name} onClick={() => setUpl(upl.filter((_, k) => k !== i))}>×</button></span>)}
          </div>
          <div className="creqBar">
            <button type="button" className="creqMain" disabled={busy || (!pick.length && !upl.length && text.trim().length < 8)} onClick={parse}>
              {busy ? "Разбираю…" : data.versions.length ? "Разобрать новую редакцию" : "Разобрать запрос"}</button>
            <button type="button" className="creqLink" disabled={busy} onClick={() => run(async () => { const r = await api.post<Version>(`${base}/manual`); setVid(r.id); })}>Составить список вручную</button>
            <span className="creqNote">Письмо, DOC, DOCX, XLSX, PDF, сканы и фото в любом сочетании. Формального ТЗ может не быть: достаточно модели, опросного листа или закупочной документации.</span>
          </div>
        </section>
      )}
      {!v && <p className="creqNote">Версий запроса пока нет.</p>}

      {v && rv && (
        <section className="creqCard">
          <div className="creqTitle">
            <h3>Версия {v.version}</h3>
            <span className={"creqState " + v.status}>{v.status_title}</span>
            {v.kind_title && <span className="creqNote">{v.kind_title}</span>}
            {v.confirmed_by && <span className="creqNote">подтвердил {v.confirmed_by}</span>}
          </div>
          <dl className="creqStats">
            <div><dt>Машин</dt><dd>{rv.machines}{rv.units ? <small> · {rv.units} ед.</small> : null}{v.total_qty !== null && v.total_qty !== rv.units ? <small> · в запросе названо {v.total_qty}</small> : null}</dd></div>
            <div><dt>Требований</dt><dd>{rv.requirements}</dd></div>
            <div><dt>Закрыто автоматически</dt><dd>{rv.auto}</dd></div>
            <div className={todo ? "creqTodo" : ""}><dt>Требует решения</dt><dd>{todo}</dd></div>
            <div><dt>Привязано к полям карты</dt><dd>{rv.linked}</dd></div>
          </dl>
          {v.summary && <p>{v.summary}</p>}
          {v.analysis.ai === false && <p className="creqWarn">Разобрано без ИИ{v.analysis.note ? ` (${v.analysis.note})` : ""}: машины найдены по названию и количеству, требования отнесены к машине, названной выше по тексту. Проверьте состав.</p>}
          {v.return_comment && <p className="creqWarn">Возвращено на доработку: {v.return_comment}</p>}

          {!!v.analysis.journal?.length && (
            <details className="creqFold">
              <summary>Журнал чтения · файлов: {v.analysis.journal.length}{v.unread.length ? ` · не прочитано частей: ${v.unread.length}` : " · всё прочитано"}</summary>
              <div className="creqScroll"><table>
                <thead><tr><th>Источник</th><th>Состояние</th><th className="num">Частей</th><th className="num">Знаков</th><th className="num">Распознано со скана</th><th>Не прочитано</th></tr></thead>
                <tbody>{v.analysis.journal.map((j) => (
                  <tr key={j.file}><td>{j.file}</td><td>{j.status}</td><td className="num">{j.parts}</td><td className="num">{j.chars.toLocaleString("ru-RU")}</td><td className="num">{j.ocr || "—"}</td>
                    <td>{v.unread.filter((u) => u.file === j.file).map((u) => `${u.page ? `стр. ${u.page}` : u.sheet ? `лист «${u.sheet}»` : "файл"} — ${u.reason}`).join("; ") || "—"}</td></tr>))}</tbody>
              </table></div>
            </details>
          )}

          {(v.incomplete || v.conflicts.some((c) => !c.resolved) || pending.length > 0 || rv.common > 0) && (
            <div className="creqQueue">
              <h4>Требует решения</h4>
              {v.incomplete && !v.incomplete_ack && (
                <div className="creqTask">
                  <div><b>Часть файлов не прочитана.</b> {v.unread.map((u) => `${u.file}${u.page ? `, стр. ${u.page}` : ""}${u.sheet ? `, лист «${u.sheet}»` : ""} — ${u.reason}`).join("; ")}.</div>
                  {draft && <button type="button" className="creqBtn" disabled={busy} onClick={() => run(() => api.post(`${base}/${v.id}/ack-incomplete`))}>Проверил вручную</button>}
                </div>
              )}
              {rv.common > 0 && shared && (
                <div className="creqTask">
                  <div><b>Общие условия объекта: {shared.rows.length}.</b> Клиент назвал их один раз для всех машин. Своё значение машины не заменяется.
                    {shared.rows.map((r) => <div key={r.key} className="creqQuote"><b>{r.name}:</b> {r.value}{r.unit && !r.value.includes(r.unit) ? ` ${r.unit}` : ""}{r.verified ? "" : ` — ${r.note || "не подтверждено текстом"}`} · {where(r)}</div>)}</div>
                  {draft && <span className="creqPair">
                    <button type="button" className="creqBtn" disabled={busy} onClick={() => common("apply")}>Добавить во все машины</button>
                    <button type="button" className="creqLink" disabled={busy} onClick={() => common("skip")}>Не переносить</button>
                  </span>}
                </div>
              )}
              {v.conflicts.filter((c) => !c.resolved).map((c) => (
                <div key={c.id} className="creqTask">
                  <div><b>{c.text}</b>{c.quotes.map((q, i) => <div key={i} className="creqQuote">«{q.quote}» {where(q)}</div>)}</div>
                  {draft && <span className="creqPair">
                    {c.auto === "dup" && (c.options || []).map((o) => <button key={o} type="button" className="creqBtn" disabled={busy} onClick={() => take(c, o)}>Берём «{o}»</button>)}
                    <button type="button" className={c.auto === "dup" ? "creqLink" : "creqBtn"} disabled={busy} onClick={() => resolve(c)}>{c.auto === "dup" ? "Оба условия верны — пояснить" : "Записать решение"}</button>
                  </span>}
                </div>
              ))}
              {pending.length > 0 && (
                <>
                  <div className="creqTask">
                    <div><b>Новая редакция отличается от подтверждённой: {pending.length}.</b> Подтверждённые значения не меняются, пока отличие не принято.</div>
                    {draft && rv.simple > 0 && <button type="button" className="creqMain" disabled={busy} onClick={() => run(() => api.post(`${base}/${v.id}/changes`), "Однозначные отличия приняты")}>Принять однозначные · {rv.simple}</button>}
                  </div>
                  <div className="creqScroll"><table>
                    <thead><tr><th>Что изменилось</th><th>Машина</th><th>Было</th><th>Стало</th><th>Источник</th><th>Решение</th></tr></thead>
                    <tbody>{pending.map((c) => (
                      <tr key={c.id}>
                        <td>{KIND[c.kind] || c.kind}{c.field_title ? `: ${c.field_title}` : ""}</td>
                        <td>{c.title}</td>
                        <td>{c.kind === "add" ? "—" : val(c.old)}</td>
                        <td>{c.kind === "add" ? `${c.item?.machine_type || "вид не распознан"}, ${c.item?.qty ?? "?"} шт.` : c.kind === "remove" || c.kind === "req_remove" ? "исключить" : val(c.new)}</td>
                        <td>{c.quote ? <span className="creqQuote">«{c.quote}» </span> : null}{where(c.source)}</td>
                        <td>{draft ? <span className="creqPair"><button type="button" className="creqBtn" disabled={busy} onClick={() => decide(c, "accept")}>Принять</button>
                          <button type="button" className="creqLink" disabled={busy} onClick={() => decide(c, "reject")}>Оставить прежнее</button></span> : "ждёт решения"}</td>
                      </tr>))}</tbody>
                  </table></div>
                </>
              )}
            </div>
          )}

          {!!v.analysis.terms?.length && (
            <details className="creqFold">
              <summary>Условия сделки в запросе · {v.analysis.terms.length}</summary>
              <p className="creqNote">Срок, гарантия и оплата — не технические требования: в карту «Техники» они не попадают. Учтите их в «Шапке и условиях».</p>
              <ul className="creqDone">{v.analysis.terms.map((t, i) => <li key={i}>«{t.quote}» <span className="creqQuote">{where(t)}</span></li>)}</ul>
            </details>
          )}

          <details className="creqFold" onToggle={(e) => ask((e.target as HTMLDetailsElement).open)}>
            <summary>Вопросы клиенту · черновик письма</summary>
            {!qs ? <p className="creqNote">Готовим вопросы…</p> : !qs.items.length ? <p className="creqNote">Вопросов к клиенту нет: противоречий, пропусков и нечитаемых страниц не найдено.</p> : (
              <>
                <textarea className="creqLetter" readOnly rows={Math.min(14, qs.items.length + 6)} value={qs.letter} aria-label="Черновик письма клиенту" />
                <div className="creqBar"><button type="button" className="creqBtn" onClick={copy}>Скопировать текст</button>
                  <span className="creqNote">Письмо не отправляется из CRM. Ответ клиента добавьте новой редакцией запроса.</span></div>
              </>
            )}
          </details>

          <div className="creqScroll"><table className="creqMachines">
            <thead><tr><th>№</th><th>Как написал клиент</th><th>Вид техники</th><th>Исполнение для «Техники»</th><th>Модель</th><th className="num">Кол-во</th><th>Проверить</th><th></th></tr></thead>
            <tbody>{v.items.map((it) => {
              const mark = rv.items[it.id] || { check: [], reqs: [] };
              const shown = full || !mark.reqs.length ? it.requirements.map((r, i) => ({ r, i })) : mark.reqs.map((m) => ({ r: it.requirements[m.no], i: m.no }));
              return (
              <Fragment key={it.id}>
                <tr className={it.removed ? "creqOff" : ""}>
                  <td>{it.no}</td>
                  <td>{draft ? <textarea rows={3} defaultValue={it.client_text} onBlur={(e) => e.target.value.trim() && e.target.value !== it.client_text && patch(it, { client_text: e.target.value })} aria-label="Как написал клиент" /> : it.client_text}
                    {it.source?.quote && !it.source.quote.includes(it.client_text) ? <div className="creqQuote">«{it.source.quote}»</div> : null}
                    <div className="creqQuote">{it.source?.manual ? "введено вручную" : where(it.source)}</div></td>
                  <td>{draft ? <select value={it.machine_type} onChange={(e) => patch(it, { machine_type: e.target.value })} aria-label="Вид техники">
                    <option value="">— выберите —</option>{it.machine_type && !data.machine_types.includes(it.machine_type) && <option value={it.machine_type}>{it.machine_type} (нет в каталоге)</option>}
                    {data.machine_types.map((t) => <option key={t} value={t}>{t}</option>)}</select> : it.machine_type || "—"}
                    {draft && !it.position_id && <button type="button" className="creqLink" onClick={() => setNewType(newType === it.id ? "" : it.id)}>Предложить новый тип</button>}</td>
                  <td>{draft ? <select value={it.profile} onChange={(e) => patch(it, { profile: e.target.value })} aria-label="Исполнение">
                    <option value="">— выберите —</option>{Object.entries(data.profiles).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select> : data.profiles[it.profile] || "—"}</td>
                  <td>{draft ? <input key={it.proposed_model} defaultValue={it.proposed_model} placeholder="не названа" onBlur={(e) => e.target.value !== it.proposed_model && patch(it, { proposed_model: e.target.value })} aria-label="Модель" /> : it.proposed_model || "—"}
                    {draft && it.machine_type && <button type="button" className="creqLink" onClick={() => suggest(it)}>{sug?.id === it.id ? "Скрыть подбор" : "Подобрать из базы"}</button>}
                    {it.source?.pick && <div className="creqQuote">{[it.source.pick.factory, it.source.pick.origin].filter(Boolean).join(" · ")}{it.source.pick.carry ? ` · известных значений: ${it.source.pick.carry} — не подтверждены заводом` : ""}</div>}</td>
                  <td className="num">{draft ? <input className="creqQty" type="number" min={1} key={it.qty ?? 0} defaultValue={it.qty ?? ""} onBlur={(e) => Number(e.target.value) !== it.qty && Number(e.target.value) > 0 && patch(it, { qty: Number(e.target.value) })} aria-label="Количество" /> : it.qty ?? "—"}</td>
                  <td>{it.removed ? "исключена" : mark.check.length || mark.reqs.length ? <>
                    {mark.check.map((f) => <div key={f} className="creqFlag">{f}</div>)}
                    {mark.reqs.length > 0 && <div className="creqFlag">требований к проверке: {mark.reqs.length}</div>}</> : <span className="creqOk">проверено автоматически</span>}
                    {it.position_id && <div className="creqQuote">позиция создана</div>}</td>
                  <td className="creqTools">
                    <button type="button" className="creqLink" aria-expanded={open === it.id} onClick={() => { setOpen(open === it.id ? "" : it.id); setFull(false); }}>Требования · {it.requirements.length}</button>
                    {draft && <button type="button" className="creqLink" onClick={() => patch(it, { removed: !it.removed })}>{it.removed ? "Вернуть" : "Исключить"}</button>}
                  </td>
                </tr>
                {newType === it.id && <tr><td colSpan={8}><NewMachineType dealId={deal.id} itemId={it.id} name={it.client_text.slice(0, 80)} onDone={() => { setNewType(""); load(); }}
                  onPick={(n) => { setNewType(""); patch(it, { machine_type: n }); }} onCancel={() => setNewType("")} /></td></tr>}
                {sug?.id === it.id && (
                  <tr className="creqReqs"><td colSpan={8}>
                    {sug.rows.length ? <>
                      <b>Модели из каталога и прошлых сделок — по требованиям клиента к этой машине</b>
                      <table className="creqPick">
                        <thead><tr><th>Модель</th><th>Изготовитель</th><th>Соответствие требованиям</th><th>Известные значения</th><th /></tr></thead>
                        <tbody>{sug.rows.map((m) => (
                          <tr key={m.ref}>
                            <td data-l="Модель"><b>{m.model}</b><div className="creqQuote">{[m.trademark, m.catalog ? "каталог" : "", m.deals ? `сделок: ${m.deals}` : ""].filter(Boolean).join(" · ")}</div></td>
                            <td data-l="Изготовитель">{m.factory || "—"}</td>
                            <td data-l="Соответствие">{m.fit.total ? <>{m.fit.ok} из {m.fit.total}{m.fit.off ? <> · <b className="creqDev">отклонений: {m.fit.off}</b></> : ""}{m.fit.none ? ` · нет данных: ${m.fit.none}` : ""}</> : "нет требований для сравнения"}
                              {m.deviations.map((d) => <div key={d.name + d.requirement} className="creqQuote">{d.name}: требуется «{d.requirement}», известно «{d.value}»</div>)}</td>
                            <td data-l="Известные значения">{m.carry ? <>{m.carry}<div className="creqQuote">{m.origin}</div></> : "нет"}</td>
                            <td><button type="button" className="creqBtn" disabled={busy} onClick={() => { setSug(null); patch(it, { pick: m.ref }); }}>Выбрать</button></td>
                          </tr>))}</tbody>
                      </table>
                      <div className="creqQuote">Известные значения переносятся как подсказки: каждое подтверждает или меняет завод. Отклонение не запрещает выбор — его существенность оценивается в «Технике».</div>
                    </> : <div className="creqQuote">В каталоге и прошлых сделках моделей этого вида нет.</div>}
                  </td></tr>
                )}
                {open === it.id && (
                  <tr className="creqReqs"><td colSpan={8}>
                    {mark.reqs.length > 0 && it.requirements.length > mark.reqs.length && <button type="button" className="creqLink" onClick={() => setFull(!full)}>
                      {full ? `Только требующие проверки · ${mark.reqs.length}` : `Показать все · ${it.requirements.length}`}</button>}
                    {shown.length > 0 && <table>
                      <thead><tr><th>Параметр</th><th>Требование клиента</th><th>Ед.</th><th>Поле карты</th><th>Обяз.</th><th>Источник</th></tr></thead>
                      <tbody>{shown.map(({ r, i }) => {
                        const why = mark.reqs.find((m) => m.no === i)?.reason;
                        return (
                        <tr key={r.key || i} className={why ? "creqCheck" : ""}>
                          <td>{r.name}{r.shared ? <div className="creqQuote">общее условие объекта</div> : null}</td>
                          <td>{draft ? <input key={r.value} defaultValue={r.value} onBlur={(e) => e.target.value !== r.value && setReq(it, i, { value: e.target.value })} aria-label="Требование" /> : r.value}
                            {why && <div className="creqFlag">{why}</div>}
                            {!why && r.hint ? <div className="creqQuote">{r.hint}</div> : null}
                            {draft && why && r.quote && !r.verified && <button type="button" className="creqLink" onClick={() => setReq(it, i, { verified: true, note: "" })}>Сверил с файлом — верно</button>}</td>
                          <td>{r.unit}</td>
                          <td>{r.field_name ? <div className="creqPair"><span>{r.field_name}</span>{draft && <button type="button" className="creqLink creqSmall" title="Оставить отдельной строкой карты" onClick={() => setReq(it, i, { unlinked: true })}>отвязать</button>}</div>
                            : <span className="creqQuote">{r.unlinked && draft ? <button type="button" className="creqLink" onClick={() => setReq(it, i, { unlinked: false })}>подобрать снова</button> : "отдельная строка"}</span>}</td>
                          <td><input type="checkbox" disabled={!draft} checked={r.required} onChange={(e) => setReq(it, i, { required: e.target.checked })} aria-label="Обязательное" /></td>
                          <td>{r.quote ? <span className="creqQuote">«{r.quote}» {where(r)}</span> : <span className="creqQuote">вручную</span>}</td>
                        </tr>);
                      })}</tbody>
                    </table>}
                    {draft && <button type="button" className="creqLink" onClick={() => addReq(it)}>+ Добавить требование</button>}
                  </td></tr>
                )}
              </Fragment>);
            })}</tbody>
          </table></div>
          {draft && <button type="button" className="creqLink" disabled={busy} onClick={addRow}>+ Добавить машину</button>}

          {(v.conflicts.some((c) => c.resolved) || settled.length > 0 || !!shared?.state) && (
            <details className="creqFold">
              <summary>Решено · {v.conflicts.filter((c) => c.resolved).length + settled.length + (shared?.state ? 1 : 0)}</summary>
              <ul className="creqDone">
                {shared?.state && <li><b>Общие условия объекта: {shared.rows.length}</b> — {shared.state === "applied" ? `добавлены в машины${shared.added ? `, строк: ${shared.added}` : ""}` : "оставлены без переноса"}{shared.by_name ? ` · ${shared.by_name}` : ""}</li>}
                {v.conflicts.filter((c) => c.resolved).map((c) => <li key={c.id}><b>{c.text}</b> — {c.comment}{c.by_name ? ` · ${c.by_name}` : ""}</li>)}
                {settled.map((c) => <li key={c.id}>{KIND[c.kind] || c.kind}{c.field_title ? `: ${c.field_title}` : ""} · {c.title} · {c.kind === "add" ? "добавлена" : `${val(c.old)} → ${c.kind === "remove" || c.kind === "req_remove" ? "исключить" : val(c.new)}`} — {c.decision === "accepted" ? "принято" : "оставлено прежнее"}{c.by_name ? ` · ${c.by_name}` : ""}</li>)}
              </ul>
            </details>
          )}

          {(draft || v.status === "approval") && v.blockers.length > 0 && <p className="creqWarn">До подтверждения: {v.blockers.join("; ")}.</p>}
          <div className="creqBar">
            {draft && <button type="button" className="creqMain" disabled={busy || v.blockers.length > 0} onClick={submit}>
              {v.needs_approval && !v.can_approve ? "Отправить на подтверждение КД / ЗГД" : v.version > 1 ? "Подтвердить и обновить позиции" : "Подтвердить и создать позиции"}</button>}
            {draft && <button type="button" className="creqLink" disabled={busy} onClick={() => run(() => api.del(`${base}/${v.id}`), "Черновик удалён")}>Удалить черновик</button>}
            {v.status === "approval" && v.can_approve && <><button type="button" className="creqMain" disabled={busy || v.blockers.length > 0} onClick={approve}>Подтвердить список и создать позиции</button>
              <button type="button" className="creqBtn" disabled={busy} onClick={back}>Вернуть менеджеру</button></>}
            {v.status === "approval" && !v.can_approve && <span className="creqNote">Ждёт подтверждения КД или ЗГД (отправил {v.submitted_by}).</span>}
            {v.status === "confirmed" && <a className="creqBtn" href={`/deals/${deal.id}?tab=technique`}>Перейти в «Технику»</a>}
          </div>
          {v.model && <p className="creqNote">Черновик подготовлен ИИ ({v.model}). Каждое значение сверено с текстом файлов; подтверждает человек.</p>}
        </section>
      )}
    </div>
  );
}
