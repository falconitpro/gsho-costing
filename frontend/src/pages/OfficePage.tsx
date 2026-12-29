import { WorkRegister } from "../components/WorkRegister";
import { WorkForm, WorkInfo, WorkTypes, type Work } from "../components/WorkForm";
import PeoplePick from "../components/PeoplePick";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, fmtDate, getDevUser } from "../api";
import { Crumbs } from "../components/Levels";
import { askConfirm, askPrompt } from "../components/Dialogs";
import type { Me } from "../types";
import OfficeAi from "../components/OfficeAi";
import OfficeGuide from "../components/OfficeGuide";
import { Loading } from "../components/States";
import MobileFilters from "../components/MobileFilters";
import { confirmLeave, useFormGuard, useUnsaved } from "../unsaved";

/** Канцелярия (D-128): журналы входящих и исходящих писем, приказов, распоряжений, служебных записок и внутренних документов.
 *  Регистрирует делопроизводитель (офис-менеджер) или ЗГД; исполнитель видит свои документы; подписантов ведёт ЗГД. */

type Signer = { id: string; entity_id: string; full_name: string; position: string; basis: string; valid_from: string | null; valid_to: string | null; methods: string[]; is_active: boolean; valid_today: boolean;
  user_id?: string | null; has_facsimile?: boolean; facsimile_at?: string | null; can_facsimile?: boolean };
export type Meta = {
  entities: { id: string; code: string; name: string; prefix: string }[];
  kinds: Record<string, string>; order_categories: Record<string, string>; internal_categories: Record<string, string>;
  letter_types: Record<string, string>; channels: Record<string, string>; statuses: Record<string, string>; sign_methods: Record<string, string>;
  signers: Signer[];
  users: { id: string; name: string }[]; can_edit: boolean; can_hr: boolean; can_signers: boolean; can_bypass?: boolean;
  channel_detail: Record<string, string>; routes: Route[]; roles: Record<string, string>; ai: { enabled: boolean; configured: boolean };
};
type Step = { id?: string; user_id?: string | null; role?: string | null; title?: string; status?: string; status_title?: string; who?: string; by_name?: string; comment?: string; at?: string };
type Route = { id: string; name: string; kinds: string[]; categories: string[]; entity_id: string | null; mode: string; steps: Step[]; required: boolean; is_active: boolean };
type Approval = { name: string; mode: string; round: number; my_step: string | null; steps: Step[];
  bypassed?: { by: string; at: string; reason: string; skipped: number } | null };
type Resolution = { id: string; at: string; kind: string; kind_title: string; text: string; author: string; executor: string; co_names: string[]; due_on: string | null };
export type Doc = Work & {
  links?: import("../components/WorkLinks").RefItem[]; hidden_links?: boolean;
  id: string; entity_id: string; entity: string; entity_prefix: string; kind: string; kind_title: string; category: string; number: string; reg_date: string | null;
  status: string; status_title: string; subject: string; summary: string; letter_type: string; channel: string; counterparty: string; contact: string;
  sender_number: string; sender_date: string | null; ref_number?: string; ref_date?: string | null;
  to_position?: string; to_name?: string; letter_executor_id?: string | null;
  due_on: string | null; overdue: boolean; executor_id: string | null; executor: string;
  co_executor_ids: string[]; deal_ids: string[]; deal_section: string; reply_to_id: string | null;
  client_id?: string | null; client?: string; contact_id?: string | null;
  signer_id: string | null; signer: string; signer_planned?: boolean; signer_valid?: boolean;
  signed_on: string | null; sign_method: string; sent_on: string | null; effective_on: string | null; closed_on: string | null; close_note: string;
  files: { id: string; name: string; size: number; kind: string; at: string }[]; can_edit: boolean; is_executor: boolean;
  pay_restricted?: boolean; viewer_ids?: string[]; planned_acks?: string[];
  urgent: boolean; confidential: boolean; needs_reply: boolean; has_scan: boolean; pages: number | null; attachments_count: number | null;
  address: string; tracking: string; delivered_on: string | null; note: string; comments_count: number;
  reviewer_id: string | null; reviewer: string; is_reviewer: boolean; approval: Approval | null;
  comments?: { id: string; text: string; at: string; author: string }[]; resolutions?: Resolution[];
  deals?: { id: string; number: string }[]; body?: string;
  contract_id: string | null; claim_id: string | null; contract?: { id: string; number: string; title: string; cp_name: string } | null;
  claim?: { id: string; number: string; direction: string; contract_id: string } | null;
  acks_total: number; acks_done: number; my_ack: { acked_at: string | null } | null;
  version?: number; version_mode?: string; version_reason?: string; version_line?: string; prev_version_id?: string | null;
  superseded_by_id?: string | null; can_version?: boolean;
  versions?: { id: string; version: number; number: string; status: string; status_title: string; mode: string; reason: string; reg_date: string | null }[];
  acks?: { user_id: string; name: string; at: string; acked_at: string | null }[]; history?: { at: string; by: string; action: string; note: string }[];
  replies?: { id: string; number: string; status: string; subject: string }[];
  reply_to?: { id: string; number: string; reg_date?: string | null; subject: string } | null;
  reply_to_number?: string | null; reply_numbers?: string[];
};
type ReplyAi = {
  fields: Record<string, { value: string; source: "letter" | "client" | "reply_to" | "card" }>;
  client: { id: string; name: string; full_name: string; inn: string; address: string; matched_by: "inn" | "name" } | null;
  notes: string[]; recognized_pages: number; note: string;
};
const REPLY_FIELD: Record<string, string> = { counterparty: "Адресат", contact: "Контакт", address: "Адрес", ref_number: "На №", ref_date: "от" };
type ReplyDraft = {
  entity_id: string; counterparty: string; contact: string; address: string; to_position: string; to_name: string;
  subject: string; ref_number: string; ref_date: string | null; ref_line: string;
  deal_ids: string[]; confidential: boolean; signer_id: string | null;
  signers: { id: string; full_name: string; position: string; valid_today: boolean }[];
  existing_replies: { id: string; number: string; status: string; subject: string }[];
  parent_closed: boolean; warnings: string[];
};

const TABS: { key: string; label: string; kinds: string }[] = [
  { key: "in", label: "Входящие", kinds: "in" },
  { key: "out", label: "Исходящие", kinds: "out" },
  { key: "orders", label: "Приказы и распоряжения", kinds: "order,directive" },
  { key: "internal", label: "Внутренние документы", kinds: "memo,internal" },
];
const CREATE_LABEL: Record<string, string> = {
  in: "Зарегистрировать входящее",
  out: "Новое исходящее письмо",
  order: "Новый приказ",
  directive: "Новое распоряжение",
  memo: "Новая служебная записка",
  internal: "Новый внутренний документ",
};
const FILE_KIND: Record<string, string> = { original: "оригинал", scan: "скан", attachment: "приложение", draft: "проект" };
const OPEN_IN = ["registered", "review", "assigned", "in_work"];
const historyNames:Record<string,string>={created:"Создан",edited:"Изменён",revision:"Редакция",links_changed:"Связи изменены",access_changed:"Доступ изменён",file_added:"Добавлен файл",file_removed:"Исключён файл",approval_started:"На согласовании",approval_approved:"Согласовано",approval_rejected:"На доработке",approval_recalled:"Отозван",author_confirmed:"Подтверждено автором",signed:"Подписан",approved:"Согласование завершено",registered:"Зарегистрирован"};
const routesFor = (meta: Meta, d: Doc) => meta.routes.filter((r) => r.is_active && (!r.kinds.length || r.kinds.includes(d.kind))
  && (!r.categories.length || r.categories.includes(d.category)) && (!r.entity_id || r.entity_id === d.entity_id));
const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e || "Ошибка запроса"));
const todayIso = () => new Date().toISOString().slice(0, 10);

export default function OfficePage({ me }: { me: Me }) {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("t") || ((me.perms?.office || me.perms?.office_hr) ? "in" : "internal");
  const [refresh,reload]=useState(0);
  const docId = sp.get("doc") || "";
  const setTab = (v: string) => {
    const n = new URLSearchParams(sp);
    n.set("t", v);
    n.delete("from");n.delete("obj");setCreating(null);
    n.delete("doc");
    setSp(n);
  };
  const openDoc = (v: string, nextTab?: string) => {
    const n = new URLSearchParams(sp);
    if (nextTab) n.set("t", nextTab);
    n.delete("from");
    if (v) n.set("doc", v); else n.delete("doc");
    setSp(n);
  };
  const [meta, setMeta] = useState<Meta | null>(null);
  const [rows, setRows] = useState<Doc[]>([]);
  const [counts, setCounts] = useState<{ in_open: number; overdue: number; drafts: number }>({ in_open: 0, overdue: 0, drafts: 0 });
  const [q, setQ] = useState("");
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [exFrom, setExFrom] = useState(() => `${new Date().getFullYear()}-01-01`);
  const [exTo, setExTo] = useState("");
  const [creating, setCreating] = useState<string | null>(sp.get("from") && tab==="internal" ? "work" : null);
  const [err, setErr] = useState("");
  const journal = (me.perms?.office ?? 0) >= 1 || (me.perms?.office_hr ?? 0) >= 1;
  const cur = TABS.find((t) => t.key === tab) || TABS[0];
  const load = () => {
    if(tab==="internal"){reload(x=>x+1);return;}
    const p = new URLSearchParams();
    if (!journal) p.set("mine", "true"); else if (tab !== "signers") p.set("kind", cur.kinds);
    if (q.trim()) p.set("q", q.trim());
    if (onlyOpen) p.set("status", "registered,review,assigned,in_work,draft,approval,approved");
    api.get<{ items: Doc[]; counts: typeof counts }>(`/api/office/docs?${p}`)
      .then((r) => { setRows(r.items); setCounts(r.counts); setErr(""); })
      .catch((e) => setErr(errMsg(e)));
  };
  useEffect(() => { api.get<Meta>("/api/office/meta").then(setMeta).catch((e) => setErr(errMsg(e))); }, []);
  useEffect(load, [tab, onlyOpen]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!meta) return <Loading msg={err} />;
  const exportUrl = `/api/office/export?${new URLSearchParams({ kind: cur.kinds, ...(exFrom ? { date_from: exFrom } : {}), ...(exTo ? { date_to: exTo } : {}), ...(q.trim() ? { q: q.trim() } : {}), ...(onlyOpen ? { status: "registered,review,assigned,in_work,draft,approval,approved" } : {}) })}`;
  return (
    <div>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Документооборот" }]} />
      <div className="page-head"><h1>Документооборот</h1>
        {journal && <span className="muted">входящих в работе: <b>{counts.in_open}</b> · просрочено: <b className={counts.overdue ? "txt-bad" : ""}>{counts.overdue}</b></span>}
      </div>
      {err && <div className="alert error" role="alert">{err}</div>}
      {journal ? (
        <div className="tabs">
          {TABS.map((t) => <button key={t.key} className={tab === t.key ? "active" : ""} onClick={async () => { if (!(await confirmLeave())) return; setTab(t.key); setCreating(null); }}>{t.label}</button>)}
          <button className={tab === "control" ? "active" : ""} onClick={async () => { if (!(await confirmLeave())) return; setTab("control"); setCreating(null); }}>На контроле{counts.overdue ? ` · ${counts.overdue}` : ""}</button>
          <button className={tab === "guide" ? "active" : ""} onClick={async () => { if (!(await confirmLeave())) return; setTab("guide"); setCreating(null); }}>Как работать</button>
          {meta.can_signers && <button className={tab === "signers" ? "active" : ""} onClick={async () => { if (!(await confirmLeave())) return; setTab("signers"); setCreating(null); }}>Подписанты и схемы согласования</button>}
        </div>
      ) : <div className="tabs"><button onClick={()=>setTab("in")}>Мои поручения</button><button onClick={()=>setTab("internal")}>Внутренние документы</button><button onClick={()=>setTab("guide")}>Как работать</button></div>}
      {tab==="internal"? <>
        {creating==="work" && <WorkForm meta={meta} cancel={()=>{setCreating(null);openDoc("");}} onDone={d=>{setCreating(null);openDoc(d.id);load();}}/>}
        {docId&&<DocCard key={docId} id={docId} meta={meta} me={me} onClose={()=>openDoc("")} onChanged={load} onOpen={openDoc}/>}
        <div hidden={!!creating||!!docId}><WorkRegister key={sp.get("obj")||""} meta={meta} obj={sp.get("obj")||""} refresh={refresh} open={id=>openDoc(id)} create={()=>{setCreating("work");openDoc("");}}/></div>
      </> : tab === "guide" ? <OfficeGuide /> : tab === "control" && journal ? <>{docId && <DocCard key={docId} id={docId} meta={meta} me={me} onClose={() => openDoc("")} onChanged={load} onOpen={openDoc} />}<Control onOpen={(id) => openDoc(id)} /></> : tab === "signers" && meta.can_signers ? <><WorkTypes meta={meta}/><Signers meta={meta} onChange={setMeta} /><Routes meta={meta} onChange={setMeta} /></> : (
        <>
          <div className="office-bar">
            <input placeholder="№, тема, контрагент" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && load()} />
            <MobileFilters count={(onlyOpen ? 1 : 0) + (exFrom || exTo ? 1 : 0)}>
              <label><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} /> только в работе и черновики</label>
              {journal && <span className="office-export">
                <input type="date" value={exFrom} onChange={(e) => setExFrom(e.target.value)} aria-label="Выгрузка с" />—<input type="date" value={exTo} onChange={(e) => setExTo(e.target.value)} aria-label="по" />
                <button className="btn ghost" onClick={() => api.download(exportUrl, `office-${cur.key}.xlsx`).catch((e) => setErr(errMsg(e)))}>В Excel</button>
              </span>}
            </MobileFilters>

            {journal && (meta.can_edit || meta.can_hr) && !creating && (
              <span className="push row">
                {cur.key === "out" && <button className="btn ghost" onClick={() => api.download("/api/office/letterhead.docx", "blank.docx").catch((e) => setErr(errMsg(e)))}>Бланк письма (.docx)</button>}
                {cur.key === "out" && meta.can_signers && <a className="btn ghost" href="/settings?s=letterhead">Настроить бланк</a>}
                {cur.kinds.split(",").filter((k) => meta.can_edit || k === "order").map((k) => (
                  <button key={k} className="btn" onClick={() => { setCreating(k); openDoc(""); }}>{CREATE_LABEL[k] || meta.kinds[k]}</button>))}
              </span>
            )}
          </div>
          {creating && <NewDoc meta={meta} kind={creating} onCancel={() => setCreating(null)} onDone={(d) => { setCreating(null); openDoc(d.id); load(); }} />}
          {docId && <DocCard key={docId} id={docId} meta={meta} me={me} onClose={() => openDoc("")} onChanged={load} onOpen={openDoc} />}
          <div className="office-journal-wrap"><table className="office-table office-journal">
            <thead><tr><th>№</th><th>Дата</th><th>Вид</th><th>Тема</th><th>Контрагент</th><th>Исполнитель / подписант</th><th>Срок</th><th>Статус</th></tr></thead>
            <tbody>
              {rows.length === 0 && <tr><td colSpan={8} className="muted">Документов нет</td></tr>}
              {rows.map((d) => (
                <tr key={d.id} className={(docId === d.id ? "sel " : "") + (d.overdue ? "late" : "")} onClick={() => { openDoc(d.id); setCreating(null); }}>
                  <td className="nowrap"><b>{d.number || "черновик"}</b></td><td className="nowrap">{fmtDate(d.reg_date)}</td>
                  <td>{d.kind_title}{d.kind === "order" && d.category ? ` ${meta.order_categories[d.category]}` : ""}{d.letter_type ? ` · ${meta.letter_types[d.letter_type]}` : ""}</td>
                  <td>{d.urgent && <span className="badge bad">срочно</span>} {d.confidential && <span className="badge">конф.</span>} {d.subject}
                    {d.kind === "in" && d.reply_numbers && d.reply_numbers.length > 0 && (
                      <span className="muted"> · {d.reply_numbers.map((n) => (n === "черновик" ? "ответ: черновик" : `ответ ${n}`)).join(", ")}</span>
                    )}
                    {d.kind === "out" && d.reply_to_number && <span className="muted"> · на {d.reply_to_number}</span>}
                    {d.kind === "in" && !d.has_scan && <span className="muted"> · нет скана</span>}
                    {d.comments_count > 0 && <span className="muted"> · комм. {d.comments_count}</span>}
                    {d.acks_total > 0 && <span className={d.acks_done < d.acks_total ? "txt-bad" : "muted"}> · ознакомлено {d.acks_done}/{d.acks_total}</span>}</td>
                  <td>{d.counterparty}</td>
                  <td>{d.kind === "in" ? (d.status === "review" ? `на рассмотрении: ${d.reviewer}` : d.executor) : d.signer || d.executor}</td>
                  <td className={"nowrap" + (d.overdue ? " txt-bad" : "")}>{fmtDate(d.due_on)}</td>
                  <td><span className={"badge" + (d.overdue ? " bad" : d.status === "draft" ? " warn" : ["closed", "sent", "in_force"].includes(d.status) ? " ok" : "")}>{d.status_title}</span></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </>
      )}
    </div>
  );
}

function NewDoc({ meta, kind, onCancel, onDone }: { meta: Meta; kind: string; onCancel: () => void; onDone: (d: Doc) => void }) {
  const ru = meta.entities.find((e) => e.code === "ru") || meta.entities[0];
  const gd = meta.users.find((u) => u.name.startsWith("Добров"));
  const [f, setF] = useState<Record<string, string>>({ entity_id: ru?.id || "", kind, category: kind === "order" ? (meta.can_edit ? "od" : "hr") : "",
    letter_type: kind === "in" ? "request" : "", channel: "", tracking: "", subject: "", summary: "", body: "", counterparty: "", contact: "", address: "",
    sender_number: "", sender_date: "", received_on: todayIso(), due_on: "", executor_id: "", reviewer_id: gd?.id || "",
    signer_id: "", ref_number: "", ref_date: "", to_position: "", to_name: "", letter_executor_id: "",
    route: kind === "in" ? "review" : "", deal: "", deal_section: "sale", pages: "", attachments_count: "", note: "", client_inn: "" });
  useFormGuard(f, "новый документ");
  const [flags, setFlags] = useState({ urgent: false, confidential: kind === "order" && f.category === "hr", needs_reply: true });
  const [scan, setScan] = useState<File | null>(null);
  const [extra, setExtra] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [deals, setDeals] = useState<{ id: string; number: string; client_name?: string }[]>([]);
  useEffect(() => { api.get<{ id: string; number: string; client_name?: string }[]>("/api/deals").then(setDeals).catch(() => setDeals([])); }, []);
  const set = (k: string) => (e: { target: { value: string } }) => setF((cur) => {
    const next = { ...cur, [k]: e.target.value };
    if (k === "entity_id") next.signer_id = "";
    return next;
  });
  const isIn = kind === "in";
  const isOut = kind === "out";
  const validSigners = meta.signers.filter((s) => s.entity_id === f.entity_id && s.valid_today);
  // D-233: выбрали скан входящего — ИИ сразу предлагает реквизиты; заполняются только пустые поля, регистрирует человек
  const [pre, setPre] = useState<{ busy: boolean; msg: string; filled: string[] }>({ busy: false, msg: "", filled: [] });
  const pickScan = async (file: File | null) => {
    setScan(file);
    if (!file || !isIn || !meta.ai.enabled) return;
    setPre({ busy: true, msg: "", filled: [] });
    try {
      const r = await api.upload<{ summary?: string; letter_type?: string; due_on?: string; needs_reply?: boolean; recognized_pages?: number;
        card?: { counterparty?: string; sender_number?: string; sender_date?: string; subject?: string; contact?: string; address?: string; inn?: string } }>("/api/office/ai/prefill", file, {});
      const c = r.card || {};
      const prop: Record<string, string> = { counterparty: c.counterparty || "", sender_number: c.sender_number || "", sender_date: c.sender_date || "",
        subject: c.subject || "", contact: c.contact || "", address: c.address || "", summary: r.summary || "", due_on: r.due_on || "",
        letter_type: r.letter_type && meta.letter_types[r.letter_type] ? r.letter_type : "" } as Record<string, string>;
      const filled: string[] = [];
      setF((cur) => {
        const next = { ...cur };
        for (const [k, v] of Object.entries(prop)) {
          if (!v) continue;
          if (k === "letter_type" ? cur.letter_type === "request" && v !== "request" : !cur[k]) { next[k] = v; filled.push(k); }
        }
        next.client_inn = c.inn || "";   // D-336: привязка к клиенту по ИНН отправителя
        return next;
      });
      setPre({ busy: false, filled, msg: filled.length ? `ИИ заполнил${r.recognized_pages ? ` по скану (${r.recognized_pages} стр.)` : ""} — проверьте с письмом` : "ИИ не нашёл новых реквизитов" });
    } catch (e) { setPre({ busy: false, filled: [], msg: e instanceof Error ? `ИИ: ${e.message}` : "ИИ не ответил" }); }
  };
  const aiMark = (k: string) => pre.filled.includes(k) ? " office-ai-filled" : "";
  const letter = isIn || isOut;
  const noReplyTypes = ["notice", "other"];
  const missing = [!f.subject.trim() && "тема", isIn && !f.channel && "источник поступления", isIn && !scan && "скан письма",
    isIn && f.route === "review" && !f.reviewer_id && "руководитель", isIn && f.route === "exec" && !f.executor_id && "исполнитель",
    isIn && f.letter_type === "gov" && !f.due_on && "срок ответа из письма"].filter(Boolean) as string[];
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      let d = await api.post<Doc>("/api/office/docs", { ...f, ...flags, sender_date: f.sender_date || null, received_on: isIn ? f.received_on : null,
        ref_number: isOut ? f.ref_number : "", ref_date: isOut && f.ref_date ? f.ref_date : null,
        signer_id: !isIn && f.signer_id ? f.signer_id : null,
        to_position: isOut ? f.to_position : "", to_name: isOut ? f.to_name : "", letter_executor_id: isOut && f.letter_executor_id ? f.letter_executor_id : null,
        due_on: f.due_on || null, executor_id: isIn && f.route === "exec" ? f.executor_id || null : null, deal_ids: f.deal ? [f.deal] : [],
        deal_section: f.deal ? f.deal_section : "", pages: f.pages ? Number(f.pages) : null, attachments_count: f.attachments_count ? Number(f.attachments_count) : null,
        needs_reply: isIn ? flags.needs_reply : null });
      if (scan) d = await api.upload<Doc>(`/api/office/docs/${d.id}/files`, scan, { kind: isIn ? "scan" : "draft" });
      for (const x of extra) d = await api.upload<Doc>(`/api/office/docs/${d.id}/files`, x, { kind: "attachment" });
      if (isIn && f.route === "review" && f.reviewer_id) d = await api.post<Doc>(`/api/office/docs/${d.id}/review`, { reviewer_id: f.reviewer_id });
      onDone(d);
    } catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };
  return (
    <div className="card office-form">
      <h2>{isIn ? "Регистрация входящего" : CREATE_LABEL[kind] || meta.kinds[kind]}</h2>
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="grid2">
        <label>Юр. лицо<select value={f.entity_id} onChange={set("entity_id")}>{meta.entities.map((e) => <option key={e.id} value={e.id}>{e.prefix} · {e.name}</option>)}</select></label>
        {kind === "order" && <label>Вид приказа<select value={f.category} onChange={set("category")}>
          {Object.entries(meta.order_categories).filter(([k]) => k !== "hr" || meta.can_hr).filter(([k]) => k === "hr" || meta.can_edit).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        {kind === "internal" && <label>Вид документа<select value={f.category} onChange={set("category")}><option value="">—</option>{Object.entries(meta.internal_categories).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        {isIn && <label>Вид письма<select value={f.letter_type} onChange={(e) => { setF({ ...f, letter_type: e.target.value }); setFlags({ ...flags, needs_reply: !noReplyTypes.includes(e.target.value) }); }}>
          {Object.entries(meta.letter_types).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        {isOut && <label>Подписант<select value={f.signer_id} onChange={set("signer_id")}>
          <option value="">не выбран</option>{validSigners.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}</select></label>}
        {letter && <label>{isIn ? "Источник поступления *" : "Как отправим"}<select value={f.channel} onChange={set("channel")} className={isIn && !f.channel ? "need" : ""}>
          <option value="">{isIn ? "выберите…" : "решим при отправке"}</option>{Object.entries(meta.channels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        {letter && f.channel && meta.channel_detail[f.channel] && <label>{meta.channel_detail[f.channel][0].toUpperCase() + meta.channel_detail[f.channel].slice(1)}<input value={f.tracking} onChange={set("tracking")} /></label>}
        <label className={"span2" + aiMark("subject")}>Тема *<input value={f.subject} onChange={set("subject")} /></label>
        {letter && <label className={aiMark("counterparty")}>{isIn ? "Отправитель" : "Адресат"}<input value={f.counterparty} onChange={set("counterparty")} placeholder="организация" /></label>}
        {letter && <label className={aiMark("contact")}>Контакт<input value={f.contact} onChange={set("contact")} placeholder={isIn ? "ФИО, должность подписавшего" : "должность, ФИО, телефон"} /></label>}
        {isOut && <LetterAddressee contact={f.contact} toPosition={f.to_position} setToPosition={(v) => setF((c) => ({ ...c, to_position: v }))}
          toName={f.to_name} setToName={(v) => setF((c) => ({ ...c, to_name: v }))} executorId={f.letter_executor_id}
          setExecutorId={(v) => setF((c) => ({ ...c, letter_executor_id: v }))} users={meta.users} />}
        {letter && <label className={"span2" + aiMark("address")}>{isIn ? "Адрес / e-mail отправителя" : "Адрес / e-mail адресата"}<input value={f.address} onChange={set("address")} /></label>}
        {isOut && <label className="span2">На № … от …<span className="row office-ref-row"><input value={f.ref_number} onChange={set("ref_number")} placeholder="исх. № адресата" /><span className="muted">от</span><input type="date" value={f.ref_date} onChange={set("ref_date")} /></span></label>}
        {isIn && <label className={aiMark("sender_number")}>Исх. № отправителя<input value={f.sender_number} onChange={set("sender_number")} /></label>}
        {isIn && <label className={aiMark("sender_date")}>от<input type="date" value={f.sender_date} onChange={set("sender_date")} /></label>}
        {isIn && <label>Дата поступления<input type="date" value={f.received_on} onChange={set("received_on")} /></label>}
        {letter && <label>Листов / приложений<span className="row"><input type="number" min={0} value={f.pages} onChange={set("pages")} placeholder="листов" /><input type="number" min={0} value={f.attachments_count} onChange={set("attachments_count")} placeholder="прил." /></span></label>}
        <div className="span2 row">
          <label className="row"><input type="checkbox" checked={flags.urgent} onChange={(e) => setFlags({ ...flags, urgent: e.target.checked })} /> срочно</label>
          <label className="row"><input type="checkbox" checked={flags.confidential} onChange={(e) => setFlags({ ...flags, confidential: e.target.checked })} /> конфиденциально (видят исполнители и канцелярия)</label>
          {isIn && <label className="row"><input type="checkbox" checked={flags.needs_reply} onChange={(e) => setFlags({ ...flags, needs_reply: e.target.checked })} /> требует ответа</label>}
        </div>
        {isIn && flags.needs_reply && <label className={aiMark("due_on")}>Срок ответа<input type="date" value={f.due_on} onChange={set("due_on")} />
          <span className="muted">{f.letter_type === "gov" ? "обязательно — из письма" : f.due_on ? "" : `по умолчанию: ${({ request: "2", claim: "5 (или по договору)", complaint: "5" } as Record<string, string>)[f.letter_type] ?? "—"} раб. дн.`}</span></label>}
        {isIn && <label>Дальше<select value={f.route} onChange={set("route")}>
          <option value="review">на рассмотрение руководителю</option><option value="exec">сразу исполнителю</option><option value="later">решу позже</option></select></label>}
        {isIn && f.route === "review" && <label>Руководитель<select value={f.reviewer_id} onChange={set("reviewer_id")}><option value="">—</option>{meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select>
          <span className="muted">наложит резолюцию: исполнитель, срок, указание — или «к сведению»</span></label>}
        {isIn && f.route === "exec" && <label>Исполнитель<select value={f.executor_id} onChange={set("executor_id")}><option value="">—</option>{meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>}
        {letter && <label>Сделка<select value={f.deal} onChange={set("deal")}><option value="">без сделки</option>{deals.map((d) => <option key={d.id} value={d.id}>{d.number}{d.client_name ? ` · ${d.client_name}` : ""}</option>)}</select></label>}
        {letter && f.deal && <label>Раздел сделки<select value={f.deal_section} onChange={set("deal_section")}>
          {Object.entries({ "": "Общее", sale: "Продажа", logistics: "Логистика", service: "Сервис", legal: "Договор и юр.", execution: "Исполнение", finance: "Финансы" }).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        <label className={"span2" + aiMark("summary")}>{isIn ? "Краткое содержание" : "Краткое содержание (для журнала)"}<textarea rows={2} value={f.summary} onChange={set("summary")} /></label>
        {!isIn && <label className="span2">Текст документа<textarea rows={6} value={f.body} onChange={set("body")} placeholder="Введите текст документа без шапки и подписи" /></label>}
        <label className="span2">Комментарий делопроизводителя<input value={f.note} onChange={set("note")} placeholder="например: оригинал в папке «Претензии 2026», конверт сохранён" /></label>
        <label>{isIn ? "Скан письма *" : "Файл проекта"}<input type="file" onChange={(e) => pickScan(e.target.files?.[0] || null)} />
          {isIn && <span className="muted">{pre.busy ? "ИИ читает письмо…" : pre.msg || "скан бумажного письма или исходный файл (PDF, письмо .eml)" + (meta.ai.enabled ? " — ИИ сразу предложит реквизиты" : "")}</span>}</label>
        <label>Приложения<input type="file" multiple onChange={(e) => setExtra(Array.from(e.target.files || []))} /></label>
      </div>
      <div className="row">
        <button className="btn" disabled={busy || missing.length > 0} onClick={save}>{isIn ? "Зарегистрировать — номер сразу" : "Сохранить черновик"}</button>
        <button className="btn ghost" onClick={onCancel}>Отмена</button>
        <span className="muted">{missing.length ? `Не заполнено: ${missing.join(", ")}` : isIn ? "Номер присваивается при регистрации" : "Номер присваивается при регистрации или подписании"}</span>
      </div>
    </div>
  );
}

/** D-339: цепочка версий документа — номер «/N», «взамен» или «дополнение», причина; старые версии остаются в журнале. */
function Versions({ d, onOpen }: { d: Doc; onOpen: (id: string, nextTab?: string) => void }) {
  const next = d.superseded_by_id ? (d.versions || []).find((v) => v.id === d.superseded_by_id) : undefined;
  return (
    <div className="office-versions">
      {d.status === "superseded" && <div className="alert warn">Заменено версией {next
        ? <a href="#" onClick={(e) => { e.preventDefault(); onOpen(next.id); }}>{next.number}</a> : "новой версией"} — действует новая версия</div>}
      {d.version_line && <div><span className="muted">Версия {d.version}</span> {d.version_line}{d.version_reason ? ` · ${d.version_reason}` : ""}</div>}
      {(d.versions || []).length > 1 && (
        <div className="row"><span className="muted">Версии:</span>
          {(d.versions || []).map((v) => v.id === d.id
            ? <b key={v.id}>{v.number || `/${v.version} черновик`} · {v.status_title}</b>
            : <a key={v.id} href="#" title={v.reason} onClick={(e) => { e.preventDefault(); onOpen(v.id); }}>
              {v.number || `/${v.version} черновик`} · {v.status_title}{v.mode === "supplement" ? " · дополнение" : ""}</a>)}
        </div>
      )}
    </div>
  );
}

function VersionForm({ d, onDone, onCancel }: { d: Doc; onDone: (x: Doc) => void; onCancel: () => void }) {
  const [mode, setMode] = useState<"replace" | "supplement">("replace");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const base = d.number.split("/")[0];
  const n = Math.max(...(d.versions || []).map((v) => v.version), d.version || 1) + 1;
  const save = () => {
    setBusy(true); setErr("");
    api.post<Doc>(`/api/office/docs/${d.id}/version`, { mode, reason })
      .then(onDone).catch((e) => setErr(errMsg(e))).finally(() => setBusy(false));
  };
  return (
    <div className="card office-form">
      <h2>Новая версия {base}/{n}</h2>
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="row">
        <label><input type="radio" checked={mode === "replace"} onChange={() => setMode("replace")} /> Взамен — {d.number} перестанет действовать после подписания новой версии</label>
        <label><input type="radio" checked={mode === "supplement"} onChange={() => setMode("supplement")} /> Дополнение — {d.number} продолжит действовать</label>
      </div>
      <label>Причина изменения<input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="например: исправлен срок поставки" /></label>
      <div className="muted">Будет создан черновик с тем же текстом и приложениями; дальше — обычные согласование, подпись и отправка.</div>
      <div className="row"><button className="btn" disabled={busy || reason.trim().length < 3} onClick={save}>Создать черновик версии</button>
        <button className="btn ghost" onClick={onCancel}>Отмена</button></div>
    </div>
  );
}

function DocCard({ id, meta, me, onClose, onChanged, onOpen }: { id: string; meta: Meta; me: Me; onClose: () => void; onChanged: () => void; onOpen: (id: string, nextTab?: string) => void }) {
  const [d, setD] = useState<Doc | null>(null);
  const [exec, setExec] = useState("");
  const [due, setDue] = useState("");
  const [signer, setSigner] = useState("");
  const [regDate, setRegDate] = useState(todayIso);
  const [reviewer, setReviewer] = useState(meta.users.find((u) => u.name.startsWith("Добров"))?.id || "");
  const [sendCh, setSendCh] = useState("");
  const [reply, setReply] = useState(false);
  const [editing, setEditing] = useState(false);
  const [newVer, setNewVer] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dlBusy, setDlBusy] = useState<"" | "docx" | "pdf">("");
  const [err, setErr] = useState("");
  const cardRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    api.get<Doc>(`/api/office/docs/${id}`).then((x) => {
      setD(x);
      setExec(x.executor_id || "");
      setDue(x.due_on || "");
      setSendCh(x.channel || "");
      setSigner(x.signer_id || "");
      if (window.matchMedia?.("(max-width: 760px)").matches) setTimeout(() => cardRef.current?.scrollIntoView({ block: "start" }), 50);
    }).catch((e) => setErr(errMsg(e)));
  }, [id]);
  if (!d) {
    if (!err) return null;
    return (
      <div className="card office-card" ref={cardRef}>
        <div className="row"><div className="alert error" role="alert">{err}</div><a href="#" className="push" onClick={(e) => { e.preventDefault(); onClose(); }}>Закрыть</a></div>
      </div>
    );
  }
  const upd = (x: Doc) => {
    setD(x);
    setSigner(x.signer_id || "");
    setErr("");
    if (x.status !== "draft") setEditing(false);
    onChanged();
  };
  const run = async (fn: () => Promise<Doc>) => {
    setBusy(true);
    setErr("");
    try { upd(await fn()); }
    catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };
  const act = (action: string, note = "", extra: Record<string, unknown> = {}) => run(() => api.post<Doc>(`/api/office/docs/${d.id}/action`, { action, note, ...extra }));
  const signers = meta.signers.filter((s) => s.entity_id === d.entity_id && s.valid_today);
  // D-209: приказ с оплатой труда ведут по праву «Персонал: оплата труда» — решает сервер (can_edit)
  const ed = d.pay_restricted ? d.can_edit : (meta.can_edit || (d.kind === "order" && d.category === "hr" && meta.can_hr));
  const isIn = d.kind === "in";
  const isOut = d.kind === "out";
  const needRoute = !isIn && routesFor(meta, d).some((r) => r.required);
  // D-354: записка получает номер сама после последней визы — без подписанта
  const isMemo = d.kind === "memo" && !!d.doc_type_id;
  const canSignNonOut = !isIn && !isOut && (d.status === "approved" || (d.status === "draft" && !needRoute && !isMemo)) && (ed || (d.doc_type_id ? d.can_sign : d.can_edit));
  const canRegisterOut = isOut && (d.status === "approved" || (d.status === "draft" && !needRoute)) && ed;
  const canSignRegisteredOut = isOut && d.status === "registered" && (ed || d.can_edit);
  const canEditOut = isOut && d.status === "draft" && (ed || d.can_edit);
  const canReply = isIn && (d.is_executor || d.is_reviewer || ed) && ["registered", "review", "assigned", "in_work", "closed"].includes(d.status);
  const executorMain = d.executor_id === me.id;
  const myRes = isIn && d.is_reviewer && d.status === "review";
  const myAppr = !!d.approval?.my_step && d.status === "approval";
  const myAck = !!d.my_ack && !d.my_ack.acked_at;
  const isRuOut = isOut && meta.entities.some((e) => e.id === d.entity_id && e.code === "ru");
  const effectiveSigner = signer || d.signer_id || "";

  const registerOut = () => run(async () => {
    if (d.status === "draft" && signer !== (d.signer_id || "")) {
      await api.patch<Doc>(`/api/office/docs/${d.id}`, { signer_id: signer || null });
    }
    return api.post<Doc>(`/api/office/docs/${d.id}/register`, { on: regDate || null });
  });

  const signAndRegisterOut = () => run(() => api.post<Doc>(`/api/office/docs/${d.id}/sign`, { signer_id: effectiveSigner, method: "manual" }));
  // D-338: факсимиле — только сам подписант или ЗГД (решает сервер); на претензию и письмо госоргану — после подтверждения
  const faxSigner = meta.signers.find((s) => s.id === (d.signer_valid === false && signer ? signer : effectiveSigner));
  const canFax = isRuOut && !!faxSigner?.can_facsimile;
  const signFacsimile = async (extra?: Record<string, unknown>) => {
    if (!faxSigner) return;
    if (!extra && !(await askConfirm(`Поставить факсимиле ${faxSigner.full_name}? Письмо получит номер, а подписанный PDF сохранится в карточке.`, { title: "Подпись факсимиле", ok: "Подписать" }))) return;
    const go = (confirm: boolean) => api.post<Doc>(`/api/office/docs/${d.id}/sign`, { signer_id: faxSigner.id, method: "facsimile", confirm, ...(extra || {}) });
    setBusy(true); setErr("");
    try { upd(await go(false)); }
    catch (e) {
      if (e instanceof ApiError && e.status === 409 && (await askConfirm(e.message, { title: "Подпись факсимиле", ok: "Поставить факсимиле" }))) {
        try { upd(await go(true)); } catch (e2) { setErr(errMsg(e2)); }
      } else if (!(e instanceof ApiError && e.status === 409)) setErr(errMsg(e));
    } finally { setBusy(false); }
  };
  // D-340: ЗГД подписывает без согласования — шаги без ответа закрываются отметкой «не потребовалось», причина необязательна
  const canBypass = !!meta.can_bypass && !isIn && !(d.kind === "order" && d.category === "hr")
    && (d.status === "approval" || (d.status === "draft" && (needRoute || isMemo)));
  const bypassSign = async (method: "manual" | "facsimile") => {
    const waiting = (d.approval?.steps || []).filter((s) => s.status === "pending" || s.status === "waiting").map((s) => s.title || s.who).filter(Boolean);
    const reason = await askPrompt(`${waiting.length ? `Не согласовали: ${waiting.join(", ")}. ` : "Согласование не проводилось. "}Их решение больше не потребуется, согласующие получат уведомление. Причина (можно пусто)`);
    if (reason === null) return;
    const extra = { bypass: true, bypass_reason: reason };
    if (method === "facsimile") return signFacsimile(extra);
    run(() => api.post<Doc>(`/api/office/docs/${d.id}/sign`, { signer_id: effectiveSigner, method: "manual", ...extra }));
  };
  const canDelete = (isOut || isMemo || !!d.prev_version_id) && !d.revision_no && d.status === "draft" && !d.number && (ed || d.can_edit);
  const deleteDraft = async () => {
    if (!(await askConfirm(`Удалить черновик «${d.subject || "без темы"}»? Восстановить его будет нельзя.`, { title: "Удаление черновика", ok: "Удалить" }))) return;
    setBusy(true); setErr("");
    try { await api.del(`/api/office/docs/${d.id}`); onChanged(); onClose(); }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  };

  const signRegisteredOut = () => run(() => {
    const body: Record<string, unknown> = { method: "manual" };
    if (d.signer_valid === false && signer) body.signer_id = signer;
    return api.post<Doc>(`/api/office/docs/${d.id}/sign`, body);
  });

  const downloadLetter = async (ext: "docx" | "pdf") => {
    setDlBusy(ext);
    setErr("");
    try {
      await api.download(`/api/office/docs/${d.id}/letter.${ext}`, `${d.number || "проект"}.${ext}`);
    } catch (e) { setErr(errMsg(e)); }
    finally { setDlBusy(""); }
  };

  return (
    <div className="card office-card" ref={cardRef}>
      <div className="row">
        <h2>{d.number || (d.doc_type_id && d.status !== "draft" ? "Проект" : "Черновик")}{d.number && d.reg_date ? ` от ${fmtDate(d.reg_date)}` : ""} · {d.kind_title}{d.kind === "order" && d.category ? ` ${meta.order_categories[d.category]}` : ""}</h2>
        <span className={"badge" + (d.overdue ? " bad" : "")}>{d.status_title}</span>
        {d.urgent && <span className="badge bad">срочно</span>}{d.confidential && <span className="badge">конфиденциально</span>}
        <a href="#" className="push" onClick={(e) => { e.preventDefault(); onClose(); }}>Закрыть</a>
      </div>
      {err && <div className="alert error" role="alert">{err}</div>}
      {d.doc_type_id && <><WorkInfo d={d} meta={meta}/>
        {d.status==="draft" && d.can_edit && (editing ? <WorkForm meta={meta} d={d} onDone={x=>{setEditing(false);upd(x);}} cancel={()=>setEditing(false)}/> : <button className="btn ghost" onClick={()=>setEditing(true)}>Изменить черновик</button>)}</>}
      {(d.version_line || d.status === "superseded" || (d.versions || []).length > 0) && <Versions d={d} onOpen={onOpen} />}
      {(myRes || myAppr || myAck) && <div className="office-brief"><b>{d.subject}</b>{d.counterparty ? ` · ${d.counterparty}` : ""}{d.due_on ? ` · срок ${fmtDate(d.due_on)}` : ""}
        {d.files.filter((f) => ["scan", "original", "draft"].includes(f.kind)).slice(0, 2).map((f) => <a key={f.id} href={`/api/office/docs/${d.id}/files/${f.id}`} target="_blank" rel="noreferrer"> файл: {f.name}</a>)}</div>}
      {/* Моё действие — сразу под заголовком (на телефоне не листать до конца карточки): резолюция, согласование, ознакомление */}
      {myRes && <ResolutionForm d={d} meta={meta} onDone={upd} onErr={setErr} />}
      {myAppr && <ApprovalView d={d} onDone={upd} onErr={setErr} />}
      {myAck && <Acks d={d} meta={meta} ed={ed} onDone={upd} onErr={setErr} />}
      <div className="office-grid">
        <div><span className="muted">Юр. лицо</span> {d.entity_prefix} · {d.entity}</div>
        {d.pay_restricted && <div><span className="badge warn">оплата труда</span> <span className="muted">видят только ЗГД, ФД и бухгалтер по зарплате; работник — свой приказ при ознакомлении</span></div>}
        {d.doc_type_id ? null : (ed || d.can_edit) && !["signed", "sent", "in_force", "closed", "cancelled"].includes(d.status) ? (
          <PeoplePick label="Кто ещё видит" people={meta.users} value={d.viewer_ids || []}
            onChange={(v) => run(() => api.patch<Doc>(`/api/office/docs/${d.id}`, { viewer_ids: v }))} />
        ) : (d.viewer_ids || []).length > 0 && <div><span className="muted">Кто ещё видит</span> {(d.viewer_ids || []).map((i) => meta.users.find((u) => u.id === i)?.name || i).join(", ")}</div>}
        {(d.planned_acks || []).length > 0 && !["signed", "in_force", "closed"].includes(d.status) && <div><span className="muted">Ознакомить после подписания</span> {(d.planned_acks || []).map((i) => meta.users.find((u) => u.id === i)?.name || i).join(", ")}</div>}
        {d.reg_date && <div><span className="muted">Дата регистрации</span> {fmtDate(d.reg_date)}</div>}
        <div className="span2"><span className="muted">Тема</span> <b>{d.subject}</b></div>
        {d.counterparty && <div><span className="muted">{d.doc_type_id?"Контрагент":isIn ? "Отправитель" : "Адресат"}</span> {d.counterparty}{d.contact ? ` · ${d.contact}` : ""}</div>}
        {(isIn || isOut) && <ClientLink d={d} ed={(ed || d.can_edit) && d.status !== "cancelled"}
          onSave={(client_id) => run(() => api.patch<Doc>(`/api/office/docs/${d.id}`, { client_id }))} />}
        {d.address && <div><span className="muted">Адрес</span> {d.address}</div>}
        {d.sender_number && <div><span className="muted">Исх. № отправителя</span> {d.sender_number}{d.sender_date ? ` от ${fmtDate(d.sender_date)}` : ""}</div>}
        {isOut && (d.ref_number || d.ref_date) && <div><span className="muted">Ссылка</span> На № {d.ref_number || "—"}{d.ref_date ? ` от ${fmtDate(d.ref_date)}` : ""}</div>}
        {d.letter_type && <div><span className="muted">Вид</span> {meta.letter_types[d.letter_type]}{d.needs_reply ? "" : " · ответа не требует"}</div>}
        {d.channel && <div><span className="muted">{isIn ? "Источник поступления" : "Способ отправки"}</span> {meta.channels[d.channel]}{d.tracking ? ` · ${d.tracking}` : ""}</div>}
        {(d.pages || d.attachments_count) && <div><span className="muted">Объём</span> {d.pages ? `${d.pages} л.` : ""}{d.attachments_count ? ` + прил. ${d.attachments_count}` : ""}</div>}
        {d.due_on && <div><span className="muted">Срок</span> <b className={d.overdue ? "txt-bad" : ""}>{fmtDate(d.due_on)}</b></div>}
        {d.reviewer && <div><span className="muted">Рассматривает</span> {d.reviewer}</div>}
        {d.executor && <div><span className="muted">Исполнитель</span> {d.executor}{d.co_executor_ids.length ? ` + соисп. ${d.co_executor_ids.map((x) => meta.users.find((u) => u.id === x)?.name || "").join(", ")}` : ""}</div>}
        {d.signer && (
          <div>
            <span className="muted">{d.sign_method === "author" ? "Подтвердил автор" : d.signer_planned || !d.signed_on ? "Подписант" : "Подписал"}</span>{" "}
            {d.signer}
            {d.signed_on && d.sign_method !== "author" ? ` · ${fmtDate(d.signed_on)}` : ""}
            {d.signed_on && d.sign_method && d.sign_method !== "author" ? ` · ${meta.sign_methods[d.sign_method] || d.sign_method}` : ""}
            {d.signer_id && d.signer_valid === false && !["signed", "sent", "in_force", "closed", "cancelled"].includes(d.status) && (
              <> <span className="badge warn">полномочия не действуют на сегодня</span></>
            )}
          </div>
        )}
        {d.sent_on && <div><span className="muted">Отправлено</span> {fmtDate(d.sent_on)}{d.delivered_on ? ` · вручено ${fmtDate(d.delivered_on)}` : ""}</div>}
        {d.effective_on && <div><span className="muted">Вступает в силу</span> {fmtDate(d.effective_on)}</div>}
        {d.deals && d.deals.length > 0 && <div><span className="muted">Сделка</span> {d.deals.map((x) => <a key={x.id} href={`/deals/${x.id}?tab=feed`}>{x.number} </a>)}</div>}
        {d.contract && <div><span className="muted">Договор</span> <a href={`/legal?tab=contracts&open=${d.contract.id}`}>{d.contract.number || "проект"}</a> {d.contract.cp_name}</div>}
        {d.claim && <div><span className="muted">Претензия</span> <a href={`/legal?tab=claims&open=${d.claim.id}`}>{d.claim.number}</a></div>}
        {d.reply_to && (
          <div className="span2">
            <span className="muted">В ответ на</span>{" "}
            <a href="#" onClick={(e) => { e.preventDefault(); onOpen(d.reply_to!.id, "in"); }}>
              {d.reply_to.number}{d.reply_to.reg_date ? ` от ${fmtDate(d.reply_to.reg_date)}` : ""}
            </a>
            {d.reply_to.subject ? ` — ${d.reply_to.subject}` : ""}
          </div>
        )}
        {d.replies && d.replies.length > 0 && (
          <div>
            <span className="muted">Ответ</span>{" "}
            {d.replies.map((r, i) => (
              <span key={r.id}>
                {i > 0 && ", "}
                <a href="#" onClick={(e) => { e.preventDefault(); onOpen(r.id, "out"); }}>{r.number || "черновик"}</a>
              </span>
            ))}
          </div>
        )}
        {d.close_note && <div className="span2"><span className="muted">Исполнение</span> {d.close_note}</div>}
        {d.summary && <div className="span2"><span className="muted">Кратко</span> {d.summary}</div>}
        {d.note && <div className="span2"><span className="muted">Отметка канцелярии</span> {d.note}</div>}
        {d.body && !isIn && !editing && <div className="span2 office-body">{d.body}</div>}
      </div>
      <div className="office-files">
        {isIn && !d.has_scan && <span className="badge warn">нет скана — без него письмо не уйдёт на рассмотрение и исполнителю</span>}
        {isOut && d.status === "signed" && !d.files.some((f) => f.kind === "scan") && <span className="badge warn">приложите скан подписанного письма</span>}
        {d.files.map((f) => <a key={f.id} href={`/api/office/docs/${d.id}/files/${f.id}`} target="_blank" rel="noreferrer">{f.name} <span className="muted">({FILE_KIND[f.kind] || f.kind})</span></a>)}
        {d.doc_type_id && d.status==="draft" && d.can_edit && d.files.map(f=><button key={f.id} className="btn ghost" disabled={busy} onClick={()=>run(()=>api.del<Doc>("/api/office/work/draft/"+d.id+"/files/"+f.id))}>Исключить: {f.name}</button>)}
        {isRuOut && (
          <>
            <button className="btn ghost" disabled={!!dlBusy} onClick={() => downloadLetter("docx")}>
              {dlBusy === "docx" ? "Формирую…" : d.number ? "Письмо на бланке (.docx)" : "Проект на бланке (.docx)"}
            </button>
            <button className="btn ghost" disabled={!!dlBusy} onClick={() => downloadLetter("pdf")}>
              {dlBusy === "pdf" ? "Формирую PDF…" : "PDF"}
            </button>
          </>
        )}
        {(!d.doc_type_id || ["draft","signed","in_force"].includes(d.status)) && (ed || d.is_executor || d.can_edit) && (
          <>
            <label className="btn ghost">+ скан<input type="file" hidden onChange={(e) => { const x = e.target.files?.[0]; e.target.value = ""; if (x) run(() => api.upload<Doc>(`/api/office/docs/${d.id}/files`, x, { kind: "scan" })); }} /></label>
            <label className="btn ghost">+ {d.status === "draft" ? "проект / приложение" : "приложение"}<input type="file" hidden onChange={(e) => { const x = e.target.files?.[0]; e.target.value = ""; if (x) run(() => api.upload<Doc>(`/api/office/docs/${d.id}/files`, x, { kind: d.status === "draft" ? "draft" : "attachment" })); }} /></label>
          </>
        )}
      </div>
      {d.resolutions && d.resolutions.length > 0 && (
        <div className="office-res">
          {d.resolutions.map((r) => (
            <div key={r.id}><b>Резолюция</b> {r.author}, {new Date(r.at).toLocaleDateString("ru-RU")}: <b>{r.kind_title}</b>
              {r.executor ? ` — ${r.executor}` : ""}{r.co_names.length ? ` (соисп.: ${r.co_names.join(", ")})` : ""}{r.due_on ? `, срок ${fmtDate(r.due_on)}` : ""}{r.text ? ` · «${r.text}»` : ""}</div>
          ))}
        </div>
      )}
      {!myRes && (d.is_reviewer || (meta.can_signers && isIn && OPEN_IN.includes(d.status))) ? <ResolutionForm d={d} meta={meta} onDone={upd} onErr={setErr} /> : null}
      {d.approval && !myAppr && <ApprovalView d={d} onDone={upd} onErr={setErr} />}
      {!isIn && !editing && d.status === "draft" && (ed || d.can_edit) && (!isMemo || d.own) && <ApprovalStart d={d} meta={meta} onDone={upd} onErr={setErr} />}
      <div className="office-acts">
        {ed && isIn && ["registered", "assigned"].includes(d.status) && (
          <span className="row">
            <select value={reviewer} onChange={(e) => setReviewer(e.target.value)}><option value="">руководитель…</option>{meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select>
            <button className="btn ghost" disabled={busy || !reviewer || !d.has_scan} onClick={() => run(() => api.post<Doc>(`/api/office/docs/${d.id}/review`, { reviewer_id: reviewer }))}>На рассмотрение</button>
          </span>
        )}
        {ed && isIn && ["registered", "assigned", "in_work"].includes(d.status) && (
          <span className="row">
            <select value={exec} onChange={(e) => setExec(e.target.value)}><option value="">исполнитель…</option>{meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select>
            <input type="date" value={due} onChange={(e) => setDue(e.target.value)} />
            <button className="btn ghost" disabled={busy || !exec || !d.has_scan} onClick={() => run(() => api.post<Doc>(`/api/office/docs/${d.id}/assign`, { executor_id: exec, due_on: due || null }))}>{d.executor_id ? "Переназначить" : "Назначить без рассмотрения"}</button>
          </span>
        )}
        {d.is_executor && d.status === "assigned" && <button className="btn" disabled={busy} onClick={() => act("take")}>Взять в работу</button>}
        {canReply && !reply && <button className="btn" disabled={busy} onClick={() => setReply(true)}>Подготовить ответ</button>}
        {canEditOut && !editing && <button className="btn ghost" disabled={busy} onClick={() => setEditing(true)}>Изменить</button>}
        {canDelete && !editing && <button className="btn ghost" disabled={busy} onClick={deleteDraft}>Удалить черновик</button>}
        {d.can_version && !newVer && <button className="btn ghost" disabled={busy} onClick={() => setNewVer(true)}
          title="Изменить документ после регистрации: номер сохранится с признаком /2, прежняя версия останется в журнале">Новая версия</button>}
        {executorMain && ["assigned", "in_work"].includes(d.status) && (
          <button className="btn ghost" disabled={busy} onClick={async () => { const n = await askPrompt("Почему возвращаете? Например: «не мой вопрос — прошу передать юристу» или «прошу продлить срок до 05.12: ждём завод»"); if (n) run(() => api.post<Doc>(`/api/office/docs/${d.id}/return`, { reason: n })); }}>Вернуть / продлить срок</button>)}
        {isIn && (d.is_executor || ed) && ["registered", "assigned", "in_work"].includes(d.status) && (
          <button className="btn ghost" disabled={busy} onClick={async () => { const n = await askPrompt(d.needs_reply ? "Как исполнено? Например: «ответ не требуется: …» или «ответ дан по телефону»" : "Отметка об исполнении (можно пусто — «к сведению»)"); if (n !== null) act("close", n); }}>Закрыть без письма</button>)}
        {d.kind === "order" && d.category === "hr" && ed && ["draft", "approved"].includes(d.status) && !d.number && (
          <button className="btn ghost" disabled={busy} title="Номер до подписи — чтобы распечатать приказ полностью заполненным; при подписании номер не меняется"
            onClick={() => run(() => api.post<Doc>(`/api/hr/orders/${d.id}/number`, {}))}>Присвоить номер для печати</button>)}
        {canRegisterOut && (
          <span className="row office-reg-row">
            {d.status === "draft" && (
              <select value={signer} onChange={(e) => setSigner(e.target.value)}>
                <option value="">подписант…</option>
                {signers.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}
              </select>
            )}
            <input type="date" value={regDate} onChange={(e) => setRegDate(e.target.value)} aria-label="Дата регистрации" className="office-date-compact" />
            <button className="btn" disabled={busy || !effectiveSigner} onClick={registerOut}>Зарегистрировать</button>
            <button className="btn ghost" disabled={busy || !effectiveSigner} onClick={signAndRegisterOut}>Подписано и зарегистрировать</button>
            {canFax && <button className="btn ghost" disabled={busy} onClick={() => signFacsimile()}>Подписать факсимиле</button>}
            {signers.length === 0 && <span className="muted">нет действующих подписантов у этого юр. лица — добавляет ЗГД во вкладке «Подписанты»</span>}
          </span>
        )}
        {canSignRegisteredOut && (
          <span className="row">
            {d.signer_valid === false && (
              <select value={signer} onChange={(e) => setSigner(e.target.value)}>
                <option value="">выберите действующего подписанта…</option>
                {signers.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}
              </select>
            )}
            <button className="btn" disabled={busy || (d.signer_valid === false && !signer)} onClick={signRegisteredOut}>Подписано</button>
            {canFax && <button className="btn ghost" disabled={busy || (d.signer_valid === false && !signer)} onClick={() => signFacsimile()}>Подписать факсимиле</button>}
          </span>
        )}
        {!canSignRegisteredOut && isOut && d.status === "registered" && canFax && (
          <button className="btn ghost" disabled={busy} onClick={() => signFacsimile()}>Подписать факсимиле</button>)}
        {canSignNonOut && !editing && (
          <span className="row">
            <select value={signer} onChange={(e) => setSigner(e.target.value)}><option value="">подписант…</option>
              {signers.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}</select>
            <button className="btn" disabled={busy || !signer} onClick={() => run(() => api.post<Doc>(`/api/office/docs/${d.id}/sign`, { signer_id: signer, method: "manual" }))}>Подписано — присвоить номер</button>
            {signers.length === 0 && <span className="muted">нет действующих подписантов у этого юр. лица — добавляет ЗГД во вкладке «Подписанты»</span>}
          </span>
        )}
        {canBypass && !editing && (
          <span className="row">
            {(d.status === "draft" || !d.signer_id) && (
              <select value={signer} onChange={(e) => setSigner(e.target.value)}><option value="">подписант…</option>
                {signers.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}</select>
            )}
            <button className="btn ghost" disabled={busy || !effectiveSigner} onClick={() => bypassSign("manual")}
              title="Подписано собственноручно; несогласованные шаги закроются отметкой «не потребовалось»">Подписать без согласования</button>
            {canFax && <button className="btn ghost" disabled={busy} onClick={() => bypassSign("facsimile")}>Факсимиле без согласования</button>}
          </span>
        )}
        {!isIn && d.status === "draft" && needRoute && !isMemo && <span className="muted">для этого документа согласование обязательно — зарегистрировать и подписать можно после него</span>}
        {isOut && d.status === "signed" && (ed || d.can_edit) && (
          <span className="row">
            <select value={sendCh} onChange={(e) => setSendCh(e.target.value)}><option value="">способ отправки…</option>{Object.entries(meta.channels).filter(([k]) => k !== "phone").map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
            <button className="btn" disabled={busy || !sendCh} onClick={async () => {
              const det = meta.channel_detail[sendCh];
              const t = det ? await askPrompt(`${det[0].toUpperCase() + det.slice(1)} (можно пусто)`) : "";
              if (t === null) return;
              run(async () => {
                if (t) await api.patch<Doc>(`/api/office/docs/${d.id}`, { tracking: t });
                return api.post<Doc>(`/api/office/docs/${d.id}/action`, { action: "sent", note: "", channel: sendCh });
              });
            }}>Отправлено</button>
          </span>
        )}
        {isOut && d.status === "sent" && !d.delivered_on && ed && <button className="btn ghost" disabled={busy} onClick={() => act("delivered")}>Вручено адресату</button>}
        {!isIn && !isOut && d.status === "signed" && ed && <button className="btn" disabled={busy} onClick={() => act("in_force")}>Ввести в действие</button>}
        {ed && !["closed", "cancelled"].includes(d.status) && (
          <button className="btn ghost" disabled={busy} onClick={async () => { const n = await askPrompt("Причина отмены (номер останется в журнале с отметкой)"); if (n) act("cancel", n); }}>Отменить</button>)}
      </div>
      {newVer && <VersionForm d={d} onDone={(x) => { setNewVer(false); onChanged(); onOpen(x.id); }} onCancel={() => setNewVer(false)} />}
      {reply && <ReplyForm parent={d} meta={meta} onDone={(x) => { setReply(false); onOpen(x.id, "out"); onChanged(); }} onCancel={() => setReply(false)} />}
      {editing && canEditOut && <EditOutForm d={d} meta={meta} onDone={(x) => { setEditing(false); upd(x); }} onCancel={() => setEditing(false)} />}
      {(isIn || isOut) && (ed || d.can_edit) && !["closed", "cancelled"].includes(d.status) &&
        <LinkPicker d={d} onPick={(b) => run(() => api.patch<Doc>(`/api/office/docs/${d.id}`, b))} />}
      {!myAck && ["order", "directive", "internal", "memo"].includes(d.kind) && ["signed", "in_force", "closed"].includes(d.status) && <Acks d={d} meta={meta} ed={ed} onDone={upd} onErr={setErr} />}
      {isIn && (ed || d.body) && <InText key={d.id + ":" + (d.body || "").length} d={d} ed={ed} onSave={(body) => run(() => api.patch<Doc>(`/api/office/docs/${d.id}`, { body }))} />}
      {meta.ai.enabled && <OfficeAi d={d} letterTypes={meta.letter_types} roles={meta.roles} onPatch={(b) => run(() => api.patch<Doc>(`/api/office/docs/${d.id}`, b))} />}
      <Comments d={d} onDone={upd} onErr={setErr} />
      {d.history && d.history.length > 0 && (
        <details><summary className="muted">История ({d.history.length})</summary>
          {d.history.map((h, i) => <div key={i} className="muted">{new Date(h.at).toLocaleString("ru-RU")} · {meta.users.find(u=>u.id===h.by)?.name||"Система"} · {historyNames[h.action]||h.action}{h.note ? ` · ${h.note}` : ""}</div>)}
        </details>
      )}
    </div>
  );
}

/** D-337: «Кому» на бланке — должность и ФИО в дательном падеже (подсказка по контакту, человек проверяет)
 *  и необязательный исполнитель внизу письма: ФИО, рабочий телефон Берг-Хаус, e-mail. */
function LetterAddressee({ contact, toPosition, setToPosition, toName, setToName, executorId, setExecutorId, users }: {
  contact: string; toPosition: string; setToPosition: (v: string) => void; toName: string; setToName: (v: string) => void;
  executorId: string; setExecutorId: (v: string) => void; users: { id: string; name: string }[];
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const decline = async () => {
    setBusy(true);
    setMsg("");
    try {
      const r = await api.post<{ to_position: string; to_name: string }>("/api/office/addressee", { contact });
      if (!r.to_position && !r.to_name) setMsg("В контакте нет должности и ФИО");
      else { setToPosition(r.to_position); setToName(r.to_name); setMsg("Проверьте падеж"); }
    } catch (e) { setMsg(errMsg(e)); }
    finally { setBusy(false); }
  };
  return (
    <>
      <label>Кому — должность<input value={toPosition} onChange={(e) => setToPosition(e.target.value)} placeholder="Генеральному директору" /></label>
      <label>Кому — ФИО<span className="row office-ref-row"><input value={toName} onChange={(e) => setToName(e.target.value)} placeholder="Петрову С.В." />
        <button type="button" className="btn ghost" disabled={busy || !contact.trim()} onClick={decline} title="Взять должность и ФИО из контакта в дательном падеже">По контакту</button></span>
        {msg && <span className="muted">{msg}</span>}</label>
      <label>Исполнитель внизу письма<select value={executorId} onChange={(e) => setExecutorId(e.target.value)}>
        <option value="">не указывать</option>
        {users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
      </select></label>
    </>
  );
}

/** Форма «Ответ на входящее»: предзаполняется с сервера (GET /docs/{id}/reply-draft), редактируемые реквизиты и подписант. */
function ReplyForm({ parent, meta, onDone, onCancel }: { parent: Doc; meta: Meta; onDone: (d: Doc) => void; onCancel: () => void }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState<ReplyDraft | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [counterparty, setCounterparty] = useState("");
  const [contact, setContact] = useState("");
  const [address, setAddress] = useState("");
  const [refNumber, setRefNumber] = useState("");
  const [refDate, setRefDate] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [signerId, setSignerId] = useState("");
  const [toPosition, setToPosition] = useState("");
  const [toName, setToName] = useState("");
  const [letterExecutor, setLetterExecutor] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [ai, setAi] = useState<{ busy: boolean; msg: string; filled: string[]; offers: { key: string; label: string; value: string; source: string }[];
    notes: string[]; client: ReplyAi["client"] }>({ busy: false, msg: "", filled: [], offers: [], notes: [], client: null });

  useUnsaved(body.trim(), "ответ на входящее");

  const values: Record<string, [string, (v: string) => void]> = {
    counterparty: [counterparty, setCounterparty], contact: [contact, setContact], address: [address, setAddress],
    ref_number: [refNumber, setRefNumber], ref_date: [refDate, setRefDate],
  };
  // D-334: «Заполнить по письму» — пустые поля заполняются, отличающиеся предлагаются кнопкой «Заменить»; сохраняет человек
  const fillByLetter = async () => {
    setAi({ busy: true, msg: "", filled: [], offers: [], notes: [], client: null });
    try {
      const r = await api.post<ReplyAi>(`/api/office/docs/${parent.id}/reply-ai`, {});
      const filled: string[] = [];
      const offers: { key: string; label: string; value: string; source: string }[] = [];
      for (const [k, item] of Object.entries(r.fields || {})) {
        const slot = values[k];
        if (!slot || !item.value) continue;
        const [cur, put] = slot;
        if (!cur.trim()) { put(item.value); filled.push(k); }
        else if (cur.trim() !== item.value.trim()) offers.push({ key: k, label: REPLY_FIELD[k] || k, value: item.value, source: item.source });
      }
      setAi({ busy: false, filled, offers, notes: r.notes || [], client: r.client,
        msg: filled.length || offers.length ? `${r.note}${r.recognized_pages ? ` · распознано ${r.recognized_pages} стр.` : ""}` : "ИИ не нашёл новых реквизитов" });
    } catch (e) { setAi({ busy: false, msg: errMsg(e), filled: [], offers: [], notes: [], client: null }); }
  };
  const aiMark = (k: string) => ai.filled.includes(k) ? " office-ai-filled" : "";
  // D-335: черновик текста ответа по входящему и указанию исполнителя; заменить уже написанный текст — только после подтверждения
  const [hint, setHint] = useState("");
  const [gen, setGen] = useState<{ busy: boolean; msg: string; warnings: string[]; fresh: boolean }>({ busy: false, msg: "", warnings: [], fresh: false });
  const composeText = async () => {
    if (body.trim() && !(await askConfirm("Заменить написанный текст ответа черновиком ИИ?", { title: "Черновик текста", ok: "Заменить" }))) return;
    setGen({ busy: true, msg: "", warnings: [], fresh: false });
    try {
      const r = await api.post<{ body: string; warnings: string[]; note: string }>(`/api/office/docs/${parent.id}/reply-ai/text`,
        { hint, counterparty, contact, subject });
      setBody(r.body);
      setGen({ busy: false, msg: r.note, warnings: r.warnings || [], fresh: true });
    } catch (e) { setGen({ busy: false, msg: errMsg(e), warnings: [], fresh: false }); }
  };

  useEffect(() => {
    boxRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    api.get<ReplyDraft>(`/api/office/docs/${parent.id}/reply-draft`)
      .then((r) => {
        setDraft(r);
        setCounterparty(r.counterparty || "");
        setContact(r.contact || "");
        setAddress(r.address || "");
        setRefNumber(r.ref_number || "");
        setRefDate(r.ref_date || "");
        setSubject(r.subject || "");
        setSignerId(r.signer_id || "");
        setToPosition(r.to_position || "");
        setToName(r.to_name || "");
      })
      .catch((e) => setLoadErr(errMsg(e)));
  }, [parent.id]);

  const submit = async (allowExtra = false) => {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const created = await api.post<Doc>("/api/office/docs", {
        entity_id: draft.entity_id || parent.entity_id,
        kind: "out",
        reply_to_id: parent.id,
        ...(ai.client ? { client_id: ai.client.id } : {}),
        counterparty,
        contact,
        address,
        ref_number: refNumber,
        ref_date: refDate || null,
        subject,
        body,
        signer_id: signerId || null,
        to_position: toPosition, to_name: toName, letter_executor_id: letterExecutor || null,
        ...(allowExtra ? { allow_extra_reply: true } : {}),
      });
      onDone(created);
    } catch (e) {
      if (!allowExtra && e instanceof ApiError && e.status === 409) {
        setBusy(false);
        const ok = await askConfirm(e.message, { title: "Подтвердите подготовку ответа", ok: "Создать ответ" });
        if (ok) await submit(true);
        return;
      }
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  if (loadErr) {
    return (
      <div className="office-box office-form" ref={boxRef}>
        <div className="alert error" role="alert">{loadErr}</div>
        <div className="row"><button className="btn ghost" onClick={onCancel}>Отмена</button></div>
      </div>
    );
  }
  if (!draft) return <div className="office-box" ref={boxRef}><Loading text="Подготовка формы ответа…" /></div>;

  const entity = meta.entities.find((e) => e.id === (draft.entity_id || parent.entity_id));
  const signers = (draft.signers?.length ? draft.signers : meta.signers.filter((s) => s.entity_id === parent.entity_id)).filter((s) => s.valid_today);

  return (
    <div className="office-box office-form" ref={boxRef}>
      <b>Ответ на входящее {parent.number}</b>
      {draft.warnings && draft.warnings.length > 0 && (
        <div className="alert warn" role="alert">{draft.warnings.join(". ")}</div>
      )}
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="grid2">
        <div><span className="muted">Юр. лицо</span> {entity ? `${entity.prefix} · ${entity.name}` : `${parent.entity_prefix} · ${parent.entity}`}</div>
        {parent.deals && parent.deals.length > 0 && (
          <div><span className="muted">Сделка</span> {parent.deals.map((x) => x.number).join(", ")}</div>
        )}
        {meta.ai.enabled && !parent.confidential && (
          <div className="span2 office-reply-ai">
            <div className="row">
              <button type="button" className="btn ghost" disabled={ai.busy} onClick={fillByLetter}>{ai.busy ? "ИИ читает входящее…" : "Заполнить по письму"}</button>
              <span className="muted">{ai.msg || "ИИ возьмёт адресата, контакт, адрес и номер из входящего и сверит со справочником клиентов"}</span>
            </div>
            {ai.notes.map((n, i) => <div key={i} className="alert warn" role="alert">{n}</div>)}
            {ai.client && <div className="muted">В справочнике клиентов: {ai.client.name}, ИНН {ai.client.inn}{ai.client.matched_by === "name" ? " (найден по названию)" : ""}</div>}
            {ai.offers.map((o) => (
              <div key={o.key} className="row">
                <span className="muted">{o.label}{o.source === "client" ? " (справочник)" : o.source === "reply_to" ? " (ответ просят направить)" : " (из письма)"}:</span> <b>{o.value}</b>
                <button type="button" className="btn ghost office-ai-replace" onClick={() => { values[o.key]?.[1](o.value); setAi((cur) => ({ ...cur, offers: cur.offers.filter((x) => x.key !== o.key), filled: [...cur.filled, o.key] })); }}>Заменить</button>
              </div>
            ))}
          </div>
        )}
        <label className={aiMark("counterparty")}>Адресат (организация)<input value={counterparty} onChange={(e) => setCounterparty(e.target.value)} /></label>
        <label className={aiMark("contact")}>Контакт (ФИО, должность)<input value={contact} onChange={(e) => setContact(e.target.value)} /></label>
        <LetterAddressee contact={contact} toPosition={toPosition} setToPosition={setToPosition} toName={toName} setToName={setToName}
          executorId={letterExecutor} setExecutorId={setLetterExecutor} users={meta.users} />
        <label className={"span2" + aiMark("address")}>Адрес / e-mail<input value={address} onChange={(e) => setAddress(e.target.value)} /></label>
        <label className={aiMark("ref_number") || aiMark("ref_date")}>На № … от …<span className="row office-ref-row"><input value={refNumber} onChange={(e) => setRefNumber(e.target.value)} placeholder="номер письма" /><span className="muted">от</span><input type="date" value={refDate} onChange={(e) => setRefDate(e.target.value)} /></span></label>
        <label>Подписант<select value={signerId} onChange={(e) => setSignerId(e.target.value)}>
          <option value="">не выбран</option>
          {signers.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}
        </select></label>
        <label className="span2">Тема *<input value={subject} onChange={(e) => setSubject(e.target.value)} /></label>
        {meta.ai.enabled && !parent.confidential && (
          <div className="span2 office-reply-ai">
            <div className="row office-reply-hint">
              <input value={hint} onChange={(e) => setHint(e.target.value)} placeholder="Что ответить — коротко для ИИ (необязательно): сроки, цена, позиция" aria-label="Указание для ИИ" />
              <button type="button" className="btn ghost" disabled={gen.busy} onClick={composeText}>{gen.busy ? "ИИ пишет…" : "Составить текст"}</button>
            </div>
            {gen.msg && <span className="muted">{gen.msg}</span>}
            {gen.warnings.map((w, i) => <div key={i} className="alert warn" role="alert">{w.charAt(0).toUpperCase() + w.slice(1)}</div>)}
          </div>
        )}
        <label className={"span2" + (gen.fresh ? " office-ai-filled" : "")}>Текст ответа<textarea rows={8} value={body} onChange={(e) => { setBody(e.target.value); if (gen.fresh) setGen((g) => ({ ...g, fresh: false })); }} placeholder="Текст письма без шапки и подписи" /></label>
      </div>
      <div className="row">
        <button className="btn" disabled={busy || !subject.trim()} onClick={() => submit(false)}>{busy ? "Сохраняю…" : "Сохранить черновик ответа"}</button>
        <button className="btn ghost" disabled={busy} onClick={onCancel}>Отмена</button>
      </div>
    </div>
  );
}

/** Редактирование черновика исходящего письма (доступно в статусе draft, в т.ч. после отзыва/отклонения). */
function EditOutForm({ d, meta, onDone, onCancel }: { d: Doc; meta: Meta; onDone: (d: Doc) => void; onCancel: () => void }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [subject, setSubject] = useState(d.subject || "");
  const [counterparty, setCounterparty] = useState(d.counterparty || "");
  const [contact, setContact] = useState(d.contact || "");
  const [address, setAddress] = useState(d.address || "");
  const [refNumber, setRefNumber] = useState(d.ref_number || "");
  const [refDate, setRefDate] = useState(d.ref_date || "");
  const [body, setBody] = useState(d.body || "");
  const [signerId, setSignerId] = useState(d.signer_id || "");
  const [toPosition, setToPosition] = useState(d.to_position || "");
  const [toName, setToName] = useState(d.to_name || "");
  const [letterExecutor, setLetterExecutor] = useState(d.letter_executor_id || "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const dirty = subject !== (d.subject || "") || counterparty !== (d.counterparty || "") || contact !== (d.contact || "")
    || address !== (d.address || "") || refNumber !== (d.ref_number || "") || refDate !== (d.ref_date || "")
    || body !== (d.body || "") || signerId !== (d.signer_id || "")
    || toPosition !== (d.to_position || "") || toName !== (d.to_name || "") || letterExecutor !== (d.letter_executor_id || "");
  useUnsaved(dirty, "правка черновика");
  useEffect(() => { boxRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, []);

  const signers = meta.signers.filter((s) => s.entity_id === d.entity_id && s.valid_today);
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const updated = await api.patch<Doc>(`/api/office/docs/${d.id}`, {
        subject, counterparty, contact, address,
        ref_number: refNumber, ref_date: refDate || null,
        body, signer_id: signerId || null,
        to_position: toPosition, to_name: toName, letter_executor_id: letterExecutor || null,
      });
      onDone(updated);
    } catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };

  return (
    <div className="office-box office-form" ref={boxRef}>
      <b>Редактирование черновика</b>
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="grid2">
        <label>Адресат (организация)<input value={counterparty} onChange={(e) => setCounterparty(e.target.value)} /></label>
        <label>Контакт (должность, ФИО)<input value={contact} onChange={(e) => setContact(e.target.value)} /></label>
        <LetterAddressee contact={contact} toPosition={toPosition} setToPosition={setToPosition} toName={toName} setToName={setToName}
          executorId={letterExecutor} setExecutorId={setLetterExecutor} users={meta.users} />
        <label className="span2">Адрес / e-mail<input value={address} onChange={(e) => setAddress(e.target.value)} /></label>
        <label>На № … от …<span className="row office-ref-row"><input value={refNumber} onChange={(e) => setRefNumber(e.target.value)} placeholder="номер письма" /><span className="muted">от</span><input type="date" value={refDate} onChange={(e) => setRefDate(e.target.value)} /></span></label>
        <label>Подписант<select value={signerId} onChange={(e) => setSignerId(e.target.value)}>
          <option value="">не выбран</option>
          {signers.map((s) => <option key={s.id} value={s.id}>{s.position} {s.full_name}</option>)}
        </select></label>
        <label className="span2">Тема *<input value={subject} onChange={(e) => setSubject(e.target.value)} /></label>
        <label className="span2">Текст письма<textarea rows={6} value={body} onChange={(e) => setBody(e.target.value)} placeholder="Текст письма без шапки и подписи" /></label>
      </div>
      <div className="row">
        <button className="btn" disabled={busy || !subject.trim()} onClick={save}>{busy ? "Сохраняю…" : "Сохранить"}</button>
        <button className="btn ghost" disabled={busy} onClick={onCancel}>Отмена</button>
      </div>
    </div>
  );
}

/** D-130: резолюция руководителя — исполнитель (ответственный), соисполнители, срок, указание; или «к сведению» / «в дело». */
function ResolutionForm({ d, meta, onDone, onErr }: { d: Doc; meta: Meta; onDone: (d: Doc) => void; onErr: (m: string) => void }) {
  const [kind, setKind] = useState("execute");
  const [ex, setEx] = useState(d.executor_id || "");
  const [co, setCo] = useState<string[]>([]);
  const [due, setDue] = useState(d.due_on || "");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  useUnsaved(text.trim(), "резолюция");
  return (
    <div className="office-form office-box">
      <b>{d.is_reviewer ? "Ваша резолюция" : "Резолюция"}</b>
      <div className="grid2">
        <label>Решение<select value={kind} onChange={(e) => setKind(e.target.value)}><option value="execute">к исполнению</option><option value="info">к сведению — закрыть</option><option value="file">в дело — закрыть</option></select></label>
        {kind === "execute" && <label>Ответственный исполнитель<select value={ex} onChange={(e) => setEx(e.target.value)}><option value="">—</option>{meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>}
        {kind === "execute" && <label>Соисполнители<select multiple value={co} onChange={(e) => setCo(Array.from(e.target.selectedOptions).map((o) => o.value))}>{meta.users.filter((u) => u.id !== ex).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>}
        {kind === "execute" && <label>Срок<input type="date" value={due} onChange={(e) => setDue(e.target.value)} /></label>}
        <label className="span2">Указание<input value={text} onChange={(e) => setText(e.target.value)} placeholder="например: подготовить ответ с расчётом, согласовать с юристом" /></label>
      </div>
      <button className="btn" disabled={busy || (kind === "execute" && !ex)} onClick={() => {
        setBusy(true);
        api.post<Doc>(`/api/office/docs/${d.id}/resolution`, { kind, executor_id: ex || null, co_executor_ids: co, due_on: due || null, text })
          .then(onDone).catch((e) => onErr(errMsg(e))).finally(() => setBusy(false));
      }}>Наложить резолюцию</button>
    </div>
  );
}

/** D-129: ход согласования и решение согласующего. */
function ApprovalView({ d, onDone, onErr }: { d: Doc; onDone: (d: Doc) => void; onErr: (m: string) => void }) {
  const a = d.approval!;
  const [busy, setBusy] = useState(false);
  const decide = async (decision: string) => {
    const c = await askPrompt(decision === "reject" ? "Что исправить?" : "Комментарий (можно пусто)");
    if (c === null || (decision === "reject" && !c.trim())) return;
    setBusy(true);
    api.post<Doc>(`/api/office/docs/${d.id}/approval/decide`, { decision, comment: c })
      .then(onDone).catch((e) => onErr(errMsg(e))).finally(() => setBusy(false));
  };
  return (
    <div className="office-box">
      <b>Согласование</b> {a.steps.length > 0 && <span className="muted">{a.name} · {a.mode === "seq" ? "по очереди" : "одновременно"}{a.round > 1 ? ` · круг ${a.round}` : ""}</span>}
      {a.bypassed && <div><span className="badge warn">подписано ЗГД без согласования</span> {new Date(a.bypassed.at).toLocaleString("ru-RU")}
        {a.bypassed.skipped ? ` · без ответа: ${a.bypassed.skipped}` : a.steps.length ? "" : " · согласование не проводилось"}{a.bypassed.reason ? ` · «${a.bypassed.reason}»` : ""}</div>}
      <ol className="office-steps">
        {a.steps.map((s) => <li key={s.id} className={s.status}>{s.title ? `${s.title}: ` : ""}{s.who}{s.by_name && s.by_name !== s.who ? ` (${s.by_name})` : ""} — <b>{s.status_title}</b>
          {s.at ? ` ${new Date(s.at).toLocaleString("ru-RU")}` : ""}{s.comment ? ` · «${s.comment}»` : ""}</li>)}
      </ol>
      <div className="row">
        {a.my_step && <><button className="btn" disabled={busy} onClick={() => decide("approve")}>Согласовать</button><button className="btn ghost" disabled={busy} onClick={() => decide("reject")}>Отклонить — на доработку</button></>}
        {["approval", "approved"].includes(d.status) && (d.can_edit || d.own) && <button className="btn ghost" disabled={busy} onClick={() => {
          setBusy(true);
          api.post<Doc>(`/api/office/docs/${d.id}/approval/recall`, {}).then(onDone).catch((e) => onErr(errMsg(e))).finally(() => setBusy(false));
        }}>Отозвать для правки</button>}
      </div>
    </div>
  );
}

function StepsEditor({ meta, steps, onChange }: { meta: Meta; steps: Step[]; onChange: (s: Step[]) => void }) {
  return (
    <div className="office-steps-ed">
      {steps.map((s, i) => (
        <div key={i} className="row">
          <span>{i + 1}.</span>
          <select value={s.user_id ? `u:${s.user_id}` : s.role ? `r:${s.role}` : ""} onChange={(e) => { const v = e.target.value; const n = [...steps];
            n[i] = { ...s, user_id: v.startsWith("u:") ? v.slice(2) : null, role: v.startsWith("r:") ? v.slice(2) : null }; onChange(n); }}>
            <option value="">кто согласует…</option>
            <optgroup label="Любой сотрудник с ролью">{Object.entries(meta.roles).filter(([k]) => !["admin", "observer"].includes(k)).map(([k, v]) => <option key={k} value={`r:${k}`}>{v}</option>)}</optgroup>
            <optgroup label="Сотрудник">{meta.users.map((u) => <option key={u.id} value={`u:${u.id}`}>{u.name}</option>)}</optgroup>
          </select>
          <input value={s.title || ""} placeholder="что проверяет (необязательно)" onChange={(e) => { const n = [...steps]; n[i] = { ...s, title: e.target.value }; onChange(n); }} />
          <a href="#" onClick={(e) => { e.preventDefault(); onChange(steps.filter((_, j) => j !== i)); }}>Убрать</a>
        </div>
      ))}
      <a href="#" onClick={(e) => { e.preventDefault(); onChange([...steps, {}]); }}>+ согласующий</a>
    </div>
  );
}

/** Отправить черновик на согласование: типовая схема (можно дополнить) или свой маршрут. */
function ApprovalStart({ d, meta, onDone, onErr }: { d: Doc; meta: Meta; onDone: (d: Doc) => void; onErr: (m: string) => void }) {
  const routes = routesFor(meta, d);
  const isMemo = d.kind === "memo" && !!d.doc_type_id;
  const [open, setOpen] = useState(false);
  const [rid, setRid] = useState(routes.find((r) => r.required)?.id || routes.find(r=>r.id===d.default_route_id)?.id || routes[0]?.id || "");
  const [mode, setMode] = useState("seq");
  const [steps, setSteps] = useState<Step[]>([]);
  const [busy, setBusy] = useState(false);
  if (!open) return <div className="office-acts"><button className="btn ghost" onClick={() => setOpen(true)}>На согласование…</button>
    {routes.length > 0 && <span className="muted">типовые схемы: {routes.map((r) => r.name + (r.required ? " (обязательна)" : "")).join(", ")}</span>}</div>;
  const ok = (rid || steps.length > 0) && steps.every((s) => s.user_id || s.role);
  return (
    <div className="office-form office-box">
      <b>Отправить на согласование</b>
      <div className="grid2">
        <label>Схема<select value={rid} onChange={(e) => setRid(e.target.value)}>
          {routes.map((r) => <option key={r.id} value={r.id}>{r.name}{r.required ? " — обязательна" : ""}</option>)}<option value="">свой маршрут</option></select></label>
        {!rid && <label>Порядок<select value={mode} onChange={(e) => setMode(e.target.value)}><option value="seq">по очереди</option><option value="par">одновременно</option></select></label>}
        {rid && <div className="muted">{routes.find((r) => r.id === rid)?.steps.map((s, i) => `${i + 1}. ${s.user_id ? meta.users.find((u) => u.id === s.user_id)?.name : meta.roles[s.role || ""]}${s.title ? ` (${s.title})` : ""}`).join("; ")}</div>}
      </div>
      <div className="muted">{rid ? "Добавить согласующих к схеме:" : "Согласующие:"}</div>
      <StepsEditor meta={isMemo ? { ...meta, users: meta.users.filter((u) => u.id !== d.created_by) } : meta} steps={steps} onChange={setSteps} />
      <div className="row">
        <button className="btn" disabled={busy || !ok} onClick={async () => {
          if (isMemo && !(await askConfirm("Вы подтверждаете содержание записки. После последней визы номер присвоится автоматически.", { title: "Отправка записки", ok: "Подтвердить и отправить" }))) return;
          setBusy(true);
          api.post<Doc>(`/api/office/docs/${d.id}/approval`, { route_id: rid || null, mode, steps })
            .then(onDone).catch((e) => onErr(errMsg(e))).finally(() => setBusy(false));
        }}>Отправить</button>
        <button className="btn ghost" onClick={() => setOpen(false)}>Отмена</button>
      </div>
    </div>
  );
}

function Comments({ d, onDone, onErr }: { d: Doc; onDone: (d: Doc) => void; onErr: (m: string) => void }) {
  const [t, setT] = useState("");
  const [busy, setBusy] = useState(false);
  const list = d.comments || [];
  const send = () => {
    if (!t.trim() || busy) return;
    setBusy(true);
    api.post<Doc>(`/api/office/docs/${d.id}/comments`, { text: t })
      .then((x) => { setT(""); onDone(x); })
      .catch((e) => onErr(errMsg(e)))
      .finally(() => setBusy(false));
  };
  return (
    <div className="office-comments">
      <b>Комментарии{list.length ? ` (${list.length})` : ""}</b>
      {list.map((c) => <div key={c.id}><span className="muted">{c.author}, {new Date(c.at).toLocaleString("ru-RU")}:</span> {c.text}</div>)}
      <div className="row">
        <input value={t} onChange={(e) => setT(e.target.value)} placeholder="вопрос, пояснение, где лежит оригинал…" onKeyDown={(e) => { if (e.key === "Enter") send(); }} />
        <button className="btn ghost" disabled={busy || !t.trim()} onClick={send}>Добавить</button>
      </div>
    </div>
  );
}

/** D-338: факсимиле подписанта — предпросмотр, загрузка, замена и удаление (ЗГД). Изображение — по защищённой ссылке. */
function Facsimile({ s, onChange, onErr }: { s: Signer; onChange: (m: Meta) => void; onErr: (m: string) => void }) {
  const [src, setSrc] = useState("");
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!s.has_facsimile) { setSrc(""); return; }
    let href = ""; let alive = true;
    const headers: Record<string, string> = {};
    const dev = getDevUser(); if (dev) headers["X-Dev-User"] = dev;
    fetch(`/api/office/signers/${s.id}/facsimile.png?v=${encodeURIComponent(s.facsimile_at || "")}`, { headers, credentials: "include" })
      .then((r) => (r.ok ? r.blob() : null)).then((b) => { if (b && alive) { href = URL.createObjectURL(b); setSrc(href); } }).catch(() => undefined);
    return () => { alive = false; if (href) URL.revokeObjectURL(href); };
  }, [s.id, s.has_facsimile, s.facsimile_at]);
  const upload = async (file: File | null) => {
    if (!file) return;
    setBusy(true); onErr("");
    try { onChange(await api.upload<Meta>(`/api/office/signers/${s.id}/facsimile`, file)); }
    catch (e) { onErr(errMsg(e)); }
    finally { setBusy(false); if (input.current) input.current.value = ""; }
  };
  const remove = async () => {
    if (!(await askConfirm(`Удалить факсимиле ${s.full_name}? Уже подписанные письма не изменятся.`, { title: "Факсимиле", ok: "Удалить" }))) return;
    setBusy(true); onErr("");
    try { onChange(await api.del<Meta>(`/api/office/signers/${s.id}/facsimile`)); }
    catch (e) { onErr(errMsg(e)); }
    finally { setBusy(false); }
  };
  return (
    <span className="row office-fax">
      {s.has_facsimile && (src ? <img src={src} alt={`Факсимиле ${s.full_name}`} className="office-fax-img" /> : <span className="muted">загружено</span>)}
      <input ref={input} type="file" accept="image/png,image/jpeg" hidden onChange={(e) => upload(e.target.files?.[0] || null)} />
      <button type="button" className="btn ghost" disabled={busy} onClick={() => input.current?.click()} title="PNG на прозрачном фоне или скан на белом, до 1 МБ">
        {busy ? "Загрузка…" : s.has_facsimile ? "Заменить" : "Загрузить"}</button>
      {s.has_facsimile && <button type="button" className="btn ghost" disabled={busy} onClick={remove}>Удалить</button>}
    </span>
  );
}

function Signers({ meta, onChange }: { meta: Meta; onChange: (m: Meta) => void }) {
  const empty = { entity_id: meta.entities[0]?.id || "", full_name: "", position: "", basis: "", valid_from: "", valid_to: "", methods: ["manual"] as string[], is_active: true,
    user_id: "" as string | null };
  const [f, setF] = useState<typeof empty & { id?: string }>(empty);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const save = () => {
    setBusy(true);
    setErr("");
    const body = { entity_id: f.entity_id, full_name: f.full_name, position: f.position, basis: f.basis, methods: f.methods, is_active: f.is_active,
      valid_from: f.valid_from || null, valid_to: f.valid_to || null, user_id: f.user_id || null };
    (f.id ? api.patch<Meta>(`/api/office/signers/${f.id}`, body) : api.post<Meta>("/api/office/signers", body))
      .then((m) => { onChange(m); setF(empty); })
      .catch((e) => setErr(errMsg(e)))
      .finally(() => setBusy(false));
  };
  return (
    <div>
      {err && <div className="alert error" role="alert">{err}</div>}
      <table className="office-table">
        <thead><tr><th>Юр. лицо</th><th>Подписант</th><th>Основание</th><th>Полномочия</th><th>Способы подписи</th><th>Факсимиле</th><th /></tr></thead>
        <tbody>
          {meta.signers.length === 0 && <tr><td colSpan={7} className="muted">Подписантов нет — добавьте ниже</td></tr>}
          {meta.signers.map((s) => (
            <tr key={s.id} className={s.valid_today ? "" : "muted"}>
              <td>{meta.entities.find((e) => e.id === s.entity_id)?.prefix}</td><td>{s.position} <b>{s.full_name}</b></td><td>{s.basis}</td>
              <td>{s.valid_from ? `с ${fmtDate(s.valid_from)} ` : ""}{s.valid_to ? `по ${fmtDate(s.valid_to)}` : ""}{!s.valid_today && " · не действует"}</td>
              <td>{s.methods.map((m) => meta.sign_methods[m]).join(", ")}</td>
              <td><Facsimile s={s} onChange={onChange} onErr={setErr} /></td>
              <td><a href="#" onClick={(e) => { e.preventDefault(); setF({ ...empty, ...s, valid_from: s.valid_from || "", valid_to: s.valid_to || "", user_id: s.user_id || "" }); }}>Изменить</a></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="card office-form">
        <h2>{f.id ? "Изменить подписанта" : "Новый подписант"}</h2>
        <div className="grid2">
          <label>Юр. лицо<select value={f.entity_id} onChange={(e) => setF({ ...f, entity_id: e.target.value })}>{meta.entities.map((e) => <option key={e.id} value={e.id}>{e.prefix} · {e.name}</option>)}</select></label>
          <label>ФИО<input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></label>
          <label>Должность<input value={f.position} onChange={(e) => setF({ ...f, position: e.target.value })} /></label>
          <label>Основание подписи<input value={f.basis} onChange={(e) => setF({ ...f, basis: e.target.value })} placeholder="Устав / доверенность № … от …" /></label>
          <label>Полномочия с<input type="date" value={f.valid_from} onChange={(e) => setF({ ...f, valid_from: e.target.value })} /></label>
          <label>по<input type="date" value={f.valid_to} onChange={(e) => setF({ ...f, valid_to: e.target.value })} /></label>
          <label>Учётная запись в CRM<select value={f.user_id || ""} onChange={(e) => setF({ ...f, user_id: e.target.value })}>
            <option value="">не связана</option>{meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select>
            <span className="muted">нужна, чтобы подписант сам ставил факсимиле</span></label>
          <div className="span2 row">Способы подписи:
            {Object.entries(meta.sign_methods).map(([k, v]) => <label key={k}><input type="checkbox" checked={f.methods.includes(k)} onChange={(e) => setF({ ...f, methods: e.target.checked ? [...f.methods, k] : f.methods.filter((x) => x !== k) })} /> {v}</label>)}
            <span className="muted">факсимиле — после загрузки изображения в таблице выше; ЭЦП — следующим этапом</span>
          </div>
          <label><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> действует</label>
        </div>
        <div className="row"><button className="btn" disabled={busy || f.full_name.trim().length < 2} onClick={save}>{f.id ? "Сохранить" : "Добавить"}</button>
          {f.id && <button className="btn ghost" onClick={() => setF(empty)}>Отмена</button>}</div>
      </div>
    </div>
  );
}

/** Типовые схемы согласования (ведёт ЗГД): для каких документов, кто согласует, по очереди или одновременно, обязательна ли. */
function Routes({ meta, onChange }: { meta: Meta; onChange: (m: Meta) => void }) {
  const empty: Omit<Route, "id"> & { id?: string } = { name: "", kinds: ["out"], categories: [], entity_id: null, mode: "seq", steps: [{}], required: false, is_active: true };
  const [f, setF] = useState(empty);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const kinds = { out: "исходящие", order: "приказы", directive: "распоряжения", memo: "служебные записки", internal: "внутренние" } as Record<string, string>;
  const save = () => {
    setBusy(true);
    setErr("");
    (f.id ? api.patch<Meta>(`/api/office/routes/${f.id}`, f) : api.post<Meta>("/api/office/routes", f))
      .then((m) => { onChange(m); setF(empty); })
      .catch((e) => setErr(errMsg(e)))
      .finally(() => setBusy(false));
  };
  const who = (s: Step) => (s.user_id ? meta.users.find((u) => u.id === s.user_id)?.name : meta.roles[s.role || ""]) + (s.title ? ` (${s.title})` : "");
  return (
    <div>
      <h2>Схемы согласования</h2>
      {err && <div className="alert error" role="alert">{err}</div>}
      <table className="office-table">
        <thead><tr><th>Схема</th><th>Документы</th><th>Юр. лицо</th><th>Согласующие</th><th>Обязательна</th><th /></tr></thead>
        <tbody>
          {meta.routes.length === 0 && <tr><td colSpan={6} className="muted">Схем нет — без схемы автор собирает маршрут сам</td></tr>}
          {meta.routes.map((r) => (
            <tr key={r.id} className={r.is_active ? "" : "muted"}>
              <td><b>{r.name}</b></td><td>{r.kinds.map((k) => kinds[k]).join(", ") || "все"}{r.categories.length ? ` · ${r.categories.map((c) => meta.order_categories[c] || c).join(", ")}` : ""}</td>
              <td>{meta.entities.find((e) => e.id === r.entity_id)?.prefix || "все"}</td>
              <td>{r.steps.map(who).join(r.mode === "seq" ? " → " : " + ")}</td><td>{r.required ? "да" : "нет"}</td>
              <td><a href="#" onClick={(e) => { e.preventDefault(); setF({ ...r }); }}>Изменить</a></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="card office-form">
        <h2>{f.id ? "Изменить схему" : "Новая схема"}</h2>
        <div className="grid2">
          <label>Название<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Претензионные письма — юрист и ФД" /></label>
          <label>Юр. лицо<select value={f.entity_id || ""} onChange={(e) => setF({ ...f, entity_id: e.target.value || null })}><option value="">все</option>{meta.entities.map((e) => <option key={e.id} value={e.id}>{e.prefix} · {e.name}</option>)}</select></label>
          <div className="span2 row">Документы:
            {Object.entries(kinds).map(([k, v]) => <label key={k} className="row"><input type="checkbox" checked={f.kinds.includes(k)} onChange={(e) => setF({ ...f, kinds: e.target.checked ? [...f.kinds, k] : f.kinds.filter((x) => x !== k) })} /> {v}</label>)}
          </div>
          {f.kinds.includes("order") && <div className="span2 row">Вид приказа:
            {Object.entries(meta.order_categories).map(([k, v]) => <label key={k} className="row"><input type="checkbox" checked={f.categories.includes(k)} onChange={(e) => setF({ ...f, categories: e.target.checked ? [...f.categories, k] : f.categories.filter((x) => x !== k) })} /> {v}</label>)}
            <span className="muted">пусто — все</span></div>}
          <label>Порядок<select value={f.mode} onChange={(e) => setF({ ...f, mode: e.target.value })}><option value="seq">по очереди</option><option value="par">одновременно</option></select></label>
          <div className="row"><label className="row"><input type="checkbox" checked={f.required} onChange={(e) => setF({ ...f, required: e.target.checked })} /> обязательна — без неё не подписать</label>
            <label className="row"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> действует</label></div>
        </div>
        <StepsEditor meta={meta} steps={f.steps} onChange={(steps) => setF({ ...f, steps })} />
        <div className="row"><button className="btn" disabled={busy || f.name.trim().length < 2 || !f.steps.length || !f.steps.every((s) => s.user_id || s.role)} onClick={save}>{f.id ? "Сохранить" : "Добавить схему"}</button>
          {f.id && <button className="btn ghost" onClick={() => setF(empty)}>Отмена</button>}</div>
      </div>
    </div>
  );
}


/** Текст входящего (D-134): для поиска и ИИ, если скан без текстового слоя — делопроизводитель вставляет текст письма. */
function InText({ d, ed, onSave }: { d: Doc; ed: boolean; onSave: (body: string) => Promise<unknown> }) {
  const [t, setT] = useState(d.body || "");
  const [open, setOpen] = useState(false);
  return (
    <details className="office-box" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary><b>Текст письма</b> <span className="muted">{d.body ? `${d.body.length} знаков` : "не внесён — нужен для поиска и ИИ, если скан без текстового слоя"}</span></summary>
      {ed ? <div className="office-form"><textarea rows={8} value={t} onChange={(e) => setT(e.target.value)} placeholder="Скопируйте текст из письма или PDF" />
        <div className="row"><button className="btn ghost" disabled={t === (d.body || "")} onClick={() => onSave(t)}>Сохранить текст</button></div></div>
        : <div className="office-body">{d.body}</div>}
    </details>
  );
}

type CtlRow = { user_id: string | null; name: string; open: number; today: number; overdue: number; closed_30: number; on_time_30: number;
  late_docs: { id: string; number: string; subject: string; due_on: string; days: number }[] };

/** Панель «на контроле» (D-133): у кого сколько документов в работе, срок сегодня, просрочено; за 30 дней — закрыто и в срок. */
function Control({ onOpen }: { onOpen: (id: string) => void }) {
  const [data, setData] = useState<{ as_of: string; items: CtlRow[]; total: Omit<CtlRow, "user_id" | "name" | "late_docs"> } | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api.get<typeof data>("/api/office/control").then(setData).catch((e) => setErr(errMsg(e))); }, []);
  if (!data) return <Loading msg={err} />;
  const pct = (a: number, b: number) => (b ? `${Math.round((a / b) * 100)}%` : "—");
  return (
    <div>
      <p className="muted">Напоминания уходят сами: исполнителю — за рабочий день до срока и в день срока; после срока — исполнителю, руководителю, наложившему резолюцию, и делопроизводителю, дальше раз в 3 рабочих дня.</p>
      <table className="office-table office-control">
        <thead><tr><th>Исполнитель</th><th className="num">В работе</th><th className="num">Срок сегодня</th><th className="num">Просрочено</th><th className="num">Закрыто за 30 дней</th><th className="num">В срок</th><th>Просроченные</th></tr></thead>
        <tbody>
          {data.items.length === 0 && <tr><td colSpan={7} className="muted">Документов в работе нет</td></tr>}
          {data.items.map((r) => (
            <tr key={r.user_id || "none"} className={r.overdue ? "late" : ""}>
              <td><b>{r.name}</b></td><td className="num">{r.open}</td><td className="num">{r.today || ""}</td><td className={"num" + (r.overdue ? " txt-bad" : "")}>{r.overdue || ""}</td>
              <td className="num">{r.closed_30 || ""}</td><td className="num">{pct(r.on_time_30, r.closed_30)}</td>
              <td>{r.late_docs.map((x) => <div key={x.id}><a href="#" onClick={(e) => { e.preventDefault(); onOpen(x.id); }}>{x.number}</a> {x.subject} <span className="txt-bad">· {x.days} р. д.</span></div>)}</td>
            </tr>
          ))}
          <tr><td><b>Итого</b></td><td className="num"><b>{data.total.open}</b></td><td className="num">{data.total.today}</td><td className="num txt-bad">{data.total.overdue}</td>
            <td className="num">{data.total.closed_30}</td><td className="num">{pct(data.total.on_time_30, data.total.closed_30)}</td><td /></tr>
        </tbody>
      </table>
    </div>
  );
}


/** D-136: привязка письма к договору или претензии юр. блока. */
function LinkPicker({ d, onPick }: { d: Doc; onPick: (b: Record<string, string | null>) => Promise<unknown> }) {
  const [open, setOpen] = useState(false);
  const [what, setWhat] = useState<"contract" | "claim">("contract");
  const [q, setQ] = useState("");
  const [res, setRes] = useState<{ id: string; label: string }[]>([]);
  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => api.get<{ id: string; label: string }[]>(`/api/office/lookup?what=${what}&q=${encodeURIComponent(q)}`).then(setRes).catch(() => setRes([])), 250);
    return () => clearTimeout(t);
  }, [open, what, q]);
  if (!open) return (
    <div className="office-acts">
      <button className="btn ghost" onClick={() => setOpen(true)}>{d.contract || d.claim ? "Изменить привязку к договору / претензии" : "Привязать к договору / претензии"}</button>
      {(d.contract || d.claim) && <button className="btn ghost" onClick={() => onPick({ contract_id: null, claim_id: null })}>Отвязать</button>}
    </div>);
  return (
    <div className="office-box office-form">
      <div className="row">
        <select value={what} onChange={(e) => setWhat(e.target.value as "contract" | "claim")}><option value="contract">договор</option><option value="claim">претензия</option></select>
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="номер, контрагент, предмет" />
        <button className="btn ghost" onClick={() => setOpen(false)}>Отмена</button>
      </div>
      <div className="office-pick">{res.length === 0 ? <span className="muted">ничего не найдено</span> : res.map((r) => (
        <a key={r.id} href="#" onClick={(e) => { e.preventDefault(); onPick(what === "claim" ? { claim_id: r.id } : { contract_id: r.id }).then(() => setOpen(false)); }}>{r.label}</a>))}</div>
    </div>
  );
}

/** D-140: ознакомление с приказом / распоряжением — лист ознакомления, назначение, отметка «Ознакомлен». */
function Acks({ d, meta, ed, onDone, onErr }: { d: Doc; meta: Meta; ed: boolean; onDone: (d: Doc) => void; onErr: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [users, setUsers] = useState<string[]>([]);
  const [roles, setRoles] = useState<string[]>([]);
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const list = d.acks || [];
  return (
    <div className="office-box">
      <b>Ознакомление</b> {d.acks_total > 0 && <span className="muted">ознакомлено {d.acks_done} из {d.acks_total}</span>}
      {d.my_ack && (d.my_ack.acked_at
        ? <div className="alert ok">Вы ознакомились {new Date(d.my_ack.acked_at).toLocaleString("ru-RU")}</div>
        : <div className="alert warn row">Ознакомьтесь с документом и подтвердите.
            <button className="btn" disabled={busy} onClick={() => {
              setBusy(true);
              api.post<Doc>(`/api/office/docs/${d.id}/ack`, {}).then(onDone).catch((e) => onErr(errMsg(e))).finally(() => setBusy(false));
            }}>Ознакомлен(а)</button></div>)}
      {list.length > 0 && <table className="office-table"><tbody>{list.map((a) => (
        <tr key={a.user_id}><td>{a.name}</td><td className={a.acked_at ? "" : "txt-bad"}>{a.acked_at ? `ознакомлен(а) ${new Date(a.acked_at).toLocaleString("ru-RU")}` : "не ознакомлен(а)"}</td>
          <td className="muted">назначено {new Date(a.at).toLocaleDateString("ru-RU")}</td>
          <td>{ed && !a.acked_at && <a href="#" onClick={(e) => { e.preventDefault(); api.del<Doc>(`/api/office/docs/${d.id}/acks/${a.user_id}`).then(onDone).catch((er) => onErr(errMsg(er))); }}>Убрать</a>}</td></tr>))}</tbody></table>}
      {ed && d.status !== "closed" && (!open ? <div className="office-acts"><button className="btn ghost" onClick={() => setOpen(true)}>{list.length ? "Добавить сотрудников" : "Назначить ознакомление"}</button>
        <span className="muted">сотрудник получит задачу «Ознакомиться»; не ознакомился за 3 рабочих дня — напоминание</span></div> : (
        <div className="office-form grid2">
          <label className="row span2"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> все сотрудники</label>
          {!all && <label>Роли<select multiple value={roles} onChange={(e) => setRoles(Array.from(e.target.selectedOptions).map((o) => o.value))}>
            {Object.entries(meta.roles).filter(([k]) => !["admin", "observer"].includes(k)).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
          {!all && <label>Сотрудники<select multiple value={users} onChange={(e) => setUsers(Array.from(e.target.selectedOptions).map((o) => o.value))}>
            {meta.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>}
          <div className="row span2"><button className="btn" disabled={busy || (!all && !users.length && !roles.length)}
            onClick={() => {
              setBusy(true);
              api.post<Doc>(`/api/office/docs/${d.id}/acks`, { everyone: all, roles, user_ids: users })
                .then((x) => { setOpen(false); setUsers([]); setRoles([]); setAll(false); onDone(x); })
                .catch((e) => onErr(errMsg(e)))
                .finally(() => setBusy(false));
            }}>Назначить</button>
            <button className="btn ghost" onClick={() => setOpen(false)}>Отмена</button></div>
        </div>))}
    </div>
  );
}


// D-336: клиент письма — ссылка на карточку клиента (там же контакт из письма); привязку можно сменить или снять
const clientUrl = (id: string) => `/legal?tab=counterparties&type=clients&client=${id}`;
function ClientLink({ d, ed, onSave }: { d: Doc; ed: boolean; onSave: (clientId: string | null) => Promise<unknown> }) {
  const [edit, setEdit] = useState(false);
  const [list, setList] = useState<{ id: string; name: string; inn: string }[]>([]);
  const [q, setQ] = useState("");
  const open = () => {
    setEdit(true);
    setQ("");
    if (!list.length) api.get<{ id: string; name: string; inn: string }[]>("/api/refs/clients").then(setList).catch(() => setList([]));
  };
  const label = (c: { name: string; inn: string }) => `${c.name}${c.inn ? ` · ИНН ${c.inn}` : ""}`;
  const picked = list.find((c) => label(c) === q);
  if (edit) return (
    <div className="span2 office-client-pick">
      <span className="muted">Клиент</span>
      <input list={`office-clients-${d.id}`} value={q} onChange={(e) => setQ(e.target.value)} placeholder="название или ИНН" autoFocus />
      <datalist id={`office-clients-${d.id}`}>{list.map((c) => <option key={c.id} value={label(c)} />)}</datalist>
      <button className="btn" disabled={!picked} onClick={() => picked && onSave(picked.id).then(() => setEdit(false))}>Привязать</button>
      {d.client_id && <button className="btn ghost" onClick={() => onSave(null).then(() => setEdit(false))}>снять</button>}
      <button className="btn ghost" onClick={() => setEdit(false)}>отмена</button>
    </div>
  );
  return (
    <div><span className="muted">Клиент</span>{" "}
      {d.client_id ? <a href={clientUrl(d.client_id)}>{d.client}</a> : <span className="muted">не привязан</span>}
      {d.client_id && d.contact_id && <> · <a href={clientUrl(d.client_id)} title="Контакт из письма — в контактах клиента, там его можно изменить">контакт в карточке</a></>}
      {ed && <> · <button className="linkbtn" onClick={open}>{d.client_id ? "изменить" : "привязать"}</button></>}
    </div>
  );
}
