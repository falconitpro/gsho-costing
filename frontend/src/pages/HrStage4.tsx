import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { askPrompt } from "../components/Dialogs";
import { Empty, ErrorState, Loading } from "../components/States";
import { can, type Me } from "../types";
import { notifySaved } from "../toast";
import type { HrCase } from "./HrOps";

/** «Персонал», этап 4: состав и получение ведомостей, НДФЛ за половину месяца, вычеты, исполнительные документы.
 *  НДФЛ считает ЗУП — здесь номер и дата документа, сумма (зашифрована), уведомление, уплата и сроки.
 *  Исполнительные документы — только с правом «исполнительные документы»: без него сервер не отдаёт ни одного поля. */

type Opt = { id: string; name: string };
export type Ndfl = { id: string; case_id: string; period: string; half: number; half_label: string; zup_ref: string; withheld_on: string | null; has_amount: boolean;
  amount_visible: boolean; notice_ref: string; notice_on: string | null; paid_ref: string; paid_on: string | null; notice_due: string | null; pay_due: string | null;
  finance_obligation_id: string | null; version: number; number?: string; status?: string; step_title?: string; due_on?: string | null };
type Member = { employment_id: string; employee_id: string; employee: string };
type Dup = { employment_id: string; employee: string; other_sheet: string; other_case_id: string; ok: boolean; reason: string };
export type SheetExtra = { members_count?: number; received_by?: string; received_at?: string | null; can_receive?: boolean; members_editable?: boolean;
  members_warning?: string; members?: Member[]; dups?: Dup[]; staff?: { employment_id: string; employee: string }[] };
type Deduction = { id: string; employee: string; kind_label: string; basis_label: string; doc_no: string; doc_date: string | null; received_on: string; from_month: string;
  late: boolean; needs_recalc: boolean; recalc_ref: string; recalc_on: string | null; status: string; version: number };
type WritMonth = { id: string; period: string; paid_on: string | null; income: string; withheld: string; due: string; notes: string[]; has_diff: boolean; diff_reason: string;
  over_limit: boolean; transfer_due: string | null; transferred_on: string | null; transfer_ref: string; version: number };
type Writ = { id: string; number: string; employee: string; employment_id: string; kind: string; kind_label: string; source_label: string; doc_kind_label: string;
  received_on: string; method: string; method_label: string; share_pct: number | null; keep_min: boolean; zup_ref: string; zup_on: string | null; status: string;
  status_label: string; end_reason_label: string; ended_on: string | null; return_due: string | null; returned_on: string | null; return_ref: string; version: number;
  can_edit: boolean; issues: number; secret?: Record<string, string>; months?: WritMonth[]; debt_rest?: string; limit_pct?: number | null };
type Meta = { kinds: Record<string, string>; sources: Record<string, string>; doc_kinds: Record<string, string>; methods: Record<string, string>;
  end_reasons: Record<string, string>; priority: string[] };
type S4Case = HrCase & { ndfl?: Ndfl; sheet?: HrCase["sheet"] & SheetExtra };

const err = (e: unknown) => (e as Error).message;
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, "").slice(0, 32);
const todayIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Moscow" });
const rub = (v: string | null | undefined) => (v == null || v === "" ? "—" : `${Number(v).toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽`);
const mon = (d: string) => `${d.slice(5, 7)}.${d.slice(0, 4)}`;
const WRIT_TONE: Record<string, string> = { active: "info", ending: "warn", ended: "" };

/** Поля номера и даты шагов НДФЛ — в общей строке «номер / дата» карточки дела. */
export const STAGE4_DATE: Record<string, string> = { ndfl_withheld: "Дата удержания (выплаты)", ndfl_notice: "Дата квитанции", ndfl_pay: "Дата платежа" };
export const STAGE4_NO: Record<string, string> = { ndfl_withheld: "№ отчёта ЗУП", ndfl_notice: "№ квитанции", ndfl_pay: "№ платёжного поручения" };

export function Stage4Meta({ c }: { c: S4Case }) {
  const n = c.ndfl, s = c.sheet;
  const [amount, setAmount] = useState("");
  const [msg, setMsg] = useState("");
  return <>
    {n && <>
      <div><span className="muted">Период</span><b>{mon(n.period)} · {n.half_label}</b></div>
      <div><span className="muted">Сроки</span><b>уведомление до {n.notice_due ? fmtDate(n.notice_due) : "—"} · уплата до {n.pay_due ? fmtDate(n.pay_due) : "—"}
        {!n.pay_due && <span className="hr-warn"> срок не настроен</span>}</b></div>
      <div><span className="muted">Удержано по ЗУП</span>{!n.withheld_on ? <b className="hr-warn">не внесено</b> : <b>{n.zup_ref} от {fmtDate(n.withheld_on)} · подтверждено вручную</b>}</div>
      {n.has_amount && <div><span className="muted">Сумма</span>{!n.amount_visible ? <b>скрыта (нет права «Оплата труда»)</b> : amount ? <b>{rub(amount)}</b>
        : <button className="btn ghost" onClick={() => api.get<{ amount: string }>(`/api/hr/ops/ndfl/${n.id}/amount`).then((r) => setAmount(r.amount)).catch((x) => setMsg(err(x)))}>показать (запишется в журнал)</button>}</div>}
      <div><span className="muted">Уведомление</span><b>{n.notice_on ? `№ ${n.notice_ref} от ${fmtDate(n.notice_on)}` : "не подано"}</b></div>
      <div><span className="muted">Уплата ЕНП</span><b>{n.paid_on ? `п/п ${n.paid_ref} от ${fmtDate(n.paid_on)}` : "не уплачено"}{n.finance_obligation_id ? " · обязательство в Финансах" : ""}</b></div>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
    </>}
    {s && s.members_count !== undefined && <>
      <div><span className="muted">Состав</span><b>{s.members_count ? `${s.members_count} чел.` : "не ведётся"}{s.members_warning && <span className="badge warn">{s.members_warning}</span>}</b></div>
      {s.handover_status === "done" && <div><span className="muted">Получение</span>{s.received_by ? <b>подтвердил {s.received_by}, {new Date(s.received_at || "").toLocaleString("ru-RU")}</b>
        : <b className="hr-warn">получатель ещё не подтвердил</b>}</div>}
    </>}
  </>;
}

export function Stage4Step({ need, extra, setExtra, me }: { need: string; extra: Record<string, string>; setExtra: (v: Record<string, string>) => void; me: Me }) {
  if (need !== "ndfl_withheld") return null;
  return <div className="row hr-filters">
    {can(me, "hr_payroll", 2) ? <label className="f">Удержано НДФЛ по ЗУП, ₽<input inputMode="decimal" value={extra.amount || ""} onChange={(x) => setExtra({ ...extra, amount: x.target.value })} /></label>
      : <span className="muted">Сумму вносит сотрудник с правом «Оплата труда: правка»</span>}
  </div>;
}

/** Состав ведомости (без сумм), дубли и подтверждение получения — в карточке дела ведомости. */
export function SheetMembers({ c, me, onChange }: { c: S4Case; me: Me; onChange: (c: HrCase) => void }) {
  const s = c.sheet;
  const [add, setAdd] = useState("");
  const [msg, setMsg] = useState("");
  if (!s || s.members === undefined) return null;
  const edit = can(me, "hr_cases", 2) && s.members_editable;
  const ids = (s.members || []).map((m) => m.employment_id);
  const save = async (next: string[]) => {
    setMsg("");
    try { onChange(await api.put<HrCase>(`/api/hr/ops/sheets/${s.id}/members`, { version: c.version, employment_ids: next })); setAdd(""); }
    catch (x) { setMsg(err(x)); }
  };
  const notDup = async (d: Dup) => {
    const why = await askPrompt(`${d.employee} — также в ведомости № ${d.other_sheet}. Почему это не дубль?`, "", { title: "Не дубль", required: true });
    if (!why) return;
    try { onChange(await api.post<HrCase>(`/api/hr/ops/sheets/${s.id}/dup-ok`, { version: c.version, employment_id: d.employment_id, reason: why })); }
    catch (x) { setMsg(err(x)); }
  };
  const receive = async () => {
    try { await api.post(`/api/hr/ops/sheets/${s.id}/received`); notifySaved(() => undefined, "Получение подтверждено"); onChange(await api.get<HrCase>(`/api/hr/ops/cases/${c.id}`)); }
    catch (x) { setMsg(err(x)); }
  };
  return <section className="card">
    <h3>Состав ведомости <span className="muted">{(s.members || []).length} чел. · без сумм</span></h3>
    <p className="muted">Нужен для поиска дублей: сотрудник в двух ведомостях одного вида за месяц. В авансе и зарплате дубль блокирует передачу на выплату, пока его не исключат или не отметят «не дубль» с причиной.</p>
    {(s.dups || []).length > 0 && <ul>{s.dups!.map((d) => <li key={d.employment_id + d.other_case_id}>
      <span className={`badge ${d.ok ? "ok" : "bad"}`}>{d.ok ? "не дубль" : "дубль?"}</span> <b>{d.employee}</b> — также в ведомости № {d.other_sheet}
      {d.ok ? <span className="muted"> · {d.reason}</span> : edit && <button className="btn ghost" onClick={() => notDup(d)}>Не дубль…</button>}</li>)}</ul>}
    {(s.members || []).length === 0 ? <p className="muted">Состав не внесён.</p> : <ul className="hr-chips">{s.members!.map((m) => <li key={m.employment_id}>{m.employee}
      {edit && <button className="btn ghost" aria-label={`Исключить ${m.employee}`} onClick={() => save(ids.filter((i) => i !== m.employment_id))}>×</button>}</li>)}</ul>}
    {edit && <div className="row hr-filters">
      <label className="f">Добавить<select value={add} onChange={(x) => setAdd(x.target.value)}><option value="">— сотрудник —</option>
        {(s.staff || []).filter((x) => !ids.includes(x.employment_id)).map((x) => <option key={x.employment_id} value={x.employment_id}>{x.employee}</option>)}</select></label>
      <button className="btn secondary" disabled={!add} onClick={() => save([...ids, add])}>Включить</button>
      <button className="btn ghost" onClick={() => save((s.staff || []).map((x) => x.employment_id))}>Все работающие в месяце</button>
    </div>}
    {s.can_receive && <div className="row"><button className="btn primary" onClick={receive}>Получил ведомость</button><span className="muted">вам передана на выплату</span></div>}
    {msg && <div className="alert bad" role="alert">{msg}</div>}
  </section>;
}

export function NdflForm({ employers, onDone }: { employers: Opt[]; onDone: (c: HrCase | null) => void }) {
  const [f, setF] = useState({ employer_id: employers[0]?.id || "", period: todayIso().slice(0, 7), half: "1" });
  const [msg, setMsg] = useState("");
  const go = async () => {
    setMsg("");
    try { onDone(await api.postIdem<HrCase>("/api/hr/ops/ndfl", { employer_id: f.employer_id, period: `${f.period}-01`, half: Number(f.half) }, newKey())); }
    catch (x) { setMsg(err(x)); }
  };
  return <section className="card hr-form"><h3>НДФЛ за половину месяца</h3>
    <p className="muted">Обычно дело открывается само при выплате по ведомости. Если дело за эту половину уже есть — откроется оно.</p>
    <div className="row hr-filters">
      <label className="f">Работодатель<select value={f.employer_id} onChange={(x) => setF({ ...f, employer_id: x.target.value })}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
      <label className="f">Месяц<input type="month" value={f.period} onChange={(x) => setF({ ...f, period: x.target.value })} /></label>
      <label className="f">Половина<select value={f.half} onChange={(x) => setF({ ...f, half: x.target.value })}><option value="1">1–22 число</option><option value="2">23 – конец месяца</option></select></label>
      <button className="btn primary" onClick={go}>Открыть</button><button className="btn ghost" onClick={() => onDone(null)}>Отмена</button></div>
    {msg && <div className="alert bad" role="alert">{msg}</div>}</section>;
}

/* ───────── Вкладка «Расчёты» */

export function Payroll({ me, employers, onOpenCase }: { me: Me; employers: Opt[]; onOpenCase: (id: string) => void }) {
  const [emp, setEmp] = useState(employers[0]?.id || "");
  const [year, setYear] = useState(Number(todayIso().slice(0, 4)));
  const [part, setPart] = useState<"ndfl" | "ded" | "writs">("ndfl");
  const parts: [typeof part, string][] = [["ndfl", "НДФЛ"], ...(can(me, "hr_payroll") ? [["ded", "Вычеты"] as [typeof part, string]] : []),
    ...(can(me, "hr_writs") ? [["writs", "Исполнительные документы"] as [typeof part, string]] : [])];
  return <div className="hr-cases">
    <Inbox onOpenCase={onOpenCase} />
    <div className="row hr-filters">
      <label className="f">Работодатель<select value={emp} onChange={(x) => setEmp(x.target.value)}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
      <div className="tabs hr-sec" role="tablist">{parts.map(([k, l]) => <button key={k} role="tab" aria-selected={part === k} className={part === k ? "active" : ""} onClick={() => setPart(k)}>{l}</button>)}</div>
      {part === "ndfl" && <label className="f">Год<input type="number" value={year} onChange={(x) => setYear(Number(x.target.value))} /></label>}
    </div>
    {part === "ndfl" ? <NdflList me={me} emp={emp} year={year} onOpenCase={onOpenCase} /> : part === "ded" ? <Deductions me={me} emp={emp} /> : <WritList me={me} emp={emp} />}
  </div>;
}

function Inbox({ onOpenCase }: { onOpenCase: (id: string) => void }) {
  const [rows, setRows] = useState<{ sheet_id: string; case_id: string; number: string; kind_label: string; period: string; ext_no: string; handover_on: string | null }[]>([]);
  const [msg, setMsg] = useState("");
  const load = () => api.get<{ items: typeof rows }>("/api/hr/ops/handover-inbox").then((r) => setRows(r.items)).catch(() => setRows([]));
  useEffect(() => { load(); }, []);
  if (!rows.length) return null;
  return <section className="card hr-day-list"><h3>Переданы мне на выплату <span className="muted">{rows.length}</span></h3>
    <ul>{rows.map((r) => <li key={r.sheet_id}><b>{r.number}</b> {r.kind_label} за {mon(r.period)} · № {r.ext_no} <span className="muted">передана {fmtDate(r.handover_on || "")}</span>
      <button className="btn secondary" onClick={() => api.post(`/api/hr/ops/sheets/${r.sheet_id}/received`).then(load).catch((x) => setMsg(err(x)))}>Получил</button></li>)}</ul>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    <span className="muted">Суммы здесь не показываются. <button className="btn ghost" onClick={() => onOpenCase(rows[0].case_id)}>Открыть первую</button></span></section>;
}

function NdflList({ me, emp, year, onOpenCase }: { me: Me; emp: string; year: number; onOpenCase: (id: string) => void }) {
  const [rows, setRows] = useState<Ndfl[] | null>(null);
  const [msg, setMsg] = useState("");
  const [f, setF] = useState({ period: todayIso().slice(0, 7), half: "1" });
  const load = () => api.get<{ items: Ndfl[] }>(`/api/hr/ops/ndfl?employer_id=${emp}&year=${year}`).then((r) => setRows(r.items)).catch((x) => setMsg(err(x)));
  useEffect(() => { load(); }, [emp, year]);
  const edit = can(me, "hr_cases", 2) && can(me, "hr_payroll", 2);
  const open = async () => {
    setMsg("");
    try { const c = await api.postIdem<HrCase>("/api/hr/ops/ndfl", { employer_id: emp, period: `${f.period}-01`, half: Number(f.half) }, newKey()); onOpenCase(c.id); }
    catch (x) { setMsg(err(x)); }
  };
  return <>
    <p className="muted">Дело НДФЛ открывается само при выплате зарплаты, премии, отпускных, больничных и окончательного расчёта (с аванса налог не удерживается). Половины месяца: 1–22 и 23 – конец; уведомление и уплата — по настройкам «Сроки», перенос на рабочий день — по ст. 6.1 НК; за 23–31 декабря — последний рабочий день года.</p>
    {edit && <div className="row hr-filters">
      <label className="f">Месяц<input type="month" value={f.period} onChange={(x) => setF({ ...f, period: x.target.value })} /></label>
      <label className="f">Половина<select value={f.half} onChange={(x) => setF({ ...f, half: x.target.value })}><option value="1">1–22 число</option><option value="2">23 – конец месяца</option></select></label>
      <button className="btn secondary" onClick={open}>Открыть дело вручную</button></div>}
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {!rows ? <Loading /> : rows.length === 0 ? <Empty title={`Дел НДФЛ за ${year} год нет`} hint="Появятся после первой выплаты по ведомости." /> : (
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Период</th><th>Шаг</th><th>Удержано (ЗУП)</th><th>Уведомление</th><th>Уплата</th><th>Финансы</th></tr></thead>
        <tbody>{rows.map((n) => <tr key={n.id} className="hr-row" onClick={() => onOpenCase(n.case_id)}>
          <td className="pc-name"><b>{mon(n.period)} · {n.half_label}</b> <span className="muted">{n.number}</span></td>
          <td data-label="Шаг">{n.status === "done" ? <span className="badge ok">завершено</span> : n.status === "cancelled" ? <span className="badge">отменено</span>
            : <>{n.step_title} <span className={`badge ${n.due_on && n.due_on < todayIso() ? "bad" : ""}`}>до {n.due_on ? fmtDate(n.due_on) : "—"}</span></>}</td>
          <td data-label="Удержано">{n.withheld_on ? `${n.zup_ref}, ${fmtDate(n.withheld_on)}` : <span className="hr-warn">не внесено</span>}</td>
          <td data-label="Уведомление">{n.notice_on ? fmtDate(n.notice_on) : `до ${n.notice_due ? fmtDate(n.notice_due) : "—"}`}</td>
          <td data-label="Уплата">{n.paid_on ? fmtDate(n.paid_on) : `до ${n.pay_due ? fmtDate(n.pay_due) : "—"}`}</td>
          <td data-label="Финансы">{n.finance_obligation_id ? <span className="badge info">обязательство</span> : "—"}</td></tr>)}</tbody></table>)}
  </>;
}

function Deductions({ me, emp }: { me: Me; emp: string }) {
  const [rows, setRows] = useState<Deduction[] | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<{ items: Deduction[] }>(`/api/hr/ops/deductions?employer_id=${emp}`).then((r) => setRows(r.items)).catch((x) => setMsg(err(x)));
  useEffect(() => { load(); }, [emp]);
  const recalc = async (d: Deduction) => {
    const no = await askPrompt("Номер документа перерасчёта в ЗУП:", "", { title: "Перерасчёт НДФЛ", required: true });
    if (!no) return;
    try { await api.post(`/api/hr/ops/deductions/${d.id}/recalc`, { version: d.version, ext_no: no, ext_date: todayIso() }); load(); } catch (x) { setMsg(err(x)); }
  };
  return <>
    <p className="muted">Заявления и уведомления ИФНС о вычетах вносятся в карточке сотрудника (раздел «Удержания»). Вычет с месяца раньше месяца получения требует перерасчёта в ЗУП — до отметки он блокирует закрытие месяца получения.</p>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {!rows ? <Loading /> : rows.length === 0 ? <Empty title="Вычетов нет" hint="" /> : (
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Сотрудник</th><th>Вычет</th><th>Основание</th><th>Получено</th><th>С месяца</th><th>Перерасчёт</th></tr></thead>
        <tbody>{rows.map((d) => <tr key={d.id}>
          <td className="pc-name"><b>{d.employee}</b>{d.status !== "active" && <span className="badge">отозван</span>}</td>
          <td data-label="Вычет">{d.kind_label}</td><td data-label="Основание">{d.basis_label}{d.doc_no ? ` № ${d.doc_no}` : ""}</td>
          <td data-label="Получено">{fmtDate(d.received_on)}</td><td data-label="С месяца">{mon(d.from_month)}{d.late && <span className="badge warn">поздно</span>}</td>
          <td data-label="Перерасчёт">{d.recalc_on ? `${d.recalc_ref}, ${fmtDate(d.recalc_on)}` : d.needs_recalc ? (can(me, "hr_payroll", 2)
            ? <button className="btn secondary" onClick={() => recalc(d)}>Отметить перерасчёт</button> : <span className="badge bad">нужен</span>) : "не нужен"}</td></tr>)}</tbody></table>)}
  </>;
}

function WritList({ me, emp }: { me: Me; emp: string }) {
  const [rows, setRows] = useState<Writ[] | null>(null);
  const [open, setOpen] = useState("");
  const [msg, setMsg] = useState("");
  const load = () => api.get<{ items: Writ[] }>(`/api/hr/ops/writs?employer_id=${emp}`).then((r) => setRows(r.items)).catch((x) => setMsg(err(x)));
  useEffect(() => { if (!open) load(); }, [emp, open]);
  if (open) return <WritCard id={open} me={me} onBack={() => setOpen("")} />;
  return <>
    <p className="muted">Закрытый раздел: реквизиты, взыскатель и суммы хранятся зашифрованными и видны только в карточке документа (просмотр записывается в журнал). Новый документ регистрируется в карточке сотрудника → «Удержания». Удержание считает ЗУП; CRM сверяет «должно быть» и контролирует перечисление и возврат.</p>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {!rows ? <Loading /> : rows.length === 0 ? <Empty title="Исполнительных документов нет" hint="" /> : <WritTable rows={rows} onOpen={setOpen} />}
  </>;
}

function WritTable({ rows, onOpen }: { rows: Writ[]; onOpen: (id: string) => void }) {
  return <table className="pc-table nv-cards hr-table">
    <thead><tr><th>Документ</th><th>Сотрудник</th><th>Вид</th><th>Способ</th><th>Поступил</th><th>Статус</th></tr></thead>
    <tbody>{rows.map((w) => <tr key={w.id} className="hr-row" onClick={() => onOpen(w.id)}>
      <td className="pc-name"><b>{w.number}</b> <span className="muted">{w.doc_kind_label}</span></td>
      <td data-label="Сотрудник">{w.employee}</td><td data-label="Вид">{w.kind_label}</td>
      <td data-label="Способ">{w.method_label}{w.share_pct != null && w.method !== "fixed" ? ` · ${w.share_pct} %` : ""}{w.keep_min ? " · ПМ" : ""}</td>
      <td data-label="Поступил">{fmtDate(w.received_on)}</td>
      <td data-label="Статус"><span className={`badge ${WRIT_TONE[w.status]}`}>{w.status_label}</span>{w.issues > 0 && <span className="badge bad">вопросов: {w.issues}</span>}
        {w.status === "ending" && w.return_due && <span className="muted"> вернуть до {fmtDate(w.return_due)}</span>}</td></tr>)}</tbody></table>;
}

function WritCard({ id, me, onBack }: { id: string; me: Me; onBack: () => void }) {
  const [w, setW] = useState<(Writ & Meta) | null>(null);
  const [msg, setMsg] = useState("");
  const [m, setM] = useState({ period: todayIso().slice(0, 7), paid_on: "", income: "", withheld: "", diff_reason: "" });
  const load = () => api.get<Writ & Meta>(`/api/hr/ops/writs/${id}`).then(setW).catch((x) => setMsg(err(x)));
  useEffect(() => { load(); }, [id]);
  if (!w) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const edit = can(me, "hr_writs", 2) && w.status !== "ended";
  const run = async (p: Promise<unknown>, ok: string) => { setMsg(""); try { await p; notifySaved(() => undefined, ok); load(); } catch (x) { setMsg(err(x)); } };
  const addMonth = () => run(api.postIdem(`/api/hr/ops/writs/${w.id}/months`, { ...m, period: `${m.period}-01`, paid_on: m.paid_on || null }, newKey()), "Удержание внесено");
  const reason = async (r: WritMonth) => {
    const why = await askPrompt("Причина расхождения с расчётом (например, очерёдность по ЗУП):", r.diff_reason, { title: "Расхождение", required: true });
    if (why) run(api.patch(`/api/hr/ops/writs/${w.id}/months/${r.id}`, { version: r.version, diff_reason: why }), "Причина записана");
  };
  const transfer = async (r: WritMonth) => {
    const no = await askPrompt("Номер платёжного поручения взыскателю:", "", { title: "Перечисление", required: true });
    if (!no) return;
    const late = r.transfer_due && todayIso() > r.transfer_due ? await askPrompt("Перечислено позже срока — причина:", "", { title: "Перечисление", required: true }) : "";
    if (late === null) return;
    run(api.patch(`/api/hr/ops/writs/${w.id}/months/${r.id}`, { version: r.version, transferred_on: todayIso(), transfer_ref: no, comment: late || "" }), "Перечисление отмечено");
  };
  const end = async () => {
    const code = await askPrompt(`Причина окончания (${Object.entries(w.end_reasons).map(([k, v]) => `${k} — ${v}`).join("; ")}):`, "paid", { title: "Окончание исполнения", required: true });
    if (code) run(api.post(`/api/hr/ops/writs/${w.id}/end`, { version: w.version, reason: code, ended_on: todayIso() }), "Исполнение окончено");
  };
  const ret = async () => {
    const ref = await askPrompt("Как возвращён документ (№ письма, РПО или отметка о передаче):", "", { title: "Возврат документа", required: true });
    if (ref) run(api.post(`/api/hr/ops/writs/${w.id}/return`, { version: w.version, returned_on: todayIso(), ref }), "Возврат отмечен");
  };
  const sec = w.secret || {};
  return <div className="hr-case">
    <div className="row"><button className="btn ghost" onClick={onBack}>← к списку</button></div>
    <div className="page-head"><h2>{w.number} · {w.employee}</h2><span className={`badge ${WRIT_TONE[w.status]}`}>{w.status_label}</span><span className="muted">просмотр записан в журнал</span></div>
    <div className="hr-case-grid"><div>
      <section className="card"><div className="hr-case-meta">
        <div><span className="muted">Документ</span><b>{w.doc_kind_label} № {sec.doc_no} от {sec.doc_date ? fmtDate(sec.doc_date) : "—"} · {w.source_label}</b></div>
        {sec.issuer && <div><span className="muted">Выдал</span><b>{sec.issuer}{sec.proceeding_no ? ` · ИП ${sec.proceeding_no}` : ""}</b></div>}
        <div><span className="muted">Взыскание</span><b>{w.kind_label} · {w.method_label}{w.share_pct != null && w.method !== "fixed" ? ` ${w.share_pct} %` : ""}
          {w.method === "fixed" ? ` ${rub(sec.fixed_amount)}` : ""}{w.method === "debt" ? ` · долг ${rub(sec.debt_amount)}, остаток ${rub(w.debt_rest)}` : ""}</b></div>
        <div><span className="muted">Предел</span><b>{w.limit_pct != null ? `${w.limit_pct} % дохода после НДФЛ` : <span className="hr-warn">не настроен</span>}{w.keep_min ? " · сохраняется прожиточный минимум" : ""}</b></div>
        <div><span className="muted">Получатель</span><b>{sec.recipient || sec.claimant || "—"}</b></div>
        {sec.recipient_details && <div><span className="muted">Реквизиты</span><b>{sec.recipient_details}</b></div>}
        <div><span className="muted">В ЗУП</span><b>{w.zup_ref ? `${w.zup_ref}${w.zup_on ? ` от ${fmtDate(w.zup_on)}` : ""} · подтверждено вручную` : "не отмечено"}</b></div>
        {w.ended_on && <div><span className="muted">Окончание</span><b>{w.end_reason_label}, {fmtDate(w.ended_on)}{w.return_due ? ` · вернуть до ${fmtDate(w.return_due)}` : ""}{w.returned_on ? ` · возвращён ${fmtDate(w.returned_on)} (${w.return_ref})` : ""}</b></div>}
      </div></section>
      <section className="card"><h3>Удержания по месяцам</h3>
        {(w.months || []).length === 0 ? <p className="muted">Не внесено ни одного месяца.</p> : <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Месяц</th><th>Доход после НДФЛ</th><th>Удержано (ЗУП)</th><th>Должно (CRM)</th><th>Перечисление</th></tr></thead>
          <tbody>{w.months!.map((r) => <tr key={r.id}>
            <td className="pc-name"><b>{mon(r.period)}</b>{r.paid_on && <div className="pc-sub">выплата {fmtDate(r.paid_on)}</div>}</td>
            <td data-label="Доход">{rub(r.income)}</td>
            <td data-label="Удержано">{rub(r.withheld)}{r.over_limit && <span className="badge bad">больше предела</span>}</td>
            <td data-label="Должно">{rub(r.due)}{r.notes.map((t) => <div key={t} className="pc-sub">{t}</div>)}
              {r.has_diff && (r.diff_reason ? <div className="pc-sub">расхождение: {r.diff_reason}</div> : <><span className="badge bad">расхождение</span>{edit && <button className="btn ghost" onClick={() => reason(r)}>Причина…</button>}</>)}</td>
            <td data-label="Перечисление">{r.transferred_on ? `${fmtDate(r.transferred_on)}, п/п ${r.transfer_ref}` : <>{r.transfer_due ? `до ${fmtDate(r.transfer_due)}` : "срок не настроен"}
              {edit && <button className="btn ghost" onClick={() => transfer(r)}>Перечислено</button>}</>}</td></tr>)}</tbody></table>}
        {edit && w.status === "active" && <div className="row hr-filters">
          <label className="f">Месяц<input type="month" value={m.period} onChange={(x) => setM({ ...m, period: x.target.value })} /></label>
          <label className="f">Дата выплаты дохода<input type="date" value={m.paid_on} onChange={(x) => setM({ ...m, paid_on: x.target.value })} /></label>
          <label className="f">Доход после НДФЛ, ₽<input inputMode="decimal" value={m.income} onChange={(x) => setM({ ...m, income: x.target.value })} /></label>
          <label className="f">Удержано по ЗУП, ₽<input inputMode="decimal" value={m.withheld} onChange={(x) => setM({ ...m, withheld: x.target.value })} /></label>
          <button className="btn primary" disabled={!m.income || !m.withheld} onClick={addMonth}>Внести</button></div>}
      </section>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
    </div>
      <aside>{edit && <section className="card hr-side"><h3>Действия</h3>
        {w.status === "active" && <button className="btn ghost" onClick={end}>Окончить исполнение</button>}
        {w.status === "ending" && <button className="btn primary" onClick={ret}>Документ возвращён</button>}
        <p className="muted">При увольнении документ переходит в «окончание» автоматически (по шагу «Выплата в день увольнения»); вернуть — не позднее следующего дня (ч. 4 ст. 98 229-ФЗ).</p>
      </section>}</aside>
    </div>
  </div>;
}

/* ───────── Карточка сотрудника → «Удержания» */

export function EmployeeWrits({ employeeId, employments, me }: { employeeId: string; employments: { id: string; employer: string; end_date: string | null }[]; me: Me }) {
  const [rows, setRows] = useState<Writ[] | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [ded, setDed] = useState<Deduction[]>([]);
  const [open, setOpen] = useState("");
  const [msg, setMsg] = useState("");
  const [f, setF] = useState<Record<string, string>>({ employment_id: employments[0]?.id || "", kind: "alimony", source: "bailiff", doc_kind: "writ", method: "share",
    share_pct: "25", received_on: todayIso(), doc_no: "", doc_date: "", issuer: "", proceeding_no: "", claimant: "", recipient: "", recipient_details: "", fixed_amount: "", debt_amount: "" });
  const [d, setD] = useState<Record<string, string>>({ kind: "child", basis: "application", doc_no: "", doc_date: "", received_on: todayIso(), from_month: todayIso().slice(0, 7) });
  const writs = can(me, "hr_writs");
  const load = () => {
    if (writs) api.get<{ items: Writ[] } & Meta>(`/api/hr/ops/writs?employee_id=${employeeId}`).then((r) => { setRows(r.items); setMeta(r); }).catch((x) => setMsg(err(x)));
    if (can(me, "hr_payroll")) api.get<{ items: Deduction[] }>(`/api/hr/ops/deductions?employee_id=${employeeId}`).then((r) => setDed(r.items)).catch(() => setDed([]));
  };
  useEffect(() => { if (!open) load(); }, [employeeId, open]);
  if (open) return <WritCard id={open} me={me} onBack={() => setOpen("")} />;
  const create = async () => {
    setMsg("");
    const secret = Object.fromEntries(["doc_no", "doc_date", "issuer", "proceeding_no", "claimant", "recipient", "recipient_details", "fixed_amount", "debt_amount"].map((k) => [k, f[k]]));
    try {
      await api.postIdem("/api/hr/ops/writs", { employment_id: f.employment_id, kind: f.kind, source: f.source, doc_kind: f.doc_kind, method: f.method, received_on: f.received_on,
        share_pct: f.method === "fixed" ? null : Number(f.share_pct.replace(",", ".")), keep_min: f.keep_min === "1", secret }, newKey());
      setF({ ...f, doc_no: "", doc_date: "", issuer: "", proceeding_no: "", claimant: "", recipient: "", recipient_details: "", fixed_amount: "", debt_amount: "" });
      notifySaved(() => undefined, "Документ зарегистрирован"); load();
    } catch (x) { setMsg(err(x)); }
  };
  const addDed = async () => {
    setMsg("");
    try { await api.postIdem("/api/hr/ops/deductions", { ...d, employment_id: f.employment_id, doc_date: d.doc_date || null, from_month: `${d.from_month}-01` }, newKey()); load(); }
    catch (x) { setMsg(err(x)); }
  };
  const inp = (k: string, label: string, type = "text") => <label className="f">{label}<input type={type} value={f[k]} onChange={(x) => setF({ ...f, [k]: x.target.value })} /></label>;
  return <>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {can(me, "hr_payroll") && <section className="card"><h3>Вычеты по НДФЛ</h3>
      {ded.length === 0 ? <p className="muted">Заявлений и уведомлений нет.</p> : <ul>{ded.map((x) => <li key={x.id}><b>{x.kind_label}</b> · {x.basis_label}{x.doc_no ? ` № ${x.doc_no}` : ""}
        <span className="muted"> получено {fmtDate(x.received_on)}, с {mon(x.from_month)}</span>{x.needs_recalc && <span className="badge bad">нужен перерасчёт</span>}</li>)}</ul>}
      {can(me, "hr_payroll", 2) && <div className="row hr-filters">
        <label className="f">Вычет<select value={d.kind} onChange={(x) => setD({ ...d, kind: x.target.value })}><option value="child">На детей</option><option value="property">Имущественный</option>
          <option value="social">Социальный</option><option value="other">Иной</option></select></label>
        <label className="f">Основание<select value={d.basis} onChange={(x) => setD({ ...d, basis: x.target.value })}><option value="application">Заявление сотрудника</option><option value="ifns_notice">Уведомление ИФНС</option></select></label>
        <label className="f">№<input value={d.doc_no} maxLength={64} onChange={(x) => setD({ ...d, doc_no: x.target.value })} /></label>
        <label className="f">Дата документа<input type="date" value={d.doc_date} onChange={(x) => setD({ ...d, doc_date: x.target.value })} /></label>
        <label className="f">Получено<input type="date" value={d.received_on} onChange={(x) => setD({ ...d, received_on: x.target.value })} /></label>
        <label className="f">С месяца<input type="month" value={d.from_month} onChange={(x) => setD({ ...d, from_month: x.target.value })} /></label>
        <button className="btn secondary" onClick={addDed}>Внести</button></div>}
    </section>}
    {writs && <section className="card"><h3>Исполнительные документы <span className="muted">закрытый раздел</span></h3>
      {!rows ? <Loading /> : rows.length === 0 ? <p className="muted">Документов нет.</p> : <WritTable rows={rows} onOpen={setOpen} />}
      {can(me, "hr_writs", 2) && meta && <>
        <h3>Зарегистрировать документ</h3>
        <div className="row hr-filters">
          <label className="f">Трудовые отношения<select value={f.employment_id} onChange={(x) => setF({ ...f, employment_id: x.target.value })}>
            {employments.map((m) => <option key={m.id} value={m.id}>{m.employer}{m.end_date ? ` (до ${fmtDate(m.end_date)})` : ""}</option>)}</select></label>
          <label className="f">Вид<select value={f.kind} onChange={(x) => setF({ ...f, kind: x.target.value })}>{Object.entries(meta.kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f">Поступил<select value={f.source} onChange={(x) => setF({ ...f, source: x.target.value })}>{Object.entries(meta.sources).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f">Документ<select value={f.doc_kind} onChange={(x) => setF({ ...f, doc_kind: x.target.value })}>{Object.entries(meta.doc_kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          {inp("doc_no", "№ документа")}{inp("doc_date", "Дата документа", "date")}{inp("received_on", "Дата поступления", "date")}
        </div>
        <div className="row hr-filters">
          {inp("issuer", "Кем выдан")}{inp("proceeding_no", "№ исполнительного производства")}{inp("claimant", "Взыскатель")}{inp("recipient", "Получатель")}{inp("recipient_details", "Реквизиты получателя")}
        </div>
        <div className="row hr-filters">
          <label className="f">Способ<select value={f.method} onChange={(x) => setF({ ...f, method: x.target.value })}>{Object.entries(meta.methods).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          {f.method !== "fixed" && inp("share_pct", "Доля, %")}{f.method === "fixed" && inp("fixed_amount", "Сумма в месяц, ₽")}{f.method === "debt" && inp("debt_amount", "Сумма долга, ₽")}
          {!meta.priority.includes(f.kind) && <label className="f">Прожиточный минимум<select value={f.keep_min || ""} onChange={(x) => setF({ ...f, keep_min: x.target.value })}>
            <option value="">не сохраняется</option><option value="1">сохраняется (по постановлению)</option></select></label>}
          <button className="btn primary" disabled={!f.doc_no || !f.doc_date} onClick={create}>Зарегистрировать</button>
        </div>
        <p className="muted">Реквизиты и суммы шифруются и не попадают в списки, поиск, уведомления и журнал. Без права «исполнительные документы» раздел не виден.</p>
      </>}
    </section>}
  </>;
}
