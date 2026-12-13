import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, fmtDate } from "../api";
import { useQueryParam } from "../components/Levels";
import { askPrompt } from "../components/Dialogs";
import { Empty, ErrorState, Loading } from "../components/States";
import { can, type Me } from "../types";
import { notifySaved } from "../toast";
import { MissingTerminations, SfrForm, Stage3Meta, Stage3Step, STAGE3_CRM, STAGE3_DATE, STAGE3_FILE, STAGE3_NO, type Schedule, type Sfr, type Termination } from "./HrStage3";
import { NdflForm, SheetMembers, Stage4Meta, Stage4Step, STAGE4_DATE, STAGE4_NO } from "./HrStage4";
import { Stage5Meta, Stage5Step, stage5Body, STAGE5_DATE, STAGE5_FILE, STAGE5_NO } from "./HrStage5";
import { Approvals, CaseExtraMeta, ReportDocs, ReportForm, StepExtra, STAGE2_DATE, TimesheetForm, TripForm, type Report, type Timesheet, type Trip } from "./HrTrips";

/** «Персонал», этап 1: кадровый и расчётный участок. Официальный расчёт — в ЗУП; здесь — маршрут, сроки и подтверждения.
 *  Всё, что сделано во внешней системе, подписано способом подтверждения: «в CRM», «подтверждено вручную», «подтверждено интеграцией».
 *  Больничный и сумма ведомости фильтруются на сервере — экран показывает то, что пришло. */

type Employer = { id: string; name: string };
type Step = { code: string; title: string; phase: string; need: string; hint: string; state: "done" | "current" | "todo" };
type Absence = { id: string; employee_id: string; employee: string; employer_id: string; kind: string; kind_label: string; date_from: string; date_to: string | null;
  status: string; version: number; zup_posted: boolean; zup_posted_on?: string | null; zup_doc_no?: string; zup_confirm_label?: string; case_id?: string | null; cancel_reason: string };
type Sheet = { id: string; period: string; kind: string; kind_label: string; ext_no: string; ext_date: string | null; headcount: number | null; has_amount: boolean;
  amount_visible: boolean; pay_due: string | null; review_status: string; handover_status: string; handover_to: string; handover_on: string | null;
  paid_status: string; paid_on: string | null; paid_confirm_label: string; case_id: string | null; version: number };
type Hist = { id: string; action: string; step: string; confirm: string; confirm_label: string; ext_no: string; ext_date: string | null; comment: string; actor: string; at: string; data: Record<string, unknown> };
type Link = { kind: string; target_id: string; number?: string; status?: string; signed?: boolean; link?: string };
type CaseFile = { id: string; step: string; file_name: string; size: number; uploaded_at: string; by: string };
type Balance = { days: number; as_of: string; source_label: string; recorded_by: string; comment: string } | null;
export type HrCase = { id: string; number: string; kind: string; title: string; employer_id: string; employee_id: string | null; employee: string; period: string | null;
  step: string; step_title: string; phase: string; status: string; due_on: string | null; due_set: boolean; overdue: boolean; deferred_to: string | null;
  owner_id: string | null; owner: string; watcher_ids: string[]; version: number; steps: Step[]; progress: [number, number]; template_version: number;
  absence?: Absence; sheet?: Sheet; history?: Hist[]; links?: Link[]; files?: CaseFile[]; balance?: Balance;
  trip?: Trip; report?: Report; timesheet?: Timesheet; schedule?: Schedule; termination?: Termination; sfr?: Sfr };
type Person = { id: string; name: string; sick: boolean; edit: boolean };

const PHASES = ["Заявление", "Проверка", "Приказ", "Расчёт", "Выплата", "Архив"];
const CASE_STATUS: Record<string, [string, string]> = { open: ["в работе", "info"], done: ["завершено", "ok"], cancelled: ["отменено", ""] };
const ACTION: Record<string, string> = { create: "Дело открыто", step: "Шаг закрыт", comment: "Комментарий", link: "Связь", file: "Файл", cancel: "Отменено",
  defer: "Перенесено", assign: "Назначение", done: "Маршрут пройден", reopen: "Шаг возвращён", doc: "Документ",
  members: "Состав ведомости", dup_ok: "Отмечено «не дубль»", received: "Получение подтверждено" };
const LINK_STATUS: Record<string, string> = { new: "новая", in_progress: "в работе", waiting: "ждём ответа", done: "выполнена", cancelled: "отменена", open: "в работе" };
const DOC_STATE_LABEL: Record<string, string> = { expected: "ожидается", received: "получен", ok: "проверен", issues: "замечание", dropped: "не требуется" };
const CHECK_STATE: Record<string, [string, string]> = { ok: ["выполнено", "ok"], blocked: ["блокирует", "bad"], manual: ["нужно подтверждение", "warn"], na: ["не входит в этап", ""] };
const SHEET_KINDS: [string, string][] = [["advance", "Аванс"], ["salary", "Зарплата"], ["bonus", "Премия"], ["vacation", "Отпускные"], ["sick", "Больничные"]];
const todayIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Moscow" });
const monthIso = (d = todayIso()) => d.slice(0, 7);
const err = (e: unknown) => (e as Error).message;
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, "").slice(0, 32);

/** Открыть дело: один переход по полному адресу (два отдельных изменения параметров затёрли бы друг друга). */
function useGoCase() {
  const nav = useNavigate();
  return (id: string) => nav(`/hr?tab=cases&case=${id}`);
}

function usePeople() {
  const [p, setP] = useState<Person[]>([]);
  useEffect(() => { api.get<Person[]>("/api/hr/ops/people").then(setP).catch(() => setP([])); }, []);
  return p;
}

function DueBadge({ c }: { c: HrCase }) {
  if (c.status !== "open") return <span className={`badge ${CASE_STATUS[c.status]?.[1] || ""}`}>{CASE_STATUS[c.status]?.[0] || c.status}</span>;
  if (c.deferred_to) return <span className="badge info">перенесено на {fmtDate(c.deferred_to)}</span>;
  if (!c.due_on) return <span className="badge warn" title="Настройте срок во вкладке «Справочники → Сроки»">срок не настроен</span>;
  return <span className={`badge ${c.overdue ? "bad" : c.due_on === todayIso() ? "warn" : ""}`}>{c.overdue ? "просрочено " : "до "}{fmtDate(c.due_on)}</span>;
}

/* ───────── Рабочий день */

type Workday = { today: string; counts: Record<string, number>; overdue: HrCase[]; due_today: HrCase[]; soon: HrCase[]; no_due: HrCase[]; absent_today: Absence[];
  periods: { previous: string; items: { employer_id: string; employer: string; state: string; blockers: number; close_due: string | null; items: string[] }[] } };

export function Workday({ me }: { me: Me }) {
  const [d, setD] = useState<Workday | null>(null);
  const [e, setE] = useState("");
  const goCase = useGoCase();
  const [, setTab] = useQueryParam("tab");
  useEffect(() => { api.get<Workday>("/api/hr/ops/workday").then(setD).catch((x) => setE(err(x))); }, []);
  if (!d) return e ? <ErrorState hint={e} /> : <Loading />;
  const open = (c: HrCase) => goCase(c.id);
  const list = (title: string, rows: HrCase[], empty: string) => (
    <section className="card hr-day-list">
      <h3>{title} <span className="muted">{rows.length}</span></h3>
      {rows.length === 0 ? <p className="muted">{empty}</p> : <ul>{rows.map((c) => (
        <li key={c.id}><button className="hr-name" onClick={() => open(c)}>{c.number}</button> <span>{c.title}{c.employee ? ` · ${c.employee}` : ""}</span>
          <span className="muted">шаг «{c.step_title}»</span> <DueBadge c={c} /></li>))}</ul>}
    </section>);
  const k = d.counts;
  return (
    <div className="hr-day">
      <div className="hr-kpis">
        {([["overdue", "Просрочено", "bad"], ["today", "Сегодня", "warn"], ["soon", "На 7 дней", "info"], ["no_due", "Без срока", ""], ["mine", "Мои дела", "accent"], ["absent", "Отсутствуют сегодня", ""]] as const)
          .map(([key, label, tone]) => <div key={key} className={`card hr-kpi-box ${tone}`}><b>{k[key] ?? 0}</b><span>{label}</span></div>)}
      </div>
      <Approvals />
      <MissingTerminations me={me} onOpen={goCase} />
      <div className="hr-day-grid">
        {list("Просрочено", d.overdue, "Просроченных шагов нет")}
        {list("Срок сегодня", d.due_today, "На сегодня сроков нет")}
        {list("Ближайшие 7 дней", d.soon, "Сроков на неделю нет")}
        <section className="card hr-day-list">
          <h3>Закрытие {d.periods.previous.slice(5, 7)}.{d.periods.previous.slice(0, 4)} <span className="muted">по данным CRM</span></h3>
          {d.periods.items.length === 0 ? <p className="muted">Нет работодателей в области</p> : <ul>{d.periods.items.map((p) => (
            <li key={p.employer_id}><button className="hr-name" onClick={() => setTab("close", { drop: ["e"] })}>{p.employer}</button>
              {p.state === "closed" ? <span className="badge ok">закрыт</span> : <span className={`badge ${p.blockers ? "bad" : "ok"}`}>{p.blockers ? `блокеров: ${p.blockers}` : "можно закрывать"}</span>}
              {p.close_due && <span className="muted">до {fmtDate(p.close_due)}</span>}
              {p.items.map((t) => <div key={t} className="pc-sub">{t}</div>)}</li>))}</ul>}
        </section>
        <section className="card hr-day-list">
          <h3>Отсутствуют сегодня <span className="muted">{d.absent_today.length}</span></h3>
          {d.absent_today.length === 0 ? <p className="muted">Все на месте</p> : <ul>{d.absent_today.map((a) => (
            <li key={a.id}><b>{a.employee}</b> <span className="badge">{a.kind_label}</span> <span className="muted">{fmtDate(a.date_from)} — {a.date_to ? fmtDate(a.date_to) : "открыт"}</span></li>))}</ul>}
        </section>
        {k.no_due > 0 && list("Без срока", d.no_due, "")}
      </div>
      {!can(me, "hr_cases", 2) && <p className="muted">Просмотр: шаги закрывают сотрудники с правом «Дела и процессы: правка».</p>}
    </div>);
}

/* ───────── Дела и процессы */

export function Cases({ me, employers }: { me: Me; employers: Employer[] }) {
  const [rows, setRows] = useState<HrCase[] | null>(null);
  const [status, setStatus] = useState("open");
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const [view, setView] = useState<"table" | "phases">("table");
  const [creating, setCreating] = useState<"" | "vacation" | "sick" | "sheet" | "trip" | "report" | "timesheet" | "sfr" | "ndfl">("");
  const people = usePeople();
  const [caseId, setCase] = useQueryParam("case");
  const [e, setE] = useState("");
  const [tpls, setTpls] = useState<Record<string, { title: string }>>({});
  const load = () => api.get<{ items: HrCase[]; templates: Record<string, { title: string }> }>(`/api/hr/ops/cases?status=${status}&kind=${kind}&q=${encodeURIComponent(q)}`)
    .then((r) => { setRows(r.items); setTpls(r.templates); }).catch((x) => setE(err(x)));
  useEffect(() => { load(); }, [status, kind, q]);
  const edit = can(me, "hr_cases", 2);
  if (caseId) return <CaseCard id={caseId} me={me} onBack={() => { setCase(null); load(); }} />;
  return (
    <div className="hr-cases">
      <div className="row hr-filters">
        <label className="f">Статус<select value={status} onChange={(x) => setStatus(x.target.value)}>
          <option value="open">в работе</option><option value="done">завершены</option><option value="cancelled">отменены</option><option value="all">все</option></select></label>
        <label className="f">Процесс<select value={kind} onChange={(x) => setKind(x.target.value)}><option value="">все</option>
          {Object.entries(tpls).map(([k, t]) => <option key={k} value={k}>{t.title}</option>)}</select></label>
        <label className="f">Поиск<input value={q} placeholder="номер или сотрудник" onChange={(x) => setQ(x.target.value)} /></label>
        <div className="hr-seg" role="group" aria-label="Вид">
          <button className={`btn ghost ${view === "table" ? "active" : ""}`} onClick={() => setView("table")}>Таблица</button>
          <button className={`btn ghost ${view === "phases" ? "active" : ""}`} onClick={() => setView("phases")}>По этапам</button></div>
        {edit && <div className="row add">
          <button className="btn secondary" onClick={() => setCreating("vacation")}>+ Отпуск</button>
          {can(me, "hr_sick", 2) && <button className="btn secondary" onClick={() => setCreating("sick")}>+ Больничный</button>}
          <button className="btn secondary" onClick={() => setCreating("sheet")}>+ Ведомость</button>
          <button className="btn secondary" onClick={() => setCreating("trip")}>+ Командировка</button>
          <button className="btn secondary" onClick={() => setCreating("report")}>+ Авансовый отчёт</button>
          <button className="btn secondary" onClick={() => setCreating("timesheet")}>+ Табель</button>
          <button className="btn secondary" onClick={() => setCreating("sfr")}>+ Требование СФР</button>
          {can(me, "hr_payroll", 2) && <button className="btn secondary" onClick={() => setCreating("ndfl")}>+ НДФЛ</button>}</div>}
      {creating === "trip" && <TripForm onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      {creating === "report" && <ReportForm me={me} onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      {creating === "timesheet" && <TimesheetForm employers={employers} people={people} onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      </div>
      {creating === "ndfl" && <NdflForm employers={employers} onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      {creating === "sfr" && <SfrForm employers={employers} onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      {creating === "sheet" && <SheetForm employers={employers} onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      {(creating === "vacation" || creating === "sick") && <AbsenceForm kind={creating} onDone={(c) => { setCreating(""); if (c) setCase(c.id); }} />}
      {e && <ErrorState hint={e} />}
      {!rows ? <Loading /> : rows.length === 0 ? <Empty title="Дел нет" hint={edit ? "Откройте дело кнопкой «+ Отпуск» или «+ Ведомость»." : "Дела ведут бухгалтер по зарплате, ЗГД и ФД."} />
        : view === "phases" ? (
          <div className="hr-phases">{PHASES.map((ph) => {
            const col = rows.filter((c) => c.phase === ph);
            return (
              <section key={ph} className="hr-phase"><h4>{ph} <span className="muted">{col.length}</span></h4>
                {col.map((c) => (
                  <button key={c.id} className="card hr-phase-card" onClick={() => setCase(c.id)}>
                    <b>{c.number}</b> <span className="muted">{c.title}</span>
                    <div>{c.employee || c.sheet?.kind_label}</div>
                    <div className="pc-sub">{c.step_title || "маршрут пройден"}</div><DueBadge c={c} /></button>))}
              </section>);
          })}</div>)
          : (
            <table className="pc-table nv-cards hr-table">
              <thead><tr><th>Дело</th><th>Процесс</th><th>Сотрудник / ведомость</th><th>Текущий шаг</th><th>Срок</th><th>Ответственный</th><th>Ход</th></tr></thead>
              <tbody>{rows.map((c) => (
                <tr key={c.id} className="hr-row" onClick={() => setCase(c.id)}>
                  <td className="pc-name"><button className="hr-name">{c.number}</button></td>
                  <td data-label="Процесс">{c.title}</td>
                  <td data-label="Сотрудник">{c.employee || (c.sheet ? `${c.sheet.kind_label} № ${c.sheet.ext_no}` : "—")}
                    {c.absence && <div className="pc-sub">{fmtDate(c.absence.date_from)} — {c.absence.date_to ? fmtDate(c.absence.date_to) : "открыт"}</div>}</td>
                  <td data-label="Шаг">{c.step_title || "—"}<div className="pc-sub">{c.phase}</div></td>
                  <td data-label="Срок"><DueBadge c={c} /></td>
                  <td data-label="Ответственный">{c.owner || "—"}</td>
                  <td data-label="Ход"><span className="hr-progress" aria-label={`${c.progress[0]} из ${c.progress[1]}`}>{c.steps.map((s) => <i key={s.code} className={s.state} />)}</span></td>
                </tr>))}</tbody>
            </table>)}
    </div>);
}

type EmpOpt = { id: string; full_name: string; employments: { id: string; employer: string; status: string; start_date: string }[] };

function EmploymentPick({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [rows, setRows] = useState<EmpOpt[]>([]);
  useEffect(() => { api.get<EmpOpt[]>("/api/hr/employees").then(setRows).catch(() => setRows([])); }, []);
  const opts = rows.flatMap((e) => e.employments.filter((m) => m.status !== "terminated").map((m) => ({ id: m.id, label: `${e.full_name} — ${m.employer}` })));
  return <label className="f">Сотрудник<select value={value} onChange={(x) => onChange(x.target.value)}><option value="">— выберите —</option>
    {opts.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}</select></label>;
}

function AbsenceForm({ kind, employmentId, onDone }: { kind: "vacation" | "sick"; employmentId?: string; onDone: (c: HrCase | null) => void }) {
  const [m, setM] = useState(employmentId || "");
  const [d1, setD1] = useState("");
  const [d2, setD2] = useState("");
  const [sched, setSched] = useState(true);
  const [eln, setEln] = useState("");
  const [msg, setMsg] = useState("");
  const [key] = useState(newKey);
  const [busy, setBusy] = useState(false);
  const ok = m && d1 && (kind === "sick" || d2);
  const save = async () => {
    setBusy(true); setMsg("");
    try { onDone(await api.postIdem<HrCase>("/api/hr/ops/cases/absence", { kind, employment_id: m, date_from: d1, date_to: d2 || null, by_schedule: sched, eln_no: eln }, key)); }
    catch (x) { setMsg(err(x)); } finally { setBusy(false); }
  };
  return (
    <section className="card hr-form">
      <h3>{kind === "vacation" ? "Новое дело: отпуск" : "Новое дело: больничный"}</h3>
      <div className="row hr-filters">
        {!employmentId && <EmploymentPick value={m} onChange={setM} />}
        <label className="f">{kind === "sick" ? "Дата открытия ЭЛН" : "С"}<input type="date" value={d1} onChange={(x) => setD1(x.target.value)} /></label>
        <label className="f">{kind === "sick" ? "По (если закрыт)" : "По"}<input type="date" value={d2} onChange={(x) => setD2(x.target.value)} /></label>
        {kind === "vacation" && <label className="hr-check"><input type="checkbox" checked={sched} onChange={(x) => setSched(x.target.checked)} /> по графику отпусков</label>}
        {kind === "sick" && <label className="f">Номер ЭЛН (хранится зашифрованно)<input value={eln} maxLength={64} onChange={(x) => setEln(x.target.value)} /></label>}
      </div>
      {kind === "sick" && <p className="muted">Диагноз и медицинские сведения в CRM не вносятся. Вид «Больничный» видят только бухгалтер по зарплате, ЗГД и ФД; остальным — «Отсутствие».</p>}
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      <div className="row"><button className="btn primary" disabled={!ok || busy} onClick={save}>Открыть дело</button><button className="btn ghost" onClick={() => onDone(null)}>отмена</button></div>
    </section>);
}

function SheetForm({ employers, onDone }: { employers: Employer[]; onDone: (c: HrCase | null) => void }) {
  const [f, setF] = useState({ employer_id: employers[0]?.id || "", period: monthIso(), kind: "salary", ext_no: "", ext_date: todayIso(), headcount: "", amount: "" });
  const [msg, setMsg] = useState("");
  const [key] = useState(newKey);
  const set = (k: keyof typeof f) => (x: { target: { value: string } }) => setF({ ...f, [k]: x.target.value });
  const save = async () => {
    try {
      onDone(await api.postIdem<HrCase>("/api/hr/ops/cases/sheet", { ...f, period: `${f.period}-01`, headcount: f.headcount ? Number(f.headcount) : null,
        amount: f.amount ? Number(f.amount.replace(",", ".").replace(/\s/g, "")) : null }, key));
    } catch (x) { setMsg(err(x)); }
  };
  return (
    <section className="card hr-form">
      <h3>Регистрация ведомости из ЗУП</h3>
      <div className="row hr-filters">
        <label className="f">Работодатель<select value={f.employer_id} onChange={set("employer_id")}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
        <label className="f">Месяц<input type="month" value={f.period} onChange={set("period")} /></label>
        <label className="f">Вид<select value={f.kind} onChange={set("kind")}>{SHEET_KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">№ в ЗУП<input value={f.ext_no} maxLength={64} onChange={set("ext_no")} /></label>
        <label className="f">Дата<input type="date" value={f.ext_date} onChange={set("ext_date")} /></label>
        <label className="f">Сотрудников<input inputMode="numeric" value={f.headcount} onChange={set("headcount")} /></label>
        <label className="f">Сумма, ₽ (видна с правом «Оплата труда»)<input inputMode="decimal" value={f.amount} onChange={set("amount")} /></label>
      </div>
      <p className="muted">Ведомость рассчитана в ЗУП — CRM её не пересчитывает. Срок выплаты подставляется из настройки «Дни выплаты», если она внесена.</p>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      <div className="row"><button className="btn primary" disabled={!f.ext_no.trim() || !f.ext_date} onClick={save}>Зарегистрировать</button><button className="btn ghost" onClick={() => onDone(null)}>отмена</button></div>
    </section>);
}

/* ───────── Карточка дела */

function CaseCard({ id, me, onBack }: { id: string; me: Me; onBack: () => void }) {
  const [c, setC] = useState<HrCase | null>(null);
  const [msg, setMsg] = useState("");
  const [f, setF] = useState({ ext_no: "", ext_date: todayIso(), comment: "", result: "", handover_to: "", eln_no: "" });
  const [file, setFile] = useState<File | null>(null);
  const [amount, setAmount] = useState<string | null>(null);
  const [extra, setExtra] = useState<Record<string, string>>({});
  const people = usePeople();
  const load = () => api.get<HrCase>(`/api/hr/ops/cases/${id}`).then(setC).catch((x) => setMsg(err(x)));
  useEffect(() => { load(); }, [id]);
  if (!c) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const sick = c.kind === "sick";
  const edit = can(me, "hr_cases", 2) && (!sick || can(me, "hr_sick", 2));
  const cur = c.steps.find((s) => s.state === "current");
  const run = async (p: Promise<HrCase | { case: HrCase }>, ok = "Сохранено") => {
    setMsg("");
    try { const r = await p; setC("case" in r ? r.case : r); notifySaved(() => undefined, ok); setF({ ...f, ext_no: "", comment: "", result: "", eln_no: "" }); setExtra({}); }
    catch (x) { setMsg(err(x)); load(); }
  };
  const done = (more: Record<string, unknown> = {}) => cur && run(api.postIdem<HrCase>(`/api/hr/ops/cases/${c.id}/steps/${cur.code}`,
    { version: c.version, ext_no: f.ext_no, ext_date: f.ext_date || null, comment: f.comment, handover_to: f.handover_to || null, eln_no: f.eln_no,
      result: extra.result || f.result || null, sender_id: extra.sender_id || null, option: extra.option || null,
      days: extra.days?.trim() ? Number(extra.days.replace(",", ".")) : null,
      amount: extra.amount?.trim() ? Number(extra.amount.replace(",", ".").replace(/\s/g, "")) : null, ...stage5Body(cur.need, extra), ...more }, newKey()), "Шаг закрыт");
  const upload = async () => {
    if (!file || !cur) return;
    try { setC(await api.upload<HrCase>(`/api/hr/ops/cases/${c.id}/files`, file, { step: cur.code })); setFile(null); } catch (x) { setMsg(err(x)); }
  };
  const cancel = async () => {
    const why = await askPrompt("Отменить дело? Оно останется в истории с отметкой. Причина:", "", { title: "Отмена дела", required: true });
    if (why) run(api.post<HrCase>(`/api/hr/ops/cases/${c.id}/cancel`, { version: c.version, reason: why }), "Дело отменено");
  };
  const defer = async () => {
    const to = await askPrompt("Перенести на дату (ГГГГ-ММ-ДД) в следующем периоде:", "", { title: "Перенос дела", required: true });
    if (!to) return;
    const why = await askPrompt("Причина переноса:", "", { title: "Перенос дела", required: true });
    if (why) run(api.post<HrCase>(`/api/hr/ops/cases/${c.id}/defer`, { version: c.version, to, reason: why }), "Перенесено");
  };
  const allowed = people.filter((p) => !sick || p.sick);
  const curFiles = (c.files || []).filter((x) => x.step === cur?.code);
  const order = (c.links || []).find((l) => l.kind === "office_doc");
  return (
    <div className="hr-case">
      <div className="row"><button className="btn ghost" onClick={onBack}>← к делам</button></div>
      <div className="page-head"><h2>{c.number} · {c.title}</h2><DueBadge c={c} /><span className="muted">шаблон v{c.template_version}</span></div>
      <div className="hr-case-grid">
        <div>
          <section className="card">
            <div className="hr-case-meta">
              {c.employee && <div><span className="muted">Сотрудник</span><b>{c.employee}</b></div>}
              {c.absence && <div><span className="muted">{c.absence.kind_label}</span><b>{fmtDate(c.absence.date_from)} — {c.absence.date_to ? fmtDate(c.absence.date_to) : "открыт"}</b></div>}
              {c.absence && <div><span className="muted">В ЗУП</span>{c.absence.zup_posted ? <b>проведено {c.absence.zup_doc_no} от {fmtDate(c.absence.zup_posted_on || "")} · {c.absence.zup_confirm_label}</b> : <b className="hr-warn">не проведено</b>}</div>}
              {c.sheet && <div><span className="muted">Ведомость</span><b>{c.sheet.kind_label} № {c.sheet.ext_no} от {fmtDate(c.sheet.ext_date || "")} · {c.sheet.headcount ?? "—"} чел.</b></div>}
              {c.sheet && <div><span className="muted">Сумма</span>{!c.sheet.has_amount ? <b>не внесена</b> : !c.sheet.amount_visible ? <b>скрыта (нет права «Оплата труда»)</b>
                : amount ? <b>{Number(amount).toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽</b>
                  : <button className="btn ghost" onClick={() => api.get<{ amount: string }>(`/api/hr/ops/sheets/${c.sheet!.id}/amount`).then((r) => setAmount(r.amount)).catch((x) => setMsg(err(x)))}>показать (запишется в журнал)</button>}</div>}
              {c.sheet && <div><span className="muted">Статусы</span><span className={`badge ${c.sheet.review_status === "ok" ? "ok" : c.sheet.review_status === "issues" ? "bad" : ""}`}>проверка: {c.sheet.review_status === "ok" ? "без замечаний" : c.sheet.review_status === "issues" ? "замечания" : "ожидает"}</span>
                <span className={`badge ${c.sheet.handover_status === "done" ? "ok" : ""}`}>передача: {c.sheet.handover_status === "done" ? `${c.sheet.handover_to}, ${fmtDate(c.sheet.handover_on || "")}` : "ожидает"}</span>
                <span className={`badge ${c.sheet.paid_status === "confirmed" ? "ok" : ""}`}>выплата: {c.sheet.paid_status === "confirmed" ? `${fmtDate(c.sheet.paid_on || "")} · ${c.sheet.paid_confirm_label}` : "ожидает"}</span></div>}
              {c.balance !== undefined && c.kind === "vacation" && <div><span className="muted">Остаток отпуска</span>{c.balance ? <b>{c.balance.days} дн. на {fmtDate(c.balance.as_of)} · {c.balance.source_label}</b> : <b className="hr-warn">не внесён</b>}</div>}
              <CaseExtraMeta c={c} />
              <Stage3Meta c={c} />
              <Stage4Meta c={c} />
              <Stage5Meta c={c} />
              <div><span className="muted">Ответственный</span><b>{c.owner || "—"}</b></div>
            </div>
          </section>
          <section className="card">
            <h3>Маршрут</h3>
            <ol className="hr-route">{c.steps.map((s) => (
              <li key={s.code} className={s.state}><span className="hr-dot" aria-hidden /> <b>{s.title}</b> <span className="muted">{s.phase}</span>
                {s.state === "done" && <span className="badge ok">выполнено</span>}{s.state === "current" && <span className="badge info">текущий</span>}</li>))}</ol>
          </section>
          {c.report && <ReportDocs c={c} me={me} onChange={(x) => setC(x)} />}
          {c.sheet && <SheetMembers c={c} me={me} onChange={(x) => setC(x)} />}
          {cur && c.status === "open" && edit && (
            <section className="card hr-form">
              <h3>Шаг: {cur.title}</h3>
              <p className="muted">{cur.hint}</p>
              {cur.need === "order" && <div className="row">
                {order ? <span>Приказ {order.number || "(черновик)"} — <span className={`badge ${order.signed ? "ok" : "warn"}`}>{order.signed ? "подписан" : order.status}</span> <a href={order.link}>открыть в Канцелярии</a></span>
                  : <button className="btn secondary" onClick={() => run(api.post<{ case: HrCase }>(`/api/hr/ops/cases/${c.id}/order`), "Черновик приказа создан в Канцелярии")}>Создать черновик приказа в Канцелярии</button>}</div>}
              {cur.need === "review" && <div className="row hr-filters">
                <label className="f">Результат<select value={f.result} onChange={(x) => setF({ ...f, result: x.target.value })}><option value="">— выберите —</option>
                  <option value="ok">без замечаний</option><option value="issues">есть замечания</option></select></label></div>}
              {cur.need === "handover" && <div className="row hr-filters">
                <label className="f">Кому передана<select value={f.handover_to} onChange={(x) => setF({ ...f, handover_to: x.target.value })}><option value="">— выберите —</option>
                  {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label></div>}
              <StepExtra c={c} me={me} need={cur.need} extra={extra} setExtra={setExtra} people={people} />
              <Stage3Step c={c} me={me} need={cur.need} extra={extra} setExtra={setExtra} onChange={setC} />
              <Stage4Step me={me} need={cur.need} extra={extra} setExtra={setExtra} />
              <Stage5Step c={c} me={me} need={cur.need} extra={extra} setExtra={setExtra} />
              {(["ext", "ext_or_file", "date", "close", "handover"].includes(cur.need) || cur.need in STAGE3_DATE || cur.need in STAGE4_DATE || cur.need in STAGE5_DATE || (cur.need in STAGE2_DATE && !(cur.need === "approve" && c.trip?.can_approve))) && <div className="row hr-filters">
                {(["ext", "ext_or_file"].includes(cur.need) || cur.need in STAGE3_NO || cur.need in STAGE4_NO || cur.need in STAGE5_NO || (cur.need === "approve" && !c.trip?.can_approve)) && <label className="f">{cur.need === "approve" ? "№ служебной записки" : STAGE3_NO[cur.need] || STAGE4_NO[cur.need] || STAGE5_NO[cur.need] || "Номер во внешней системе"}<input value={f.ext_no} maxLength={64} onChange={(x) => setF({ ...f, ext_no: x.target.value })} /></label>}
                <label className="f">{cur.need === "close" ? "Последний день нетрудоспособности" : STAGE2_DATE[cur.need] || STAGE3_DATE[cur.need] || STAGE4_DATE[cur.need] || STAGE5_DATE[cur.need] || "Дата"}<input type="date" value={f.ext_date} onChange={(x) => setF({ ...f, ext_date: x.target.value })} /></label>
                {cur.code === "open" && sick && <label className="f">Номер ЭЛН (если не внесён)<input value={f.eln_no} maxLength={64} onChange={(x) => setF({ ...f, eln_no: x.target.value })} /></label>}
              </div>}
              {(cur.need === "ext_or_file" || cur.need === "file" || STAGE3_FILE.includes(cur.need) || STAGE5_FILE.includes(cur.need) || (cur.need === "approve" && !c.trip?.can_approve)) && <div className="row hr-filters">
                <label className="f">{cur.need === "file" ? "Файл табеля" : STAGE3_FILE.includes(cur.need) ? "Файл ответа" : STAGE5_FILE.includes(cur.need) ? (cur.need === "ct_archive" ? "Скан подписанного документа" : "Заключение юриста (файл)") : "или файл"}<input type="file" onChange={(x) => setFile(x.target.files?.[0] || null)} /></label>
                <button className="btn ghost" disabled={!file} onClick={upload}>Приложить</button>
                {curFiles.map((x) => <a key={x.id} href={`/api/hr/ops/files/${x.id}`} target="_blank" rel="noreferrer">{x.file_name}</a>)}</div>}
              <label className="f hr-wide">Комментарий<textarea rows={2} value={f.comment} onChange={(x) => setF({ ...f, comment: x.target.value })} /></label>
              {msg && <div className="alert bad" role="alert">{msg}</div>}
              <div className="row">
                <button className="btn primary" onClick={() => done()}>{cur.need === "review" && f.result === "issues" ? "Записать замечания" : "Закрыть шаг"}</button>
                <span className="muted">{cur.need === "order" || cur.need === "balance" || cur.need === "review" || cur.need === "handover" || ["docs", "docs_check", "ts_review", "ct_terms", "ct_approve", "ct_archive", ...STAGE3_CRM].includes(cur.need) || (cur.need === "approve" && c.trip?.can_approve) ? "проверка — по данным CRM" : "внешнее действие — подтверждается вручную"}</span>
              </div>
            </section>)}
          {msg && !(cur && edit) && <div className="alert bad" role="alert">{msg}</div>}
        </div>
        <aside>
          {c.status === "open" && edit && <section className="card hr-side">
            <h3>Действия</h3>
            <label className="f">Ответственный<select value={c.owner_id || ""} onChange={(x) => run(api.post<HrCase>(`/api/hr/ops/cases/${c.id}/assign`, { version: c.version, owner_id: x.target.value }), "Назначено")}>
              {allowed.filter((p) => p.edit).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
            <label className="f">Поручить задачей<select value="" onChange={(x) => x.target.value && run(api.post<{ case: HrCase }>(`/api/hr/ops/cases/${c.id}/task`, { assignee_id: x.target.value }), "Задача поставлена")}>
              <option value="">— исполнитель —</option>{allowed.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
            <div className="row"><button className="btn ghost" onClick={defer}>Перенести на следующий период</button><button className="btn ghost" onClick={cancel}>Отменить дело</button></div>
          </section>}
          {(c.links || []).length > 0 && <section className="card hr-side"><h3>Связано</h3><ul>{c.links!.map((l) => (
            <li key={l.target_id}>{l.kind === "office_doc" ? "Приказ" : l.kind === "work_task" ? "Задача" : l.kind} {l.number || ""} <span className="muted">{l.signed ? "подписан" : l.status === "draft" ? "черновик" : LINK_STATUS[l.status || ""] || l.status}</span> {l.link && <a href={l.link}>открыть</a>}</li>))}</ul></section>}
          <section className="card hr-side"><h3>История</h3>
            <ul className="hr-hist">{(c.history || []).slice().reverse().map((h) => (
              <li key={h.id}><b>{ACTION[h.action] || h.action}</b>{h.step && <> · {c.steps.find((s) => s.code === h.step)?.title || h.step}</>}
                {h.action === "doc" && h.data?.title ? <> · {String(h.data.title)} → {DOC_STATE_LABEL[String(h.data.state)] || String(h.data.state)}</> : null}
                {h.confirm_label && <span className={`badge ${h.confirm === "crm" ? "info" : h.confirm === "integration" ? "ok" : "warn"}`}>{h.confirm_label}</span>}
                <div className="pc-sub">{h.actor} · {new Date(h.at).toLocaleString("ru-RU")}{h.ext_no ? ` · № ${h.ext_no}` : ""}{h.ext_date ? ` от ${fmtDate(h.ext_date)}` : ""}</div>
                {h.comment && <div>{h.comment}</div>}</li>))}</ul></section>
        </aside>
      </div>
    </div>);
}

/* ───────── Календарь */

type CalEvent = { date: string; type: string; title: string; employee?: string; case_id?: string | null; overdue: boolean; blockers?: number };
type Cal = { month: string; events: CalEvent[]; absences: Absence[]; no_due: { case_id: string; title: string; employee: string }[]; workdays: string[] };

export function Calendar() {
  const [m, setM] = useState(monthIso());
  const [d, setD] = useState<Cal | null>(null);
  const [mode, setMode] = useState<"month" | "list">("month");
  const goCase = useGoCase();
  const [, setTab] = useQueryParam("tab");
  const [e, setE] = useState("");
  useEffect(() => { setD(null); api.get<Cal>(`/api/hr/ops/calendar?month=${m}`).then(setD).catch((x) => setE(err(x))); }, [m]);
  const shift = (n: number) => { const [y, mm] = m.split("-").map(Number); const dt = new Date(y, mm - 1 + n, 1); setM(`${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`); };
  const days = useMemo(() => {
    const [y, mm] = m.split("-").map(Number);
    const first = new Date(y, mm - 1, 1);
    const lead = (first.getDay() + 6) % 7;
    const n = new Date(y, mm, 0).getDate();
    return [...Array(lead).fill(null), ...Array.from({ length: n }, (_, i) => `${m}-${String(i + 1).padStart(2, "0")}`)];
  }, [m]);
  const open = (ev: CalEvent) => { if (ev.type === "close") setTab("close"); else if (ev.case_id) goCase(ev.case_id); };
  const absOn = (day: string) => (d?.absences || []).filter((a) => a.date_from <= day && (!a.date_to || a.date_to >= day));
  return (
    <div className="hr-cal">
      <div className="row hr-filters">
        <button className="btn ghost" onClick={() => shift(-1)} aria-label="Предыдущий месяц">←</button>
        <b className="hr-cal-title">{new Date(`${m}-01T00:00:00`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}</b>
        <button className="btn ghost" onClick={() => shift(1)} aria-label="Следующий месяц">→</button>
        <div className="hr-seg"><button className={`btn ghost ${mode === "month" ? "active" : ""}`} onClick={() => setMode("month")}>Месяц</button>
          <button className={`btn ghost ${mode === "list" ? "active" : ""}`} onClick={() => setMode("list")}>Список</button></div>
        <span className="muted">Сроки — по настройкам «Справочники → Сроки»; без настройки срок не выдумывается</span>
      </div>
      {e && <ErrorState hint={e} />}
      {!d ? <Loading /> : mode === "month" ? (
        <div className="hr-cal-grid" role="grid">
          {["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map((w) => <div key={w} className="hr-cal-wd">{w}</div>)}
          {days.map((day, i) => day ? (
            <div key={day} className={`hr-cal-day ${d.workdays.includes(day) ? "" : "off"} ${day === todayIso() ? "today" : ""}`}>
              <span className="hr-cal-n">{Number(day.slice(8))}</span>
              {d.events.filter((x) => x.date === day).map((x, j) => (
                <button key={j} className={`hr-cal-ev ${x.type} ${x.overdue ? "late" : ""}`} onClick={() => open(x)} title={x.employee || ""}>{x.title}</button>))}
              {absOn(day).length > 0 && <span className="pc-sub">отсутствуют: {absOn(day).length}</span>}
            </div>) : <div key={`x${i}`} className="hr-cal-day empty" />)}
        </div>) : (
        <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Дата</th><th>Что</th><th>Сотрудник</th><th /></tr></thead>
          <tbody>{d.events.length === 0 ? <tr><td colSpan={4} className="muted">Сроков в месяце нет</td></tr> : d.events.map((x, j) => (
            <tr key={j} className="hr-row" onClick={() => open(x)}><td data-label="Дата">{fmtDate(x.date)}</td><td>{x.title}</td><td data-label="Сотрудник">{x.employee || "—"}</td>
              <td>{x.overdue && <span className="badge bad">просрочено</span>}</td></tr>))}</tbody>
        </table>)}
      {d && <div className="hr-cal-foot">
        <section className="card"><h3>Отсутствия месяца <span className="muted">{d.absences.length}</span></h3>
          {d.absences.length === 0 ? <p className="muted">Нет</p> : <ul>{d.absences.map((a) => <li key={a.id}><b>{a.employee}</b> <span className="badge">{a.kind_label}</span> {fmtDate(a.date_from)} — {a.date_to ? fmtDate(a.date_to) : "открыт"}
            {!a.zup_posted && (a.kind === "vacation" || a.kind === "sick" || a.kind === "absence") && <span className="badge warn">не проведено в ЗУП</span>}</li>)}</ul>}</section>
        {d.no_due.length > 0 && <section className="card"><h3>Без срока <span className="muted">{d.no_due.length}</span></h3><ul>{d.no_due.map((x) => (
          <li key={x.case_id}><button className="hr-name" onClick={() => goCase(x.case_id)}>{x.title}</button> <span className="muted">{x.employee}</span></li>))}</ul></section>}
      </div>}
    </div>);
}

/* ───────── Закрытие месяца */

type Check = { code: string; title: string; source: string; state: string; items: { text: string; case_id?: string; warn?: boolean }[]; available?: boolean;
  confirmed?: { by: string; at: string; ext_no: string; ext_date: string | null; comment: string } };
type Period = { employer_id: string; month: string; state: string; version: number; closed_at: string | null; closed_by: string; close_due: string | null;
  checks: Check[]; can_close: boolean; blockers: number; history: { action: string; check: string; by: string; at: string; comment: string }[]; note: string };

export function Close({ me, employers }: { me: Me; employers: Employer[] }) {
  const [emp, setEmp] = useQueryParam("emp");
  const [mq, setMq] = useQueryParam("m");
  const employer = emp && employers.some((x) => x.id === emp) ? emp : employers[0]?.id || "";
  const prev = (() => { const t = new Date(); const d = new Date(t.getFullYear(), t.getMonth() - 1, 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; })();
  const month = mq || prev;
  const [p, setP] = useState<Period | null>(null);
  const [msg, setMsg] = useState("");
  const goCase = useGoCase();
  const load = () => { setP(null); api.get<Period>(`/api/hr/ops/periods/${employer}/${month}`).then(setP).catch((x) => setMsg(err(x))); };
  useEffect(() => { if (employer) load(); }, [employer, month]);
  const act = async (url: string, body: unknown, ok: string) => { setMsg(""); try { setP(await api.postIdem<Period>(url, body, newKey())); notifySaved(() => undefined, ok); } catch (x) { setMsg(err(x)); } };
  const base = `/api/hr/ops/periods/${employer}/${month}`;
  const confirmCheck = async (code: string) => {
    const no = await askPrompt("Номер или ссылка на подтверждение во внешней системе (необязательно):", "", { title: "Ручное подтверждение" });
    if (no === null) return;
    act(`${base}/confirm`, { check: code, ext_no: no, ext_date: todayIso() }, "Подтверждено вручную");
  };
  const revoke = async (code: string) => {
    const why = await askPrompt("Причина отзыва подтверждения:", "", { title: "Отзыв подтверждения", required: true });
    if (why) act(`${base}/confirm`, { check: code, revoke: true, comment: why }, "Подтверждение отозвано");
  };
  const reopen = async () => {
    const why = await askPrompt("Причина повторного открытия месяца:", "", { title: "Повторное открытие", required: true });
    if (why) act(`${base}/reopen`, { version: p?.version, reason: why }, "Месяц открыт повторно");
  };
  const canClose = can(me, "hr_period_close", 2);
  return (
    <div className="hr-close">
      <div className="row hr-filters">
        <label className="f">Работодатель<select value={employer} onChange={(x) => setEmp(x.target.value)}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
        <label className="f">Месяц<input type="month" value={month} onChange={(x) => setMq(x.target.value)} /></label>
        {p && <span className={`badge ${p.state === "closed" ? "ok" : p.can_close ? "info" : "warn"}`}>{p.state === "closed" ? `закрыт ${p.closed_by}` : p.can_close ? "можно закрывать" : `блокеров: ${p.blockers}`}</span>}
        {p?.close_due && <span className="muted">срок закрытия — {fmtDate(p.close_due)}</span>}
      </div>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      {!p ? <Loading /> : <>
        <p className="muted">{p.note}</p>
        <ol className="hr-checks">{p.checks.map((x, i) => {
          const [t, tone] = CHECK_STATE[x.state] || [x.state, ""];
          return (
            <li key={x.code} className={`card ${x.state}`}>
              <div className="row hr-check-head"><b>{i + 1}. {x.title}</b><span className={`badge ${tone}`}>{t}</span>
                <span className="muted">{x.source === "crm" ? "по данным CRM" : x.source === "manual" ? "подтверждается вручную" : ""}</span>
                {x.source === "manual" && p.state !== "closed" && canClose && (x.confirmed
                  ? <button className="btn ghost" onClick={() => revoke(x.code)}>Отозвать</button>
                  : <button className="btn secondary" disabled={!x.available} title={x.available ? "" : "Сначала — проверки выше"} onClick={() => confirmCheck(x.code)}>Подтвердить вручную</button>)}
              </div>
              {x.confirmed && <div className="pc-sub">подтверждено вручную: {x.confirmed.by}, {new Date(x.confirmed.at).toLocaleString("ru-RU")}{x.confirmed.ext_no ? ` · ${x.confirmed.ext_no}` : ""}</div>}
              {x.items.length > 0 && <ul>{x.items.map((it, j) => <li key={j} className={it.warn ? "hr-warn" : ""}>{it.warn && "ⓘ "}{it.case_id ? <button className="hr-name" onClick={() => goCase(it.case_id!)}>{it.text}</button> : it.text}</li>)}</ul>}
            </li>);
        })}</ol>
        <div className="row">
          {p.state !== "closed" && canClose && <button className="btn primary" disabled={!p.can_close} onClick={() => act(`${base}/close`, { version: p.version }, "Месяц закрыт")}>Закрыть месяц</button>}
          {p.state === "closed" && can(me, "hr_period_reopen", 2) && <button className="btn secondary" onClick={reopen}>Открыть повторно</button>}
          {p.state !== "closed" && !p.can_close && <span className="muted">Кнопка станет доступна, когда все проверки выполнены. Блокировка действует и на сервере.</span>}
        </div>
        {p.history.length > 0 && <section className="card"><h3>История периода</h3><ul className="hr-hist">{p.history.map((h, i) => (
          <li key={i}><b>{({ close: "Закрыт", reopen: "Открыт повторно", confirm: "Подтверждено вручную", revoke: "Подтверждение отозвано" } as Record<string, string>)[h.action] || h.action}</b>
            {h.check && ` · ${h.check === "timesheet" ? "табели" : "НДФЛ и взносы"}`} <span className="muted">{h.by} · {new Date(h.at).toLocaleString("ru-RU")}</span>{h.comment && <div>{h.comment}</div>}</li>))}</ul></section>}
      </>}
    </div>);
}

/* ───────── Сроки (версии настроек) */

type SettingRow = { id: string; employer_id: string | null; key: string; title: string; value: Record<string, number>; valid_from: string; valid_to: string | null; source: string; checked_on: string | null; by: string };

export function Terms({ me, employers }: { me: Me; employers: Employer[] }) {
  const [d, setD] = useState<{ keys: { key: string; title: string; fields: Record<string, string>; types?: Record<string, string> }[]; items: SettingRow[] } | null>(null);
  const [f, setF] = useState<{ key: string; employer_id: string; valid_from: string; source: string; checked_on: string; value: Record<string, string> }>({ key: "", employer_id: "", valid_from: todayIso(), source: "", checked_on: todayIso(), value: {} });
  const [msg, setMsg] = useState("");
  const people = usePeople();
  const userName = (v: unknown) => people.find((p) => p.id === v)?.name || (v ? "пользователь" : "не указан");
  const load = () => api.get<typeof d>("/api/hr/ops/settings").then(setD).catch((x) => setMsg(err(x)));
  useEffect(() => { load(); }, []);
  if (!d) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const edit = can(me, "hr_period_close", 2);
  const k = d.keys.find((x) => x.key === f.key);
  const name = (id: string | null) => (id ? employers.find((e) => e.id === id)?.name || "—" : "все работодатели");
  const save = async () => {
    setMsg("");
    try { await api.post("/api/hr/ops/settings", { ...f, employer_id: f.employer_id || null, checked_on: f.checked_on || null }); notifySaved(() => undefined, "Версия настройки сохранена"); setF({ ...f, key: "", value: {} }); load(); }
    catch (x) { setMsg(err(x)); }
  };
  return (
    <div className="hr-terms">
      <p className="muted">Сроки не зашиты в код: каждая настройка — версия с датой начала, источником и датой проверки. Новая версия закрывает прежнюю; прошлые периоды считаются по своей версии. Без настройки CRM пишет «срок не настроен».</p>
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Настройка</th><th>Работодатель</th><th>Значение</th><th>Действует</th><th>Источник</th><th>Проверено</th></tr></thead>
        <tbody>{d.keys.map((key) => {
          const rows = d.items.filter((x) => x.key === key.key);
          return rows.length === 0 ? <tr key={key.key}><td>{key.title}</td><td colSpan={5}><span className="badge warn">не настроено</span></td></tr>
            : rows.map((r, i) => (
              <tr key={r.id} className={r.valid_to ? "hr-old" : ""}><td>{i === 0 ? key.title : ""}</td><td data-label="Работодатель">{name(r.employer_id)}</td>
                <td data-label="Значение">{Object.entries(r.value).map(([fk, v]) => `${key.fields[fk] || fk}: ${key.types?.[fk] === "user" ? userName(v) : v}`).join(", ")}</td>
                <td data-label="Действует">с {fmtDate(r.valid_from)}{r.valid_to ? ` по ${fmtDate(r.valid_to)}` : ""}</td><td data-label="Источник">{r.source}</td>
                <td data-label="Проверено">{r.checked_on ? fmtDate(r.checked_on) : "—"} <span className="muted">{r.by}</span></td></tr>));
        })}</tbody>
      </table>
      {edit && <section className="card hr-form">
        <h3>Новая версия настройки</h3>
        <div className="row hr-filters">
          <label className="f">Настройка<select value={f.key} onChange={(x) => setF({ ...f, key: x.target.value, value: {} })}><option value="">— выберите —</option>
            {d.keys.map((x) => <option key={x.key} value={x.key}>{x.title}</option>)}</select></label>
          <label className="f">Работодатель<select value={f.employer_id} onChange={(x) => setF({ ...f, employer_id: x.target.value })}><option value="">все работодатели</option>
            {employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
          {k && Object.entries(k.fields).map(([fk, label]) => k.types?.[fk] === "user"
            ? <label key={fk} className="f">{label}<select value={f.value[fk] || ""} onChange={(x) => setF({ ...f, value: { ...f.value, [fk]: x.target.value } })}><option value="">— не указан —</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
            : <label key={fk} className="f">{label}<input inputMode="numeric" value={f.value[fk] || ""} onChange={(x) => setF({ ...f, value: { ...f.value, [fk]: x.target.value } })} /></label>)}
          <label className="f">Действует с<input type="date" value={f.valid_from} onChange={(x) => setF({ ...f, valid_from: x.target.value })} /></label>
          <label className="f">Проверено<input type="date" value={f.checked_on} onChange={(x) => setF({ ...f, checked_on: x.target.value })} /></label>
        </div>
        <label className="f hr-wide">Источник (статья, локальный акт, решение)<input value={f.source} onChange={(x) => setF({ ...f, source: x.target.value })} /></label>
        {msg && <div className="alert bad" role="alert">{msg}</div>}
        <div className="row"><button className="btn primary" disabled={!k || !f.source.trim()} onClick={save}>Сохранить версию</button></div>
      </section>}
    </div>);
}

/* ───────── Карточка сотрудника: «Обзор» и «Отсутствия» */

type Overview = { absences: Absence[]; now: Absence | null; balances: { employment_id: string; employer_id: string; balance: Balance }[]; cases: HrCase[]; can_cases: boolean };
type EmpLite = { id: string; full_name: string; personnel_no: string; current: { employer: string; assignment: { department: string; position: string } } | null;
  employments: { id: string; employer: string; status: string }[] };

function useOverview(id: string) {
  const [d, setD] = useState<Overview | null>(null);
  const [e, setE] = useState("");
  const load = () => api.get<Overview>(`/api/hr/ops/employees/${id}/overview`).then(setD).catch((x) => setE(err(x)));
  useEffect(() => { load(); }, [id]);
  return { d, e, load };
}

export function EmployeeOverview({ e, me, onOpenCase }: { e: EmpLite; me: Me; onOpenCase: (id: string) => void }) {
  const { d, e: er } = useOverview(e.id);
  if (!d) return er ? <ErrorState hint={er} /> : <Loading />;
  const cur = e.current;
  const upcoming = d.absences.filter((a) => a.date_from > todayIso()).slice(0, 3);
  return (
    <div className="hr-ov">
      <div className="hr-ov-grid">
        <section className="card"><h3>Сейчас</h3>
          <div className="hr-case-meta">
            <div><span className="muted">Работодатель</span><b>{cur?.employer || "—"}</b></div>
            <div><span className="muted">Должность</span><b>{cur?.assignment.position || "—"}</b></div>
            <div><span className="muted">Подразделение</span><b>{cur?.assignment.department || "—"}</b></div>
            <div><span className="muted">Статус дня</span>{d.now ? <b>{d.now.kind_label} до {d.now.date_to ? fmtDate(d.now.date_to) : "закрытия"}</b> : <b>на работе</b>}</div>
          </div></section>
        <section className="card"><h3>Остаток отпуска</h3>
          {d.balances.map((b) => <div key={b.employment_id}>{b.balance ? <><b>{b.balance.days} дн.</b> <span className="muted">на {fmtDate(b.balance.as_of)} · {b.balance.source_label} · {b.balance.recorded_by}</span></>
            : <span className="muted">не внесён — внесите из ЗУП во вкладке «Отсутствия»</span>}</div>)}</section>
        <section className="card"><h3>Ближайшие отсутствия</h3>
          {upcoming.length === 0 ? <p className="muted">Не запланированы</p> : <ul>{upcoming.map((a) => <li key={a.id}><span className="badge">{a.kind_label}</span> {fmtDate(a.date_from)} — {a.date_to ? fmtDate(a.date_to) : "открыт"}</li>)}</ul>}</section>
        {d.can_cases && <section className="card"><h3>Открытые дела</h3>
          {d.cases.filter((c) => c.status === "open").length === 0 ? <p className="muted">Нет</p> : <ul>{d.cases.filter((c) => c.status === "open").map((c) => (
            <li key={c.id}><button className="hr-name" onClick={() => onOpenCase(c.id)}>{c.number}</button> {c.title} · {c.step_title} <DueBadge c={c} /></li>))}</ul>}</section>}
      </div>
      {!can(me, "hr_cases") && <p className="muted">Дела и процессы видят бухгалтер по зарплате, ЗГД и ФД.</p>}
    </div>);
}

export function EmployeeAbsences({ e, me, onOpenCase }: { e: EmpLite; me: Me; onOpenCase: (id: string) => void }) {
  const { d, e: er, load } = useOverview(e.id);
  const [all, setAll] = useState<Absence[] | null>(null);
  const [creating, setCreating] = useState<"" | "vacation" | "sick">("");
  const [bal, setBal] = useState({ employment_id: "", days: "", as_of: todayIso() });
  const [msg, setMsg] = useState("");
  const loadAll = () => api.get<Absence[]>(`/api/hr/ops/absences?employee_id=${e.id}`).then(setAll).catch((x) => setMsg(err(x)));
  useEffect(() => { loadAll(); }, [e.id]);
  const live = e.employments.filter((m) => m.status !== "terminated");
  const edit = can(me, "hr_cases", 2);
  const saveBal = async () => {
    setMsg("");
    try { await api.post(`/api/hr/ops/employees/${e.id}/vacation-balance`, { ...bal, employment_id: bal.employment_id || live[0]?.id, days: Number(bal.days.replace(",", ".")) }); setBal({ ...bal, days: "" }); load(); notifySaved(() => undefined, "Остаток внесён"); }
    catch (x) { setMsg(err(x)); }
  };
  return (
    <div className="hr-abs">
      {edit && live.length > 0 && <div className="row hr-filters">
        <button className="btn secondary" onClick={() => setCreating("vacation")}>+ Отпуск</button>
        {can(me, "hr_sick", 2) && <button className="btn secondary" onClick={() => setCreating("sick")}>+ Больничный</button>}
      </div>}
      {creating && <AbsenceForm kind={creating} employmentId={live[0]?.id} onDone={(c) => { setCreating(""); if (c) onOpenCase(c.id); }} />}
      <section className="card"><h3>Остаток отпуска (из ЗУП, вручную)</h3>
        {d?.balances.map((b) => <div key={b.employment_id}>{b.balance ? <><b>{b.balance.days} дн.</b> на {fmtDate(b.balance.as_of)} <span className="badge warn">{b.balance.source_label}</span> <span className="muted">{b.balance.recorded_by}</span></> : <span className="muted">не внесён</span>}</div>)}
        {er && <ErrorState hint={er} />}
        {edit && live.length > 0 && <div className="row hr-filters">
          {live.length > 1 && <label className="f">Место работы<select value={bal.employment_id} onChange={(x) => setBal({ ...bal, employment_id: x.target.value })}>{live.map((m) => <option key={m.id} value={m.id}>{m.employer}</option>)}</select></label>}
          <label className="f">Дней<input inputMode="decimal" value={bal.days} onChange={(x) => setBal({ ...bal, days: x.target.value })} /></label>
          <label className="f">На дату<input type="date" value={bal.as_of} onChange={(x) => setBal({ ...bal, as_of: x.target.value })} /></label>
          <button className="btn ghost" disabled={!bal.days} onClick={saveBal}>Внести остаток</button></div>}
      </section>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      {!all ? <Loading /> : all.length === 0 ? <Empty title="Отсутствий нет" hint="Отпуска и больничные оформляются делом — кнопками выше." /> : (
        <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Вид</th><th>Период</th><th>Статус</th><th>ЗУП</th><th>Дело</th></tr></thead>
          <tbody>{all.map((a) => (
            <tr key={a.id} className={a.status === "cancelled" ? "hr-cancelled" : ""}>
              <td data-label="Вид"><span className="badge">{a.kind_label}</span></td>
              <td data-label="Период">{fmtDate(a.date_from)} — {a.date_to ? fmtDate(a.date_to) : "открыт"}</td>
              <td data-label="Статус">{({ planned: "запланировано", confirmed: "подтверждено", cancelled: `отменено: ${a.cancel_reason}` } as Record<string, string>)[a.status] || a.status}</td>
              <td data-label="ЗУП">{a.zup_posted ? <span className="badge ok">{a.zup_doc_no ? `${a.zup_doc_no} · ` : ""}{a.zup_confirm_label || "проведено"}</span> : <span className="badge warn">не проведено</span>}</td>
              <td data-label="Дело">{a.case_id ? <button className="hr-name" onClick={() => onOpenCase(a.case_id!)}>открыть</button> : "—"}</td>
            </tr>))}</tbody>
        </table>)}
    </div>);
}
