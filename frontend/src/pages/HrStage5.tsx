import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { askPrompt } from "../components/Dialogs";
import { Empty, ErrorState, Loading } from "../components/States";
import { can, type Me } from "../types";
import { notifySaved } from "../toast";
import type { HrCase } from "./HrOps";

/** «Персонал», этап 5: кадровый учёт поверх кадровых событий и приказов.
 *  Отметки ЗУП и ЕФС-1 вносятся вручную («подтверждено вручную»): интеграции с ЗУП и СФР нет.
 *  «Сформировано» — ещё не «отправлено»: отправка — только с номером квитанции. Бумажная книжка не создаётся сама.
 *  Условия оплаты в договоре — только с правом «Оплата труда»; без него сервер их не отдаёт. */

type Opt = { id: string; name: string };
type Contract = { id: string; case_id: string | null; kind: string; kind_label: string; version_no: number; parent_number: string; employee: string; employee_id: string;
  event_id: string | null; number: string; doc_date: string | null; effective_from: string | null; position: string; department: string; schedule: string;
  probation_months: number | null; term: string; term_label: string; term_until: string | null; changes: string; employer_signed_on: string | null;
  employee_signed_on: string | null; status: string; status_label: string; source: string; confirm_label: string; has_pay: boolean; pay_visible: boolean;
  lawyer_task_id: string | null; approver: string; version: number; case_number?: string; case_status?: string; case_step?: string; due_on?: string | null; overdue?: boolean };
type ZupMark = { id: string; doc_no: string; posted_on: string | null; zup_effective_from: string | null; comment: string; confirm_label: string; by: string; at: string };
type EvRow = { id: string; kind: string; kind_label: string; effective_from: string; effective_to: string | null; employee: string; employee_id: string; cancelled: boolean;
  zup_state: string; zup_label: string; zup: ZupMark | null; order: { id: string; number: string; status: string; signed_on: string | null } | null;
  efs: { id: string; status: string; status_label: string; due_on: string | null } | null; contract: { id: string; kind: string; case_id: string | null; status: string; number: string } | null };
type Efs = { id: string; event_id: string; purpose: string; employee: string; employee_id: string; kind: string; kind_label: string; event_on: string | null; due_on: string | null;
  due_from: string; due_set: boolean; overdue: boolean; status: string; status_label: string; formed_on: string | null; sent_on: string | null; sent_by: string; channel: string;
  receipt_no: string; receipt_on: string | null; error: string; late_reason: string; confirm_label: string; version: number };
type Move = { id: string; kind: string; kind_label: string; on: string; ref: string; storage: string; comment: string; by: string };
type Entry = { id: string; event_id: string | null; order_number: string; entry_no: string; entry_on: string; text: string; cancels_id: string | null; cancelled: boolean; by: string };
type Book = { id: string; employee_id: string; employer_id: string; form: string; form_label: string; basis: string; basis_label: string; basis_ref: string; chosen_on: string | null;
  storage: string; responsible_id: string | null; responsible: string; state: string; state_label: string; last_move_on: string | null; version: number; moves?: Move[]; entries?: Entry[] };
type BookRow = { employee_id: string; employee: string; employment_id: string; terminated_on: string | null; book: Book | null; issues: string[] };
type Staffing = { on: string; has_schedule: boolean; slots: number; rows: { employee_id: string; employee: string; issues: string[] }[];
  over: { slot_id: string; title: string; fte: number; occupied: number }[] };
type OrgOrder = { id: string; topic: string; topic_label: string; office_doc_id: string; subject: string; number: string; status: string; status_title: string; signed_on: string | null;
  effective_on: string | null; signed: boolean; url: string };
type Meta = { book_forms: Record<string, string>; book_bases: Record<string, string>; move_kinds: Record<string, string>; efs_status: Record<string, string>;
  efs_channels: Record<string, string>; order_topics: Record<string, string>; terms: Record<string, string> };
type S5Case = HrCase & { contract?: Contract };

const err = (e: unknown) => (e as Error).message;
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, "").slice(0, 32);
const todayIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Moscow" });
const d = (v: string | null | undefined) => (v ? fmtDate(v) : "—");
const ZUP_TONE: Record<string, string> = { ok: "ok", import: "ok", diff: "warn", missing: "bad" };
const EFS_TONE: Record<string, string> = { todo: "bad", formed: "warn", sent: "info", accepted: "ok", rejected: "bad", cancelled: "" };
const CT_TONE: Record<string, string> = { draft: "warn", signed: "ok", cancelled: "" };
const BOOK_TONE: Record<string, string> = { on_hand: "ok", issued: "info", lost: "bad", not_received: "warn", electronic: "ok" };

function useMeta() {
  const [m, setM] = useState<Meta | null>(null);
  useEffect(() => { api.get<Meta>("/api/hr/ops/personnel/meta").then(setM).catch(() => setM(null)); }, []);
  return m;
}

/* ───────── Карточка дела договора: поля шагов */

export const STAGE5_DATE: Record<string, string> = { ct_legal: "Дата заключения", ct_sign: "Дата документа" };
export const STAGE5_NO: Record<string, string> = { ct_legal: "№ заключения юриста", ct_sign: "№ договора / соглашения" };
export const STAGE5_FILE = ["ct_legal", "ct_archive"];

/** Поля шагов договора → тело запроса закрытия шага. Условия оплаты уходят только в зашифрованное поле договора. */
export function stage5Body(need: string, x: Record<string, string>): Record<string, unknown> {
  if (need === "ct_terms") {
    const pay = Object.fromEntries(["salary", "allowances", "bonus", "note"].filter((k) => (x[`pay_${k}`] || "").trim()).map((k) => [k, x[`pay_${k}`].trim()]));
    return { schedule: x.schedule || null, probation_months: x.probation_months ? Number(x.probation_months) : null, term: x.term || null,
      term_until: x.term_until || null, changes: x.changes || null, pay: Object.keys(pay).length ? pay : null };
  }
  if (need === "ct_sign") return { employer_signed_on: x.employer_signed_on || null, employee_signed_on: x.employee_signed_on || null };
  return {};
}

export function Stage5Meta({ c }: { c: S5Case }) {
  const k = c.contract;
  const [pay, setPay] = useState<Record<string, string> | null>(null);
  const [msg, setMsg] = useState("");
  if (!k) return null;
  return <>
    <div><span className="muted">Документ</span><b>{k.kind_label}{k.parent_number ? ` к договору № ${k.parent_number}` : k.kind === "amendment" ? " — договор не внесён" : ""}
      <span className={`badge ${CT_TONE[k.status]}`}>{k.status_label}</span></b></div>
    <div><span className="muted">Должность</span><b>{k.position || "—"} · {k.department || "—"} · с {d(k.effective_from)}</b></div>
    {k.kind === "contract" && <div><span className="muted">Условия</span><b>{k.schedule || "режим не указан"} · испытание {k.probation_months != null ? `${k.probation_months} мес.` : "—"} · {k.term_label}{k.term_until ? ` до ${d(k.term_until)}` : ""}</b></div>}
    {k.changes && <div><span className="muted">Что меняется</span><b>{k.changes}</b></div>}
    <div><span className="muted">Оплата</span>{!k.has_pay ? <b>не внесена</b> : !k.pay_visible ? <b>скрыта (нет права «Оплата труда»)</b> : pay
      ? <b>{[pay.salary && `оклад ${pay.salary}`, pay.allowances && `надбавки: ${pay.allowances}`, pay.bonus && `премии: ${pay.bonus}`, pay.note].filter(Boolean).join(" · ")}</b>
      : <button className="btn ghost" onClick={() => api.get<{ pay: Record<string, string> }>(`/api/hr/ops/personnel/contracts/${k.id}/pay`).then((r) => setPay(r.pay || {})).catch((x) => setMsg(err(x)))}>показать (запишется в журнал)</button>}</div>
    <div><span className="muted">Согласует</span><b>{k.approver || "не определён — ЗГД"}</b></div>
    {k.lawyer_task_id && <div><span className="muted">Юрист</span><b><a href={`/tasks?t=${k.lawyer_task_id}`}>задача на проверку проекта</a></b></div>}
    {k.number && <div><span className="muted">Подписан</span><b>№ {k.number} от {d(k.doc_date)} · работодатель {d(k.employer_signed_on)} · сотрудник {d(k.employee_signed_on)}</b></div>}
    {msg && <div className="alert bad" role="alert">{msg}</div>}
  </>;
}

export function Stage5Step({ c, need, extra, setExtra, me }: { c: S5Case; need: string; extra: Record<string, string>; setExtra: (v: Record<string, string>) => void; me: Me }) {
  const k = c.contract;
  const set = (f: string) => (x: { target: { value: string } }) => setExtra({ ...extra, [f]: x.target.value });
  if (!k) return null;
  if (need === "ct_terms") return <>
    {k.kind === "amendment" && <label className="f hr-wide">Что меняется *<textarea rows={2} value={extra.changes || ""} onChange={set("changes")} /></label>}
    <div className="row hr-filters">
      <label className="f">Режим работы{k.kind === "contract" ? " *" : ""}<input value={extra.schedule || ""} maxLength={255} placeholder="пятидневка, 8 ч" onChange={set("schedule")} /></label>
      {k.kind === "contract" && <>
        <label className="f">Испытание, мес.<input inputMode="numeric" value={extra.probation_months || ""} onChange={set("probation_months")} /></label>
        <label className="f">Срок договора<select value={extra.term || "indefinite"} onChange={set("term")}><option value="indefinite">бессрочный</option><option value="fixed">срочный</option></select></label>
        {extra.term === "fixed" && <><label className="f">Окончание<input type="date" value={extra.term_until || ""} onChange={set("term_until")} /></label><span className="muted">основание срочного договора (ст. 59 ТК) — в комментарии</span></>}
      </>}
    </div>
    {can(me, "hr_payroll", 2) ? <div className="row hr-filters">
      <label className="f">Оклад (тариф)<input value={extra.pay_salary || ""} maxLength={500} onChange={set("pay_salary")} /></label>
      <label className="f">Надбавки<input value={extra.pay_allowances || ""} maxLength={500} onChange={set("pay_allowances")} /></label>
      <label className="f">Премии<input value={extra.pay_bonus || ""} maxLength={500} onChange={set("pay_bonus")} /></label>
      <span className="muted">хранится зашифрованным, в истории дела и в задаче юристу не показывается</span></div>
      : <p className="muted">Условия оплаты вносит сотрудник с правом «Оплата труда: правка».</p>}
  </>;
  if (need === "ct_approve") return <div className="row hr-filters">
    <label className="f">Результат<select value={extra.result || ""} onChange={set("result")}><option value="">— выберите —</option>
      <option value="ok">согласовано</option><option value="issues">есть замечания</option></select></label>
    <span className="muted">Согласует {k.approver || "ЗГД"}</span></div>;
  if (need === "ct_sign") return <div className="row hr-filters">
    <label className="f">Подписал работодатель<input type="date" value={extra.employer_signed_on || ""} onChange={set("employer_signed_on")} /></label>
    <label className="f">Подписал сотрудник<input type="date" value={extra.employee_signed_on || ""} onChange={set("employee_signed_on")} /></label></div>;
  return null;
}

/* ───────── Предупреждение о штатном расписании (приём и перевод) */

export function StaffWarn({ employerId, on, slotId, positionId, departmentId, rate, employmentId }: { employerId: string; on: string; slotId: string; positionId: string;
  departmentId: string; rate: string; employmentId?: string }) {
  const [w, setW] = useState<string[]>([]);
  useEffect(() => {
    if (!employerId || !(slotId || positionId)) { setW([]); return; }
    const t = setTimeout(() => api.post<{ warnings: string[] }>("/api/hr/ops/personnel/staffing/check", {
      employer_id: employerId, on: on || null, staff_slot_id: slotId || null, position_id: positionId || null, department_id: departmentId || null,
      rate: rate ? Number(rate.replace(",", ".")) : null, employment_id: employmentId || "" }).then((r) => setW(r.warnings)).catch(() => setW([])), 300);
    return () => clearTimeout(t);
  }, [employerId, on, slotId, positionId, departmentId, rate, employmentId]);
  if (!w.length) return null;
  return <div className="alert warn" role="status"><b>Штатное расписание:</b> {w.join("; ")}. Событие можно внести — несоответствие будет видно в «Кадровом учёте».</div>;
}

/* ───────── Вкладка «Кадровый учёт» */

type Part = "events" | "contracts" | "books" | "efs" | "staff" | "orders";

export function Personnel({ me, employers, onOpenCase }: { me: Me; employers: Opt[]; onOpenCase: (id: string) => void }) {
  const [emp, setEmp] = useState(employers[0]?.id || "");
  const [part, setPart] = useState<Part>("events");
  const parts: [Part, string][] = [["events", "События и ЗУП"], ["contracts", "Договоры"], ["books", "Трудовые книжки"], ["efs", "ЕФС-1"], ["staff", "Штатное расписание"],
    ["orders", "Приказы по организации"]];
  return <div className="hr-cases">
    <div className="row hr-filters">
      <label className="f">Работодатель<select value={emp} onChange={(x) => setEmp(x.target.value)}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
      <div className="tabs hr-sec" role="tablist">{parts.map(([k, l]) => <button key={k} role="tab" aria-selected={part === k} className={part === k ? "active" : ""} onClick={() => setPart(k)}>{l}</button>)}</div>
    </div>
    {part === "events" ? <Events me={me} emp={emp} onOpenCase={onOpenCase} /> : part === "contracts" ? <Contracts me={me} emp={emp} onOpenCase={onOpenCase} />
      : part === "books" ? <Books me={me} emp={emp} /> : part === "efs" ? <EfsList me={me} emp={emp} /> : part === "staff" ? <StaffReport emp={emp} /> : <OrgOrders me={me} emp={emp} />}
  </div>;
}

function ZupBadge({ r }: { r: EvRow }) {
  return <span className={`badge ${ZUP_TONE[r.zup_state] || ""}`}>{r.zup_label}</span>;
}

async function markZup(r: EvRow): Promise<EvRow | null> {
  const no = await askPrompt(`${r.employee}: ${r.kind_label.toLowerCase()} с ${fmtDate(r.effective_from)}. Номер документа в ЗУП:`, "", { title: "Проведено в ЗУП", required: true });
  if (!no) return null;
  const posted = await askPrompt("Дата проведения в ЗУП (ГГГГ-ММ-ДД):", todayIso(), { title: "Проведено в ЗУП", required: true });
  if (!posted) return null;
  const eff = await askPrompt(`Дата действия в ЗУП (ГГГГ-ММ-ДД). Если отличается от ${fmtDate(r.effective_from)} — расхождение сохранится:`, r.effective_from, { title: "Проведено в ЗУП", required: true });
  if (!eff) return null;
  let comment = "";
  if (eff !== r.effective_from) {
    comment = (await askPrompt("Дата в ЗУП не совпадает с датой события. Причина расхождения:", "", { title: "Расхождение дат", required: true })) || "";
    if (!comment) return null;
  }
  return api.postIdem<EvRow>(`/api/hr/ops/personnel/events/${r.id}/zup`, { doc_no: no, posted_on: posted, zup_effective_from: eff, comment }, newKey());
}

async function unmarkZup(r: EvRow): Promise<EvRow | null> {
  if (!r.zup) return null;
  const why = await askPrompt(`Отменить отметку ЗУП № ${r.zup.doc_no}? Она останется в истории. Причина:`, "", { title: "Отмена отметки ЗУП", required: true });
  if (!why) return null;
  return api.post<EvRow>(`/api/hr/ops/personnel/events/${r.id}/zup`, { cancels_id: r.zup.id, comment: why });
}

function Events({ me, emp, onOpenCase }: { me: Me; emp: string; onOpenCase: (id: string) => void }) {
  const [month, setMonth] = useState(todayIso().slice(0, 7));
  const [rows, setRows] = useState<EvRow[] | null>(null);
  const [only, setOnly] = useState(false);
  const [msg, setMsg] = useState("");
  const load = () => api.get<EvRow[]>(`/api/hr/ops/personnel/events?employer_id=${emp}&month=${month}`).then(setRows).catch((x) => setMsg(err(x)));
  useEffect(() => { setRows(null); load(); }, [emp, month]);
  const edit = can(me, "hr_cases", 2);
  const act = async (p: Promise<EvRow | null>, ok: string) => { setMsg(""); try { if (await p) { notifySaved(() => undefined, ok); load(); } } catch (x) { setMsg(err(x)); } };
  if (!rows) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const shown = only ? rows.filter((r) => r.zup_state === "missing" || r.zup_state === "diff") : rows;
  const miss = rows.filter((r) => r.zup_state === "missing").length;
  return <section className="card">
    <div className="row hr-filters">
      <label className="f">Месяц события<input type="month" value={month} onChange={(x) => setMonth(x.target.value)} /></label>
      <label className="f"><span><input type="checkbox" checked={only} onChange={(x) => setOnly(x.target.checked)} /> только не проведённые и с расхождением</span></label>
      <span className={`badge ${miss ? "bad" : "ok"}`}>{miss ? `не проведено в ЗУП: ${miss}` : "все события проведены"}</span>
    </div>
    <p className="muted">Дата события в CRM и дата в ЗУП хранятся раздельно: расхождение видно, история не переписывается. Отметка — подтверждено вручную. Непроведённое событие блокирует закрытие месяца.</p>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {shown.length === 0 ? <Empty title="Событий нет" hint="Кадровые события вносятся в карточке сотрудника: приём, перевод, ставка, увольнение." /> :
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Сотрудник</th><th>Событие</th><th>ЗУП</th><th>Приказ</th><th>ЕФС-1</th><th>Договор</th><th /></tr></thead>
        <tbody>{shown.map((r) => <tr key={r.id} className={r.cancelled ? "hr-cancelled" : ""}>
          <td className="pc-name">{r.employee}</td>
          <td data-label="Событие">{r.kind_label} с {fmtDate(r.effective_from)}{r.effective_to ? ` по ${fmtDate(r.effective_to)}` : ""}{r.cancelled && <span className="badge">отменено</span>}</td>
          <td data-label="ЗУП"><ZupBadge r={r} />{r.zup && <div className="pc-sub">№ {r.zup.doc_no} от {d(r.zup.posted_on)} · {r.zup.confirm_label}, {r.zup.by}{r.zup.comment ? ` · ${r.zup.comment}` : ""}</div>}</td>
          <td data-label="Приказ">{r.order ? <a href={`/office?doc=${r.order.id}`}>{r.order.number || "черновик"}</a> : "—"}</td>
          <td data-label="ЕФС-1">{r.efs ? <span className={`badge ${EFS_TONE[r.efs.status]}`}>{r.efs.status_label}</span> : <span className="muted">не подаётся</span>}</td>
          <td data-label="Договор">{r.contract ? (r.contract.case_id ? <button className="btn ghost" onClick={() => onOpenCase(r.contract!.case_id!)}>{r.contract.kind === "contract" ? "договор" : "допсоглашение"}{r.contract.number ? ` № ${r.contract.number}` : ""}</button> : "внесён") : "—"}</td>
          <td>{edit && (r.zup ? <button className="btn ghost" onClick={() => act(unmarkZup(r), "Отметка отменена")}>отменить отметку</button>
            : r.zup_state !== "import" && !r.cancelled && <button className="btn secondary" onClick={() => act(markZup(r), "Отмечено: проведено в ЗУП")}>Проведено в ЗУП</button>)}</td>
        </tr>)}</tbody></table>}
  </section>;
}

function Contracts({ me, emp, onOpenCase }: { me: Me; emp: string; onOpenCase: (id: string) => void }) {
  const [res, setRes] = useState<{ items: Contract[]; missing: { employment_id: string; employee: string; start_date: string }[] } | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<typeof res>(`/api/hr/ops/personnel/contracts?employer_id=${emp}`).then(setRes).catch((x) => setMsg(err(x)));
  useEffect(() => { setRes(null); load(); }, [emp]);
  const edit = can(me, "hr_cases", 2);
  const addExisting = async (m: { employment_id: string; employee: string }) => {
    const no = await askPrompt(`${m.employee}: договор заключён до CRM. Номер договора:`, "", { title: "Действующий договор", required: true });
    if (!no) return;
    const dt = await askPrompt("Дата договора (ГГГГ-ММ-ДД):", "", { title: "Действующий договор", required: true });
    if (!dt) return;
    try { await api.postIdem("/api/hr/ops/personnel/contracts/existing", { employment_id: m.employment_id, number: no, doc_date: dt }, newKey()); notifySaved(() => undefined, "Договор внесён — подтверждено вручную"); load(); }
    catch (x) { setMsg(err(x)); }
  };
  if (!res) return msg ? <ErrorState hint={msg} /> : <Loading />;
  return <>
    {res.missing.length > 0 && <section className="card hr-day-list"><h3>Работают без договора в CRM <span className="muted">{res.missing.length}</span></h3>
      <p className="muted">Договор, заключённый до CRM, вносится «как есть» (номер и дата, подтверждено вручную), скан — в «Документах и сканах» сотрудника.</p>
      <ul>{res.missing.map((m) => <li key={m.employment_id}><b>{m.employee}</b> <span className="muted">с {fmtDate(m.start_date)}</span>
        {edit && <button className="btn ghost" onClick={() => addExisting(m)}>Внести действующий договор</button>}</li>)}</ul></section>}
    <section className="card">
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      {res.items.length === 0 ? <Empty title="Договоров пока нет" hint="Дело «Трудовой договор» открывается само при приёме, «Дополнительное соглашение» — при переводе или изменении ставки." /> :
        <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Сотрудник</th><th>Документ</th><th>Должность</th><th>Статус</th><th>Дело</th></tr></thead>
          <tbody>{res.items.map((k) => <tr key={k.id}>
            <td className="pc-name">{k.employee}</td>
            <td data-label="Документ">{k.kind_label}{k.number ? ` № ${k.number} от ${d(k.doc_date)}` : ""}<div className="pc-sub">с {d(k.effective_from)}{k.parent_number ? ` · к договору № ${k.parent_number}` : ""} · {k.confirm_label}</div></td>
            <td data-label="Должность">{k.position || "—"}<div className="pc-sub">{k.department}</div></td>
            <td data-label="Статус"><span className={`badge ${CT_TONE[k.status]}`}>{k.status_label}</span>{k.overdue && <span className="badge bad">просрочено</span>}</td>
            <td data-label="Дело">{k.case_id ? <button className="btn ghost" onClick={() => onOpenCase(k.case_id!)}>{k.case_number}{k.case_status === "open" ? ` · ${k.case_step}` : ""}</button> : <span className="muted">без дела</span>}
              {k.due_on && k.case_status === "open" && <div className="pc-sub">срок {d(k.due_on)}</div>}</td>
          </tr>)}</tbody></table>}
    </section>
  </>;
}

function Books({ me, emp }: { me: Me; emp: string }) {
  const meta = useMeta();
  const [rows, setRows] = useState<BookRow[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState("");
  const [onlyIssues, setOnlyIssues] = useState(false);
  const load = () => api.get<BookRow[]>(`/api/hr/ops/personnel/books?employer_id=${emp}`).then(setRows).catch((x) => setMsg(err(x)));
  useEffect(() => { setRows(null); load(); }, [emp]);
  if (!rows || !meta) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const shown = onlyIssues ? rows.filter((r) => r.issues.length) : rows;
  const bad = rows.filter((r) => r.issues.length).length;
  return <section className="card">
    <div className="row hr-filters"><label className="f"><span><input type="checkbox" checked={onlyIssues} onChange={(x) => setOnlyIssues(x.target.checked)} /> только с замечаниями</span></label>
      <span className={`badge ${bad ? "warn" : "ok"}`}>{bad ? `с замечаниями: ${bad}` : "замечаний нет"}</span></div>
    <p className="muted">Форма — по заявлению сотрудника (ст. 66.1 ТК). Бумажная книжка появляется в CRM только после отметки «принята»; если форма не указана — это видно здесь.</p>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    <table className="pc-table nv-cards hr-table">
      <thead><tr><th>Сотрудник</th><th>Форма</th><th>Где книжка</th><th>Ответственный</th><th>Замечания</th><th /></tr></thead>
      <tbody>{shown.map((r) => <tr key={r.employee_id}>
        <td className="pc-name">{r.employee}{r.terminated_on && <div className="pc-sub">{r.terminated_on > todayIso() ? "увольнение" : "уволен"} {fmtDate(r.terminated_on)}</div>}</td>
        <td data-label="Форма">{r.book ? r.book.form_label : <span className="badge warn">не указана</span>}{r.book?.basis_ref && <div className="pc-sub">{r.book.basis_ref}{r.book.chosen_on ? ` от ${fmtDate(r.book.chosen_on)}` : ""}</div>}</td>
        <td data-label="Где книжка">{r.book ? <><span className={`badge ${BOOK_TONE[r.book.state]}`}>{r.book.state_label}</span>{r.book.storage && <div className="pc-sub">{r.book.storage}</div>}</> : "—"}</td>
        <td data-label="Ответственный">{r.book?.responsible || "—"}</td>
        <td data-label="Замечания">{r.issues.length ? r.issues.map((s) => <div key={s} className="hr-warn">{s}</div>) : <span className="muted">нет</span>}</td>
        <td><button className="btn ghost" onClick={() => setOpen(open === r.employee_id ? null : r.employee_id)}>{open === r.employee_id ? "свернуть" : r.book ? "журнал" : "указать форму"}</button></td>
      </tr>)}</tbody></table>
    {open && (() => { const r = rows.find((x) => x.employee_id === open); return r ? <BookCard key={open} me={me} meta={meta} emp={emp} row={r} onChange={load} /> : null; })()}
  </section>;
}

function BookCard({ me, meta, emp, row, onChange }: { me: Me; meta: Meta; emp: string; row: { employee_id: string; employee: string; book: Book | null }; onChange: () => void }) {
  const [b, setB] = useState<Book | null>(null);
  const [f, setF] = useState({ form: "paper", basis: "application", basis_ref: "", chosen_on: todayIso(), storage: "" });
  const [mv, setMv] = useState({ kind: "received", on: todayIso(), ref: "", storage: "", comment: "" });
  const [en, setEn] = useState({ entry_no: "", entry_on: todayIso(), text: "" });
  const [msg, setMsg] = useState("");
  const edit = can(me, "hr_cases", 2);
  useEffect(() => { if (row.book) api.get<Book>(`/api/hr/ops/personnel/books/${row.book.id}`).then(setB).catch((x) => setMsg(err(x))); }, [row.book?.id]);
  const run = async (p: Promise<Book>, ok: string) => { setMsg(""); try { setB(await p); notifySaved(() => undefined, ok); onChange(); } catch (x) { setMsg(err(x)); } };
  if (!row.book) return <section className="card hr-form"><h3>{row.employee}: форма трудовой книжки</h3>
    {!edit ? <p className="muted">Указывает сотрудник с правом «Дела и процессы: правка».</p> : <>
      <div className="row hr-filters">
        <label className="f">Форма<select value={f.form} onChange={(x) => setF({ ...f, form: x.target.value })}>{Object.entries(meta.book_forms).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">Основание<select value={f.basis} onChange={(x) => setF({ ...f, basis: x.target.value })}>{Object.entries(meta.book_bases).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">№ заявления<input value={f.basis_ref} maxLength={128} onChange={(x) => setF({ ...f, basis_ref: x.target.value })} /></label>
        <label className="f">Дата<input type="date" value={f.chosen_on} onChange={(x) => setF({ ...f, chosen_on: x.target.value })} /></label>
      </div>
      <p className="muted">Бумажная книжка не считается принятой, пока не отмечено движение «принята от сотрудника».</p>
      <div className="row"><button className="btn primary" onClick={() => run(api.post<Book>("/api/hr/ops/personnel/books", { employee_id: row.employee_id, employer_id: emp, ...f, chosen_on: f.chosen_on || null }), "Форма указана")}>Сохранить</button></div></>}
    {msg && <div className="alert bad" role="alert">{msg}</div>}</section>;
  if (!b) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const toElectronic = async () => {
    const no = await askPrompt("Переход на электронную форму — по заявлению. Номер заявления:", "", { title: "Электронная трудовая книжка", required: true });
    if (!no) return;
    run(api.patch<Book>(`/api/hr/ops/personnel/books/${b.id}`, { version: b.version, form: "electronic", basis_ref: no, chosen_on: todayIso() }), "Переход на электронную форму записан");
  };
  return <section className="card hr-form">
    <h3>{row.employee}: {b.form_label} <span className={`badge ${BOOK_TONE[b.state]}`}>{b.state_label}</span></h3>
    <p className="muted">{b.basis_label}{b.basis_ref ? ` · ${b.basis_ref}` : ""}{b.chosen_on ? ` от ${fmtDate(b.chosen_on)}` : ""} · хранение: {b.storage || "—"} · ответственный: {b.responsible || "—"}</p>
    <h4>Журнал движения</h4>
    {(b.moves || []).length === 0 ? <p className="muted">Движений нет.</p> : <ul>{b.moves!.map((m) => <li key={m.id}><b>{fmtDate(m.on)}</b> — {m.kind_label}{m.ref ? ` · ${m.ref}` : ""}{m.storage ? ` · ${m.storage}` : ""}{m.comment ? ` · ${m.comment}` : ""} <span className="muted">{m.by}</span></li>)}</ul>}
    {edit && <div className="row hr-filters">
      <label className="f">Движение<select value={mv.kind} onChange={(x) => setMv({ ...mv, kind: x.target.value })}>{Object.entries(meta.move_kinds).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f">Дата<input type="date" value={mv.on} onChange={(x) => setMv({ ...mv, on: x.target.value })} /></label>
      <label className="f">Основание / расписка<input value={mv.ref} maxLength={128} onChange={(x) => setMv({ ...mv, ref: x.target.value })} /></label>
      <label className="f">Место хранения<input value={mv.storage} maxLength={255} onChange={(x) => setMv({ ...mv, storage: x.target.value })} /></label>
      <label className="f">Комментарий<input value={mv.comment} maxLength={2000} onChange={(x) => setMv({ ...mv, comment: x.target.value })} /></label>
      <button className="btn secondary" onClick={() => run(api.postIdem<Book>(`/api/hr/ops/personnel/books/${b.id}/moves`, mv, newKey()), "Движение записано")}>Записать</button></div>}
    {b.form === "paper" && <>
      <h4>Записи</h4>
      {(b.entries || []).length === 0 ? <p className="muted">Записей нет.</p> : <ul>{b.entries!.map((x) => <li key={x.id} className={x.cancelled ? "hr-cancelled" : ""}>
        <b>{x.entry_no ? `№ ${x.entry_no}, ` : ""}{fmtDate(x.entry_on)}</b> — {x.text}{x.order_number ? ` · приказ ${x.order_number}` : ""}{x.cancels_id ? " · отменяет ошибочную запись" : ""}{x.cancelled && <span className="badge">недействительна</span>}</li>)}</ul>}
      {edit && <div className="row hr-filters">
        <label className="f">№ записи<input value={en.entry_no} maxLength={16} onChange={(x) => setEn({ ...en, entry_no: x.target.value })} /></label>
        <label className="f">Дата<input type="date" value={en.entry_on} onChange={(x) => setEn({ ...en, entry_on: x.target.value })} /></label>
        <label className="f hr-wide">Текст записи<input value={en.text} maxLength={2000} onChange={(x) => setEn({ ...en, text: x.target.value })} /></label>
        <button className="btn secondary" disabled={!en.text.trim()} onClick={() => run(api.postIdem<Book>(`/api/hr/ops/personnel/books/${b.id}/entries`, en, newKey()), "Запись внесена")}>Внести</button></div>}
      {edit && <div className="row"><button className="btn ghost" onClick={toElectronic}>Перейти на электронную форму…</button></div>}
    </>}
    {msg && <div className="alert bad" role="alert">{msg}</div>}
  </section>;
}

function EfsList({ me, emp }: { me: Me; emp: string }) {
  const [rows, setRows] = useState<Efs[] | null>(null);
  const [status, setStatus] = useState("open");
  const [msg, setMsg] = useState("");
  const load = () => api.get<Efs[]>(`/api/hr/ops/personnel/efs?employer_id=${emp}&status=${status}`).then(setRows).catch((x) => setMsg(err(x)));
  useEffect(() => { setRows(null); load(); }, [emp, status]);
  const edit = can(me, "hr_cases", 2);
  const act = async (i: Efs, action: string) => {
    let body: Record<string, unknown> = { version: i.version, on: todayIso() };
    if (action === "sent") {
      const no = await askPrompt(`${i.employee}: ЕФС-1 (${i.kind_label}). Номер квитанции или протокола о приёме:`, "", { title: "Отправлено в СФР", required: true });
      if (!no) return;
      body = { ...body, receipt_no: no, channel: "tks" };
      if (i.due_on && todayIso() > i.due_on) {
        const why = await askPrompt(`Срок был ${fmtDate(i.due_on)}. Причина задержки:`, "", { title: "Отправлено позже срока", required: true });
        if (!why) return;
        body.comment = why;
      }
    }
    if (action === "rejected") {
      const e = await askPrompt("Причина отказа из протокола СФР:", "", { title: "СФР не принял сведения", required: true });
      if (!e) return;
      body.error = e;
    }
    setMsg("");
    try { await api.post(`/api/hr/ops/personnel/efs/${i.id}/${action}`, body); notifySaved(() => undefined, "Сохранено"); load(); } catch (x) { setMsg(err(x)); }
  };
  if (!rows) return msg ? <ErrorState hint={msg} /> : <Loading />;
  return <section className="card">
    <div className="row hr-filters">
      <label className="f">Показать<select value={status} onChange={(x) => setStatus(x.target.value)}><option value="open">требуют действия</option><option value="">все</option>
        <option value="sent">отправлены, квитанции нет</option><option value="accepted">приняты СФР</option></select></label>
    </div>
    <p className="muted">Подраздел 1.1 ЕФС-1 по приёму, переводу и увольнению. Сроки — в «Справочниках → Сроки». «Сформировано» — ещё не «отправлено»: отправка отмечается только с номером квитанции (подтверждено вручную). Позже войдёт в реестр отчётности.</p>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {rows.length === 0 ? <Empty title="Нет сведений, требующих действия" hint="Пункты появляются сами при внесении кадровых событий." /> :
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Сотрудник</th><th>Событие</th><th>Срок</th><th>Статус</th><th>Отправка</th><th /></tr></thead>
        <tbody>{rows.map((i) => <tr key={i.id}>
          <td className="pc-name">{i.employee}</td>
          <td data-label="Событие">{i.kind_label}{i.purpose === "cancel" ? " — отменяющая форма" : ""} с {d(i.event_on)}</td>
          <td data-label="Срок">{i.due_set ? d(i.due_on) : <span className="hr-warn">срок не настроен</span>}{i.overdue && <span className="badge bad">просрочено</span>}
            {i.due_from === "event" && i.due_set && <div className="pc-sub">от даты события — приказ не подписан в Канцелярии</div>}</td>
          <td data-label="Статус"><span className={`badge ${EFS_TONE[i.status]}`}>{i.status_label}</span>{i.error && <div className="pc-sub hr-warn">{i.error}</div>}</td>
          <td data-label="Отправка">{i.sent_on ? <>{fmtDate(i.sent_on)} · кв. {i.receipt_no}<div className="pc-sub">{i.confirm_label}, {i.sent_by}{i.late_reason ? ` · ${i.late_reason}` : ""}</div></> : i.formed_on ? `сформировано ${fmtDate(i.formed_on)}` : "—"}</td>
          <td>{edit && <div className="row">
            {["todo", "rejected"].includes(i.status) && <button className="btn ghost" onClick={() => act(i, "formed")}>сформировано</button>}
            {["todo", "formed", "rejected"].includes(i.status) && <button className="btn secondary" onClick={() => act(i, "sent")}>отправлено…</button>}
            {i.status === "sent" && <button className="btn secondary" onClick={() => act(i, "accepted")}>принято СФР</button>}
            {["sent", "accepted"].includes(i.status) && <button className="btn ghost" onClick={() => act(i, "rejected")}>не принято…</button>}</div>}</td>
        </tr>)}</tbody></table>}
  </section>;
}

function StaffReport({ emp }: { emp: string }) {
  const [r, setR] = useState<Staffing | null>(null);
  const [on, setOn] = useState(todayIso());
  const [msg, setMsg] = useState("");
  useEffect(() => { setR(null); api.get<Staffing>(`/api/hr/ops/personnel/staffing?employer_id=${emp}&on=${on}`).then(setR).catch((x) => setMsg(err(x))); }, [emp, on]);
  if (!r) return msg ? <ErrorState hint={msg} /> : <Loading />;
  return <section className="card">
    <div className="row hr-filters"><label className="f">На дату<input type="date" value={on} onChange={(x) => setOn(x.target.value)} /></label>
      <span className="muted">штатных единиц: {r.slots}</span><a href="/hr?tab=slots">штатное расписание →</a></div>
    <p className="muted">Только проверка: справочник штатного расписания не дублируется. Несоответствия не запрещают кадровые события — предупреждение показывается при приёме и переводе.</p>
    {!r.has_schedule ? <Empty title="Штатное расписание в CRM не ведётся" hint="Сверять не с чем — внесите штатные единицы в «Справочниках»." /> : <>
      {r.over.length > 0 && <><h4>Ставок больше, чем в штатной единице</h4><ul>{r.over.map((o) => <li key={o.slot_id}><b>{o.title}</b> — занято {o.occupied} из {o.fte}</li>)}</ul></>}
      <h4>Назначения с несоответствиями <span className="muted">{r.rows.length}</span></h4>
      {r.rows.length === 0 ? <p className="muted">Несоответствий нет.</p> : <ul>{r.rows.map((x) => <li key={x.employee_id}><b>{x.employee}</b> — {x.issues.join("; ")}</li>)}</ul>}</>}
  </section>;
}

function OrgOrders({ me, emp }: { me: Me; emp: string }) {
  const meta = useMeta();
  const [rows, setRows] = useState<OrgOrder[] | null>(null);
  const [f, setF] = useState({ topic: "pvtr", subject: "", effective_on: "" });
  const [msg, setMsg] = useState("");
  const load = () => api.get<OrgOrder[]>(`/api/hr/ops/personnel/org-orders?employer_id=${emp}`).then(setRows).catch((x) => setMsg(err(x)));
  useEffect(() => { setRows(null); load(); }, [emp]);
  const make = async () => {
    setMsg("");
    try { setRows(await api.postIdem<OrgOrder[]>("/api/hr/ops/personnel/org-orders", { employer_id: emp, ...f, effective_on: f.effective_on || null }, newKey()));
      notifySaved(() => undefined, "Черновик приказа создан в Канцелярии"); setF({ ...f, subject: "" }); } catch (x) { setMsg(err(x)); }
  };
  if (!rows || !meta) return msg ? <ErrorState hint={msg} /> : <Loading />;
  return <section className="card">
    <p className="muted">Приказы генерального директора по организации — документы Канцелярии: регистрирует, печатает, подписывает и знакомит работников Канцелярия. Здесь — реестр со статусами и ссылками.</p>
    {can(me, "hr_cases", 2) && <div className="row hr-filters">
      <label className="f">Что утверждается<select value={f.topic} onChange={(x) => setF({ ...f, topic: x.target.value })}>{Object.entries(meta.order_topics).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f hr-wide">Заголовок (необязательно)<input value={f.subject} maxLength={512} onChange={(x) => setF({ ...f, subject: x.target.value })} /></label>
      <label className="f">Вводится с<input type="date" value={f.effective_on} onChange={(x) => setF({ ...f, effective_on: x.target.value })} /></label>
      <button className="btn primary" onClick={make}>Черновик в Канцелярии</button></div>}
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    {rows.length === 0 ? <Empty title="Приказов по организации пока нет" hint="Черновик создаётся здесь и сразу уходит в Канцелярию на регистрацию." /> :
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Документ</th><th>Приказ</th><th>Статус</th><th>Вводится</th></tr></thead>
        <tbody>{rows.map((o) => <tr key={o.id}>
          <td className="pc-name">{o.topic_label}<div className="pc-sub">{o.subject}</div></td>
          <td data-label="Приказ"><a href={o.url}>{o.number || "черновик"}</a>{o.signed_on && <div className="pc-sub">подписан {fmtDate(o.signed_on)}</div>}</td>
          <td data-label="Статус"><span className={`badge ${o.signed ? "ok" : "warn"}`}>{o.status_title}</span></td>
          <td data-label="Вводится">{d(o.effective_on)}</td></tr>)}</tbody></table>}
  </section>;
}

/* ───────── Карточка сотрудника, раздел «Кадры» */

type Block = { events: EvRow[]; contracts: Contract[]; books: { employer_id: string; book: Book | null }[]; efs: Efs[] };

export function EmployeePersonnel({ employeeId, me, onOpenCase }: { employeeId: string; me: Me; onOpenCase: (id: string) => void }) {
  const [b, setB] = useState<Block | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<Block>(`/api/hr/ops/personnel/employee/${employeeId}`).then(setB).catch((x) => setMsg(err(x)));
  useEffect(() => { if (can(me, "hr_cases")) load(); }, [employeeId]);
  if (!can(me, "hr_cases")) return null;
  if (!b) return msg ? <div className="alert bad" role="alert">{msg}</div> : null;
  const edit = can(me, "hr_cases", 2);
  const act = async (p: Promise<EvRow | null>) => { setMsg(""); try { if (await p) load(); } catch (x) { setMsg(err(x)); } };
  return <section className="card">
    <h3>Кадровый учёт</h3>
    {msg && <div className="alert bad" role="alert">{msg}</div>}
    <div className="grid cols-3">
      <div>
        <h4>Отметки ЗУП</h4>
        {b.events.length === 0 ? <p className="muted">Событий нет.</p> : <ul>{b.events.map((r) => <li key={r.id}>{r.kind_label} с {fmtDate(r.effective_from)} <ZupBadge r={r} />
          {r.zup && <span className="pc-sub"> № {r.zup.doc_no} от {d(r.zup.posted_on)}</span>}
          {edit && !r.zup && r.zup_state === "missing" && <button className="btn ghost" onClick={() => act(markZup(r))}>проведено в ЗУП…</button>}</li>)}</ul>}
      </div>
      <div>
        <h4>Договор и соглашения</h4>
        {b.contracts.length === 0 ? <p className="muted">Не внесены — «Кадровый учёт → Договоры».</p> : <ul>{b.contracts.map((k) => <li key={k.id}>
          {k.case_id ? <button className="btn ghost" onClick={() => onOpenCase(k.case_id!)}>{k.kind_label}</button> : <b>{k.kind_label}</b>}
          {k.number ? ` № ${k.number} от ${d(k.doc_date)}` : ""} <span className={`badge ${CT_TONE[k.status]}`}>{k.status_label}</span></li>)}</ul>}
      </div>
      <div>
        <h4>Трудовая книжка</h4>
        {b.books.map((x) => <p key={x.employer_id}>{x.book ? <>{x.book.form_label} · <span className={`badge ${BOOK_TONE[x.book.state]}`}>{x.book.state_label}</span>{x.book.storage ? ` · ${x.book.storage}` : ""}</>
          : <span className="badge warn">форма не указана</span>}</p>)}
        <h4>ЕФС-1</h4>
        {b.efs.length === 0 ? <p className="muted">Сведений нет.</p> : <ul>{b.efs.map((i) => <li key={i.id}>{i.kind_label}{i.purpose === "cancel" ? " (отмена)" : ""}: <span className={`badge ${EFS_TONE[i.status]}`}>{i.status_label}</span>
          {i.receipt_no && <span className="pc-sub"> кв. {i.receipt_no}</span>}{i.overdue && <span className="badge bad">просрочено</span>}</li>)}</ul>}
      </div>
    </div>
  </section>;
}
