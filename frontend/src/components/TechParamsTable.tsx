import NewSupplierInline from "./NewSupplierInline";
import TechProfilePilot from "./TechProfilePilot";
import { MeContext } from "../App";
import { Fragment, useEffect, useRef, useState } from "react";
import { lbl, IMAGE_KIND, IMAGE_SOURCE } from "../labels";
import { api, ApiError, designation, ru } from "../api";
import { UndoButton, useUndoHistory } from "../undo";
import type { Position, TechParamRow } from "../types";
import { addBlock, insertAfter, moveRow, renumber } from "../rowOps";
import { askPrompt } from "./Dialogs";
import { useUnsaved } from "../unsaved";

type Preview = { sheets: { name: string; rows: unknown[][]; total_rows: number; mapping: { header_row: number; first_row: number; columns: Record<string, number>; source?: string } }[];
  columns: { key: string; title: string }[] };
type Factory = { id: string; name: string; trademarks?: string[]; supplier_status?: string; country?: string };
// getRandomValues доступен и в локальной CRM без HTTPS.
const newRowKey = () => {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const h = Array.from(b, (n) => n.toString(16).padStart(2, "0")).join("");
  return [h.slice(0, 8), h.slice(8, 12), h.slice(12, 16), h.slice(16, 20), h.slice(20)].join("-");
};
const CJK = /[\u3400-\u9fff]/;
const freeRow = (r: TechParamRow) => !(r.name_ru || "").trim() && !r.value_ru && !r.value_zh && !r.customer_requirement_ru;
const isCountry = (r: { code?: string; name_ru?: string }) => r.code === "1.3" || /^(страна|country)/i.test((r.name_ru || "").trim());
/** торговая марка для выбранного завода: марка позиции, если она у этого завода, иначе первая марка завода */
const tmFor = (f: Factory | undefined, pos: Position) => {
  const tms = f?.trademarks || [];
  if (pos.trademark && (!f || f.id === pos.factory_id || tms.includes(pos.trademark))) return pos.trademark;
  return tms[0] || "";
};
const fname = (f?: Factory) => (f ? f.name + (f.trademarks?.length ? ` (${f.trademarks.join(", ")})` : "") : "—");

const COLS: { key: keyof TechParamRow; title: string; w?: number }[] = [
  { key: "no", title: "№", w: 50 }, { key: "name_ru", title: "Параметр" }, { key: "unit", title: "Ед.", w: 70 },
  { key: "customer_requirement_ru", title: "Требования заказчика" }, { key: "value_ru", title: "Значение" }, { key: "comment_ru", title: "Комментарий" },
];

/** Таблица технических характеристик позиции (задача 4): ручной ввод, импорт файла с предпросмотром, запрос заводу (задача 9), отметки «обязательно»/«в России». */
export default function TechParamsTable({ dealId, position, canEdit, canDelete = false, onChanged }: { dealId: string; position: Position; canEdit: boolean; canDelete?: boolean; onChanged: () => void }) {
  const fdGd = (MeContext.current?.roles || []).some((r) => ["fd", "gd"].includes(r.code));   // компания группы вручную — ФД/ЗГД (D-164)
  const base = `/api/deals/${dealId}/positions/${position.id}/tech-params`;
  const [rows, setRows] = useState<TechParamRow[]>([]);
  const [missing, setMissing] = useState<string[]>([]);
  const [dirty, setDirty] = useState(false);
  useUnsaved(dirty, "технические параметры");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [wizard, setWizard] = useState<"requirements" | "factory_answer" | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [sheet, setSheet] = useState(0);
  const [mapping, setMapping] = useState<{ header_row: number; first_row: number; last_row: string; columns: Record<string, string> }>({ header_row: 0, first_row: 1, last_row: "", columns: {} });
  const [selected, setSelected] = useState<Set<number> | null>(null);
  const [offerId, setOfferId] = useState("");
  const [offers, setOffers] = useState<{ id: string; factory: string; factory_id: string; status: string; mirror?: { group_company: string }; lower_of?: string }[]>([]);
  const [viaGroup, setViaGroup] = useState<Record<string, string[]>>({});   // компания группы → конечные поставщики (зеркальный запрос)
  const [factories, setFactories] = useState<Factory[]>([]);
  const [addingSup, setAddingSup] = useState(false);
  const [countries, setCountries] = useState<string[]>([]);
  const [reqFactories, setReqFactories] = useState<string[]>(position.factory_id ? [position.factory_id] : []);
  const [reqImages, setReqImages] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [clientChecked, setClientChecked] = useState(false);
  const [answerOffer, setAnswerOffer] = useState<string>("");    // после импорта ответа завода — предложить загрузить его фото/чертежи
  const [offerFiles, setOfferFiles] = useState<FileList | null>(null);
  const [closed, setClosed] = useState<Record<string, boolean>>({});   // свёрнутые разделы
  const [showFree, setShowFree] = useState<Record<string, boolean>>({});   // пустые свободные строки раздела (заполняет завод)
  const [autoAt, setAutoAt] = useState("");
  const [saving, setSaving] = useState(false);

  const revision = useRef(0);
  const inFlight = useRef(false);
  const edited = () => { revision.current++; setDirty(true); };
  const [retryTick, setRetryTick] = useState(0);
  const history = useUndoHistory({ rows }, (s) => { setRows(s.rows); edited(); }, position.id);
  const requestNo = useRef(0);
  const [loaded, setLoaded] = useState("");
  const load = async () => {
    const request = ++requestNo.current;
    setLoaded("");
    setErr("");
    try {
      const r = await api.get<{ rows: TechParamRow[]; missing_required: string[] }>(base);
      if (request !== requestNo.current) return;
      history.accept();
      setRows(r.rows);
      setMissing(r.missing_required);
      setDirty(false);
      setLoaded(position.id);
    } catch (e) {
      if (request === requestNo.current) setErr((e as Error).message);
    }
  };
  useEffect(() => { load(); api.get<Factory[]>("/api/refs/factories").then(setFactories); api.get<string[]>("/api/refs/countries").then(setCountries).catch(() => setCountries([])); api.get<typeof offers>(`/api/deals/${dealId}/offers`).then(setOffers).catch(() => setOffers([])); }, [position.id]);

  const upd = (i: number, patch: Partial<TechParamRow>) => { setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch, req_status: "none" } : r))); edited(); };
  const addRow = () => {
    const section = rows[rows.length - 1]?.section || "Дополнительные параметры";
    const no = (rows[rows.length - 1]?.no || 0) + 1;
    setRows((rs) => [...rs, { ...blank(), no, section }]);
    setClosed((s) => ({ ...s, [section]: false })); setShowFree((s) => ({ ...s, [section]: true }));
    setFocusNo(no); edited();
  };
  const delRow = (i: number) => { setRows((rs) => renumber(rs.filter((_, j) => j !== i))); edited(); };
  // D-070: порядок строк и вставка в любое место; номера — по порядку на экране
  const blank = (): TechParamRow => ({ draft_id: newRowKey(), no: 0, code: "", name_ru: "", name_zh: "", unit: "", customer_requirement_ru: "", value_ru: "", value_zh: "", comment_ru: "", required: false, local_ru: false, section: "" });
  const [focusNo, setFocusNo] = useState<number | null>(null);
  const insRow = (i: number) => { setRows((rs) => renumber(insertAfter(rs, i, blank()))); setShowFree((f) => ({ ...f, [rows[i]?.section || "Дополнительные параметры"]: true })); setFocusNo(i + 2); edited(); };
  const mvRow = (i: number, d: -1 | 1) => { setRows((rs) => renumber(moveRow(rs, i, d))); edited(); };
  const newBlock = async () => { const n = (await askPrompt("Название нового блока (например, «Навесное оборудование»):")); if (!n?.trim()) return;
    setRows((rs) => renumber(addBlock(rs, n.trim(), blank()))); setShowFree((f) => ({ ...f, [n.trim()]: true })); setFocusNo(rows.length + 1); edited(); };
  useEffect(() => { if (focusNo != null) { (document.querySelector(`[data-tp-no="${focusNo}"]`) as HTMLInputElement | null)?.focus(); setFocusNo(null); } }, [focusNo, rows]);
  async function save(auto = false) {
    if (inFlight.current) return;
    inFlight.current = true;
    const sentRevision = revision.current;
    setSaving(true);
    try {
      const r = await api.put<{ rows: TechParamRow[]; missing_required: string[]; synced?: { machine_type?: string; model?: string; country?: string } }>(base, rows);
      const s = r.synced || {};
      const info = (s.machine_type ? ` · тип машины в позиции: «${s.machine_type}»` : "") + (s.model ? ` · модель в позиции: «${s.model}»` : "") + (s.country ? ` · страна: «${s.country}»` : "");
      if (sentRevision === revision.current) {
        history.accept(); setRows(r.rows); setMissing(r.missing_required); setDirty(false);
        setAutoAt(new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }));
        setMsg((auto ? "Сохранено автоматически" : "Таблица сохранена") + info);
      }
      else setRetryTick((n) => n + 1); // ввод во время запроса: сохраняем следующую версию, не заменяя её предыдущей
      setErr(""); onChanged();
    } catch (e) { setErr((e as Error).message); } finally { inFlight.current = false; setSaving(false); }
  }
  // автосохранение: через 5 секунд после последней правки; кнопка «Сохранить» — сразу
  useEffect(() => { if (!dirty || !canEdit) return; const t = setTimeout(() => save(true), 5000); return () => clearTimeout(t); }, [rows, dirty, retryTick]);
  async function doPreview() {
    if (!file) return;
    try {
      const p = await api.upload<Preview>(`${base}/import/preview`, file, { target: wizard || "requirements", offer_id: offerId });
      setPreview(p); setSheet(0);
      const m = p.sheets[0].mapping;
      setMapping({ header_row: m.header_row, first_row: m.first_row, last_row: "", columns: Object.fromEntries(Object.entries(m.columns).map(([k, v]) => [k, String(v)])) });
      setSelected(null); setErr("");
    } catch (e) { setErr((e as Error).message); }
  }
  async function doApply() {
    if (!file || !preview) return;
    const mp = { sheet: preview.sheets[sheet].name, header_row: mapping.header_row, first_row: mapping.first_row, last_row: mapping.last_row ? Number(mapping.last_row) : undefined,
      columns: Object.fromEntries(Object.entries(mapping.columns).filter(([, v]) => v !== "").map(([k, v]) => [k, Number(v)])) };
    try {
      const r = await api.upload<{ matched: number; added: number; unmatched: { row: number; name: string }[]; conflicts: unknown[]; offer_id?: string }>(`${base}/import/apply`, file,
        { mapping: JSON.stringify(mp), target: wizard || "requirements", selected_rows: selected ? [...selected].join(",") : "", offer_id: offerId });
      setMsg(`Загружено: сопоставлено ${r.matched}, добавлено ${r.added}` + (r.unmatched.length ? `, не сопоставлено ${r.unmatched.length}` : "") + (r.conflicts.length ? `, заменено требований ${r.conflicts.length}` : ""));
      if (wizard === "factory_answer") {   // задача 10: фото и чертежи из ответа завода — к ответу-кандидату
        const oid = r.offer_id || offers.find((o) => o.factory_id === position.factory_id)?.id || "";
        setAnswerOffer(oid);
      }
      setWizard(null); setPreview(null); setFile(null); setErr(""); await load(); onChanged();
    } catch (e) { setErr((e as Error).message); }
  }
  async function uploadOfferFiles() {
    if (!offerFiles || !answerOffer) return;
    try {
      for (const f of Array.from(offerFiles)) await api.upload(`/api/deals/${dealId}/offers/${answerOffer}/images`, f, { kind: /\.(pdf|dwg|dxf)$/i.test(f.name) ? "drawing" : "photo" });
      setMsg(`Загружено файлов завода: ${offerFiles.length} (источник «завод», отмечены как «есть логотип завода»)`); setAnswerOffer(""); setOfferFiles(null); onChanged();
    } catch (e) { setErr((e as Error).message); }
  }
  const isGroup = (id: string) => factories.find((x) => x.id === id)?.supplier_status === "group_company";
  const groupMissing = reqFactories.some((id) => isGroup(id) && !(viaGroup[id] || []).length);
  const fileIds = reqFactories.flatMap((id) => (isGroup(id) ? viaGroup[id] || [] : [id]));   // файл для ручной отправки — конечным поставщикам
  async function sendRequest() {
    setSending(true);
    try {
      const r = await api.post<{ sent: { factory: string; wecom: string | null; mail: string | null; machine_translations: unknown[] }[] }>(`${base}/request`,
        { factory_ids: reqFactories, image_ids: reqImages, via_wecom: true, via_mail: true, request_images: true, client_files_checked: clientChecked, via_group: viaGroup });
      setMsg("Запрос отправлен: " + r.sent.map((s) => `${(s as { end_supplier?: string }).end_supplier ? `${s.factory} → ${(s as { end_supplier?: string }).end_supplier}` : s.factory}${(s as { rule?: string }).rule ? ` [${(s as { rule?: string }).rule}]` : ""} (WeCom: ${s.wecom || "—"}, почта: ${s.mail || "—"}${s.machine_translations.length ? `, машинный перевод: ${s.machine_translations.length} строк — проверьте глоссарий` : ""})`).join("; "));
      setErr(""); api.get<typeof offers>(`/api/deals/${dealId}/offers`).then(setOffers); onChanged();
    } catch (e) { setErr((e as ApiError).message); } finally { setSending(false); }
  }

  const sh = preview?.sheets[sheet];
  if (loaded !== position.id) return err
    ? <p role="alert">{err} <button onClick={load}>Повторить загрузку</button></p>
    : <p role="status">Загружаем характеристики…</p>;
  const filled = rows.filter((r) => r.value_ru).length;
  const images = position.images || [];
  const clientSelected = images.filter((im) => reqImages.includes(im.id) && im.source === "client");
  return (
    <div>
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
        <span className="muted"><b>{designation(position)}</b> · {fname(factories.find((f) => f.id === position.factory_id))} · Технические характеристики: заполнено значений {filled} из {rows.length}
          {missing.length > 0 && <> · <span className="badge warn">не заполнены обязательные: {missing.slice(0, 4).join(", ")}{missing.length > 4 ? " …" : ""}</span></>}
          {rows.some((r) => r.translation_status === "machine") && <> · <span className="badge warn">машинный перевод — проверьте</span></>}
          {rows.some((r) => r.req_status === "mismatch") && <> · <span className="badge" style={{ background: "#ffe3e3" }}>не соответствует требованию: {rows.filter((r) => r.req_status === "mismatch").length}</span></>}</span>
        {canEdit && (
          <div className="row">
            <button className="btn ghost" onClick={() => { setWizard("requirements"); setPreview(null); setOfferId(""); }}>Импорт требований клиента</button>
            <button className="btn ghost" onClick={() => { setWizard("factory_answer"); setPreview(null); setOfferId(""); }}>Импорт ответа завода</button>
            <a className="btn ghost" href={`/api/deals/${dealId}/positions/${position.id}/rfq/file`} title="шаблон RFQ с требованиями заказчика из таблицы; строки «в РФ» помечены">RFQ с требованиями</a>
            <UndoButton h={history} />
            <button className="btn add" onClick={addRow}>Строка в конец</button>
            <button className="btn add" onClick={newBlock} title="новый блок параметров в конец таблицы">Блок</button>
            <button className="btn" onClick={() => save()} disabled={!dirty || saving}>Сохранить</button>
            <span className="muted" style={{ fontSize: 11 }}>{dirty ? "есть несохранённые правки — сохранятся автоматически" : autoAt ? `автосохранение ${autoAt}` : ""}</span>
          </div>
        )}
      </div>
      {err && <div className="alert error">{err}</div>}
      {msg && <div className="alert info">{msg}</div>}
      {canEdit && <TechProfilePilot base={`/api/deals/${dealId}/positions/${position.id}`} dirty={dirty || saving} />}
      {/* выбор завода — вверху листа; выбранные заводы выделены карточками с торговой маркой */}
      <div className="card" style={{ marginBottom: 8, padding: 10 }}>
        <div className="row" style={{ flexWrap: "wrap", alignItems: "center" }}>
          <b>Завод для запроса:</b>
          {canEdit && (
            <select value="" onChange={(e) => { const v = e.target.value; if (v === "__new") setAddingSup(true); else if (v) setReqFactories([...reqFactories, v]); }} style={{ minWidth: 280 }}>
              <option value="">{reqFactories.length ? "+ добавить ещё завод…" : "— выбрать завод —"}</option>
              {factories.filter((f) => !reqFactories.includes(f.id) && (fdGd || f.supplier_status !== "group_company")).map((f) => { const na = (f as { approval_status?: string }).approval_status === "pending";
                return <option key={f.id} value={f.id} disabled={na}>{fname(f)}{na ? " — на утверждении" : ""}</option>; })}
              <option value="__new">＋ Добавить нового поставщика…</option>
            </select>)}
          {reqFactories.length === 0 && <span className="badge warn">завод не выбран</span>}
          {addingSup && <NewSupplierInline supplies="gsho" onCancel={() => setAddingSup(false)}
            onCreated={(x, m) => { setFactories([...factories, x as unknown as Factory]); if (x.approval_status !== "pending") setReqFactories([...reqFactories, x.id]); setAddingSup(false); setMsg(m); }} />}
          {canEdit && <span className="muted" style={{ fontSize: 11 }}>выбирайте конечного поставщика — закупку через компанию группы (Китай, Киргизия) подставят правила цепочек{fdGd ? "; ФД и ЗГД могут выбрать компанию группы вручную" : ""}</span>}
        </div>
        <div className="row" style={{ flexWrap: "wrap", gap: 8, marginTop: 8 }}>
          {reqFactories.map((id) => {
            const f = factories.find((x) => x.id === id);
            const tm = tmFor(f, position);
            return (
              <div key={id} style={{ border: "2px solid var(--accent)", background: "#fff3f3", borderRadius: 8, padding: "8px 12px", minWidth: 220, position: "relative" }}>
                <div style={{ fontSize: 15, fontWeight: 700 }}>✔ {f?.name || "—"}</div>
                <div style={{ fontSize: 13 }}>Марка: <b>{tm || "—"}</b>{f?.trademarks && f.trademarks.length > 1 ? <span className="muted"> (марки завода: {f.trademarks.join(", ")})</span> : null}</div>
                {id === position.factory_id && <div className="muted" style={{ fontSize: 11 }}>завод позиции</div>}
                {f?.supplier_status === "group_company" && (
                  <div style={{ marginTop: 6, fontSize: 13 }}>
                    <div className="muted" style={{ fontSize: 11 }}>Компания группы: запрос уйдёт от её имени, с её почты и WeCom, выбранным поставщикам</div>
                    <div className="row" style={{ flexWrap: "wrap", gap: 4, marginTop: 4 }}>
                      {(viaGroup[id] || []).map((sid) => <span key={sid} className="badge">{fname(factories.find((x) => x.id === sid))}
                        {canEdit && <button className="btn ghost" style={{ padding: "0 4px" }} title="убрать поставщика" onClick={() => setViaGroup({ ...viaGroup, [id]: (viaGroup[id] || []).filter((x) => x !== sid) })}>×</button>}</span>)}
                      {canEdit && <select value="" aria-label="Конечный поставщик" onChange={(e) => e.target.value && setViaGroup({ ...viaGroup, [id]: [...(viaGroup[id] || []), e.target.value] })}>
                        <option value="">{(viaGroup[id] || []).length ? "+ ещё поставщик…" : "— конечный поставщик —"}</option>
                        {factories.filter((x) => x.supplier_status !== "group_company" && !(viaGroup[id] || []).includes(x.id)).map((x) => <option key={x.id} value={x.id}>{fname(x)}{x.country ? ` · ${x.country}` : ""}</option>)}
                      </select>}
                    </div>
                    {(viaGroup[id] || []).length === 0 && <span className="badge warn">выберите конечного поставщика</span>}
                  </div>)}
                {canEdit && <button className="btn ghost" style={{ position: "absolute", top: 2, right: 2, padding: "0 6px" }} title="убрать завод" onClick={() => setReqFactories(reqFactories.filter((x) => x !== id))}>×</button>}
              </div>);
          })}
        </div>
      </div>
      <div style={{ overflowX: "auto" }}>
        <table>
          <thead><tr>{COLS.map((c) => <th key={c.key} style={{ width: c.w }}>{c.title}</th>)}<th title="обязательный параметр">Обяз.</th><th title="реализуется в России — не идёт заводу">В РФ</th>{canEdit && <th style={{ width: 124 }} />}</tr></thead>
          <tbody>
            <tr style={{ background: "#fff3f3" }} title="торговая марка — по выбранному заводу (вверху листа)">
              <td style={{ padding: 3 }}>—</td><td style={{ padding: 3, fontWeight: 600 }}>Марка (торговая марка)</td><td />
              <td style={{ padding: 3 }}>{position.trademark || ""}</td>
              <td style={{ padding: 3, fontWeight: 700 }}>{reqFactories.map((id) => tmFor(factories.find((x) => x.id === id), position)).filter(Boolean).join(" / ") || "—"}</td>
              <td style={{ padding: 3 }} className="muted">{reqFactories.length > 1 ? "по выбранным заводам" : "по выбранному заводу"}</td>
              <td /><td />{canEdit && <td />}
            </tr>
            {rows.map((r, i) => {
            const sec = r.section || "Дополнительные параметры";
            const head = i === 0 || (rows[i - 1].section || "Дополнительные параметры") !== sec;
            const inSec = rows.filter((x) => (x.section || "Дополнительные параметры") === sec);
            const header = head && (
              <tr key={"s" + i} style={{ background: "#f1f1f1", cursor: "pointer" }} onClick={() => setClosed({ ...closed, [sec]: !closed[sec] })}>
                <td colSpan={COLS.length + 2 + (canEdit ? 1 : 0)} style={{ fontWeight: 700, padding: "6px 8px" }}>
                  {closed[sec] ? "▸" : "▾"} {ru(sec)} <span className="muted" style={{ fontWeight: 400 }}>· заполнено {inSec.filter((x) => x.value_ru || x.value_zh).length} из {inSec.length}
                    {inSec.some((x) => x.req_status === "mismatch") && ` · не соответствует требованию: ${inSec.filter((x) => x.req_status === "mismatch").length}`}</span>
                  {canEdit && <span className="te-acts" style={{ float: "right", width: "auto" }} onClick={(e) => e.stopPropagation()}>
                    <button title="добавить строку в конец блока" onClick={() => insRow(rows.lastIndexOf(inSec[inSec.length - 1]))}>+ строка</button></span>}</td></tr>);
            if (closed[sec]) return <Fragment key={r.id || r.draft_id || i}>{header}</Fragment>;
            const freeInSec = inSec.filter(freeRow).length;
            const freeToggle = head && freeInSec > 0 && (
              <tr key={"f" + i}><td colSpan={COLS.length + 2 + (canEdit ? 1 : 0)} style={{ padding: "2px 8px", fontSize: 12 }} className="muted">
                Свободные строки раздела для параметров, которых нет в шаблоне (их заполняет завод в RFQ): пустых {freeInSec} —{" "}
                <a href="#" onClick={(e) => { e.preventDefault(); setShowFree({ ...showFree, [sec]: !showFree[sec] }); }}>{showFree[sec] ? "скрыть" : "показать"}</a></td></tr>);
            if (freeRow(r) && !showFree[sec]) return <Fragment key={r.id || r.draft_id || i}>{header}{freeToggle}</Fragment>;
            const empty = !r.value_ru && !r.value_zh;
            const bg = r.local_ru ? "#f0f0f0" : empty && r.required ? "#ffe3e3" : empty ? "#f4f4f4" : r.translation_status === "machine" ? "#f8f8f8" : undefined;
            // значение завода не соответствует требованию заказчика — оранжевая ячейка, соответствует — зелёная рамка
            const vStyle = (cKey: string) => cKey !== "value_ru" ? {} : r.req_status === "mismatch" ? { background: "#ffe3e3", borderColor: "#ff3131", fontWeight: 600 } : r.req_status === "match" ? { borderColor: "#000" } : {};
            const vTitle = r.req_status === "mismatch" ? `Не соответствует требованию заказчика: «${r.customer_requirement_ru}»` : r.req_status === "match" ? "Соответствует требованию заказчика" : undefined;
            return (
              <Fragment key={r.id || r.draft_id || i}>{header}{freeToggle}
              <tr style={{ background: bg }}>
                {COLS.map((c) => (
                  <td key={c.key} style={{ padding: 3 }}>
                    {canEdit && isCountry(r) && (c.key === "value_ru" || c.key === "customer_requirement_ru") ? (
                      // страна-производитель — из списка, только названием страны
                      <select style={{ width: "100%", padding: 4, ...vStyle(c.key) }} value={String(r[c.key] ?? "")} onChange={(e) => upd(i, { [c.key]: e.target.value } as Partial<TechParamRow>)}>
                        <option value="">—</option>
                        {r[c.key] && !countries.includes(String(r[c.key])) && <option value={String(r[c.key])}>{String(r[c.key])} (не из списка)</option>}
                        {countries.map((x) => <option key={x}>{x}</option>)}
                      </select>)
                    : canEdit ? <input style={{ width: "100%", padding: 4, ...vStyle(c.key) }} value={String(r[c.key] ?? "")} type={c.key === "no" ? "number" : "text"}
                      data-tp-no={c.key === "name_ru" ? r.no : undefined}
                      onKeyDown={c.key === "name_ru" ? (e) => { if (e.altKey && e.key === "ArrowUp") { e.preventDefault(); mvRow(i, -1); setFocusNo(Math.max(1, r.no - 1)); } else if (e.altKey && e.key === "ArrowDown") { e.preventDefault(); mvRow(i, 1); setFocusNo(r.no + 1); } } : undefined}
                      placeholder={c.key === "name_ru" && freeRow(r) ? "свободная строка: параметр" : undefined}
                      onChange={(e) => upd(i, { [c.key]: c.key === "no" ? Number(e.target.value) : e.target.value } as Partial<TechParamRow>)}
                      title={c.key === "name_ru" && r.name_zh ? r.name_zh : c.key === "value_ru" ? [vTitle, r.value_zh ? `CN: ${r.value_zh}` : ""].filter(Boolean).join(" · ") || undefined : undefined} />
                      : <span style={{ padding: "1px 4px", borderRadius: 3, ...vStyle(c.key) }} title={c.key === "value_ru" ? vTitle : undefined}>{String(r[c.key] ?? "")}</span>}
                    {c.key === "value_ru" && r.req_status === "unknown" && <small className="muted">Нужна ручная проверка</small>}
                    {c.key === "name_ru" && !(r.name_ru || "").trim() && (r.value_ru || r.value_zh) && <div className="muted" style={{ fontSize: 11, color: "#b45309" }}>свободная строка — укажите параметр</div>}
                    {c.key === "value_ru" && r.value_zh && r.value_zh !== r.value_ru && CJK.test(r.value_zh) && <div className="muted" style={{ fontSize: 11 }} title="значение завода на китайском">CN: {r.value_zh}{r.translation_status === "machine" && canEdit && <> · <a href="#" onClick={(e) => { e.preventDefault(); api.post(`${base}/verify/${r.id}`).then(load); }}>перевод верный</a></>}</div>}
                  </td>
                ))}
                <td style={{ textAlign: "center" }}><input type="checkbox" checked={!!r.required} disabled={!canEdit} onChange={(e) => upd(i, { required: e.target.checked })} /></td>
                <td style={{ textAlign: "center" }}><input type="checkbox" checked={!!r.local_ru} disabled={!canEdit} onChange={(e) => upd(i, { local_ru: e.target.checked })} /></td>
                {canEdit && <td><span className="te-acts">
                  <button title="выше (Alt+↑ в поле «Параметр»)" disabled={i === 0} onClick={() => mvRow(i, -1)}>↑</button>
                  <button title="ниже (Alt+↓)" disabled={i === rows.length - 1} onClick={() => mvRow(i, 1)}>↓</button>
                  <button title="вставить пустую строку ниже" onClick={() => insRow(i)}>+</button>
                  {(canDelete || !r.id) && <button className="te-del" title={r.id ? "удалить строку (КД, ЗГД, администратор)" : "убрать новую строку"} onClick={() => delRow(i)}>×</button>}
                </span></td>}
              </tr></Fragment>);
          })}</tbody>
        </table>
      </div>
      {canEdit && dirty && (
        <div style={{ position: "sticky", bottom: 0, zIndex: 5, background: "#fff", borderTop: "2px solid var(--accent)", padding: "6px 8px", display: "flex", gap: 8, alignItems: "center" }}>
          <button className="btn" onClick={() => save()} disabled={saving}>Сохранить технические характеристики</button>
          <span className="muted" style={{ fontSize: 12 }}>есть несохранённые правки — через 5 секунд без правок сохранятся автоматически</span>
        </div>)}
      <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>Цвета: красный — обязательный параметр без значения, жёлтый — не заполнено, фиолетовый — машинный перевод (проверьте), синий — реализуется в России (в запрос заводу не попадает). Значение: оранжевое — не соответствует требованию заказчика, зелёная рамка — соответствует. Разделы сворачиваются щелчком по заголовку.</div>

      {canEdit && (
        <div className="card" style={{ marginTop: 10 }}>
          <b>Запрос заводу (RU + CN)</b> <span className="muted">— требования заказчика, пустой столбец «Значение», просьба приложить фото и чертежи. Отправка через WeCom и e-mail; по каждому заводу создаётся ответ-кандидат.</span>
          <div className="row" style={{ marginTop: 6 }}>
            <span className="muted">Заводы: <b>{reqFactories.map((id) => factories.find((f) => f.id === id)?.name || "—").join(", ") || "не выбраны (выберите вверху листа)"}</b></span>
            {images.length > 0 && (
              <select multiple value={reqImages} onChange={(e) => setReqImages([...e.target.selectedOptions].map((o) => o.value))} style={{ minWidth: 220, height: 80 }} title="файлы клиента, которые приложить к запросу">
                {images.map((im) => <option key={im.id} value={im.id}>{im.caption || im.file_name || lbl(IMAGE_KIND, im.kind)} ({lbl(IMAGE_SOURCE, im.source)})</option>)}
              </select>
            )}
            <button className="btn" onClick={sendRequest} disabled={sending || reqFactories.length === 0 || (clientSelected.length > 0 && !clientChecked) || groupMissing}>Отправить запрос {reqFactories.length > 1 ? `${reqFactories.length} заводам` : "заводу"}</button>
            <a className={"btn secondary" + (reqFactories.length ? "" : " disabled")} aria-disabled={!reqFactories.length}
              href={reqFactories.length ? `${base}/request/file?factory_ids=${fileIds.join(",")}` : undefined}
              title="двуязычный Excel (RU + CN) для отправки вручную; несколько заводов — архив ZIP с файлом на каждый завод">Скачать запрос {reqFactories.length > 1 ? `${reqFactories.length} заводам (ZIP)` : "заводу"}</a>
          </div>
          {clientSelected.length > 0 && (
            <div className="alert warn" style={{ marginTop: 6 }}>
              На файлах клиента ({clientSelected.map((im) => im.caption || im.file_name).join(", ")}) могут быть его название, логотип и контакты — проверьте их перед отправкой заводу.
              <label className="row" style={{ marginTop: 4 }}><input type="checkbox" checked={clientChecked} onChange={(e) => setClientChecked(e.target.checked)} /> файлы проверены, данных клиента нет</label>
            </div>
          )}
          {offers.length > 0 && <div className="muted" style={{ marginTop: 6 }}>Запросы: {offers.map((o) => `${o.factory} — ${o.status === "answered" ? "ответ получен" : o.status === "selected" ? "отобран" : o.status === "rejected" ? "не выбран" : "ожидание"}`).join("; ")}</div>}
        </div>
      )}

      {answerOffer && (
        <div className="card" style={{ marginTop: 10 }}>
          <b>Фото и чертежи из ответа завода</b> <span className="muted">— загрузите файлы, приложенные заводом: они сохранятся к его ответу, при отборе завода попадут в позицию с отметкой «есть логотип завода».</span>
          <div className="row" style={{ marginTop: 6 }}>
            <input type="file" multiple accept=".jpg,.jpeg,.png,.gif,.webp,.pdf,.dwg,.dxf,.svg,.bmp,.tif,.tiff" onChange={(e) => setOfferFiles((e.target as HTMLInputElement).files)} />
            <button className="btn secondary" disabled={!offerFiles?.length} onClick={uploadOfferFiles}>Загрузить</button>
            <button className="btn ghost" onClick={() => setAnswerOffer("")}>не сейчас</button>
          </div>
        </div>
      )}

      {wizard && (
        <div className="card" style={{ borderColor: "var(--accent)" }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>{wizard === "requirements" ? "Импорт требований клиента" : "Импорт ответа завода"}</h2>
            <button className="btn ghost" onClick={() => { setWizard(null); setPreview(null); }}>закрыть</button>
          </div>
          <p className="muted">Шаг 1 — файл (xlsx / csv) → шаг 2 — предпросмотр, строка заголовков, столбцы и строки для загрузки. Сопоставление строк: по № и названию, затем по названию (с синонимами глоссария), затем по №. {wizard === "factory_answer" && "Значения на китайском переводятся через глоссарий, затем переводчик (машинный перевод помечается)."}</p>
          <div className="row">
            <input type="file" accept=".xlsx,.xlsm,.csv" onChange={(e) => setFile(e.target.files?.[0] || null)} />
            {wizard === "factory_answer" && offers.length > 0 && (
              <select value={offerId} onChange={(e) => setOfferId(e.target.value)}>
                <option value="">ответ завода позиции ({fname(factories.find((f) => f.id === position.factory_id))})</option>
                {offers.filter((o) => !o.mirror).map((o) => <option key={o.id} value={o.id}>ответ: {o.factory}{o.lower_of ? ` (через ${offers.find((u) => u.id === o.lower_of)?.mirror?.group_company || "компанию группы"})` : ""}</option>)}
              </select>
            )}
            <button className="btn secondary" onClick={doPreview} disabled={!file}>Предпросмотр</button>
          </div>
          {preview && sh && (
            <div style={{ marginTop: 10 }}>
              {sh.mapping.source === "saved" && <div className="alert info">Сопоставление столбцов подставлено по прошлой загрузке файла такого же формата от {wizard === "factory_answer" ? "этого завода" : "этого клиента"} — проверьте и при необходимости поправьте.</div>}
              <div className="row">
                {preview.sheets.length > 1 && <label className="f">Лист<select value={sheet} onChange={(e) => { const i = Number(e.target.value); setSheet(i); const m = preview.sheets[i].mapping; setMapping({ header_row: m.header_row, first_row: m.first_row, last_row: "", columns: Object.fromEntries(Object.entries(m.columns).map(([k, v]) => [k, String(v)])) }); }}>{preview.sheets.map((s, i) => <option key={s.name} value={i}>{s.name}</option>)}</select></label>}
                <label className="f">Строка заголовков<input type="number" value={mapping.header_row} onChange={(e) => setMapping({ ...mapping, header_row: Number(e.target.value) })} style={{ width: 80 }} /></label>
                <label className="f">Первая строка данных<input type="number" value={mapping.first_row} onChange={(e) => setMapping({ ...mapping, first_row: Number(e.target.value) })} style={{ width: 80 }} /></label>
                <label className="f">Последняя строка<input type="number" value={mapping.last_row} placeholder="до конца" onChange={(e) => setMapping({ ...mapping, last_row: e.target.value })} style={{ width: 90 }} /></label>
                {preview.columns.filter((c) => wizard === "factory_answer" ? !["customer_requirement_ru"].includes(c.key) : c.key !== "value_zh").map((c) => (
                  <label className="f" key={c.key}>{c.title}
                    <select value={mapping.columns[c.key] ?? ""} onChange={(e) => setMapping({ ...mapping, columns: { ...mapping.columns, [c.key]: e.target.value } })}>
                      <option value="">—</option>
                      {(sh.rows[mapping.header_row] || []).map((h, j) => <option key={j} value={j}>{j + 1}: {String(h ?? "").slice(0, 24) || "(пусто)"}</option>)}
                    </select></label>
                ))}
              </div>
              <div style={{ maxHeight: 320, overflow: "auto", marginTop: 8 }}>
                <table>
                  <thead><tr><th style={{ width: 40 }}><input type="checkbox" checked={!selected} onChange={(e) => setSelected(e.target.checked ? null : new Set())} title="все строки" /></th><th>#</th>{(sh.rows[mapping.header_row] || []).map((h, j) => <th key={j}>{String(h ?? "")}</th>)}</tr></thead>
                  <tbody>{sh.rows.map((r, i) => i >= mapping.first_row && (!mapping.last_row || i < Number(mapping.last_row)) && (
                    <tr key={i} style={{ opacity: selected && !selected.has(i) ? 0.45 : 1 }}>
                      <td><input type="checkbox" checked={!selected || selected.has(i)} onChange={(e) => { const s = new Set(selected || sh.rows.map((_, k) => k).filter((k) => k >= mapping.first_row)); e.target.checked ? s.add(i) : s.delete(i); setSelected(s); }} /></td>
                      <td className="muted">{i}</td>{r.map((c, j) => <td key={j}>{String(c ?? "")}</td>)}
                    </tr>))}</tbody>
                </table>
              </div>
              <div className="row" style={{ marginTop: 8 }}><button className="btn" onClick={doApply} disabled={!mapping.columns.name_ru && !mapping.columns.no}>Загрузить выбранные строки</button><span className="muted">строк: {sh.total_rows}</span></div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
