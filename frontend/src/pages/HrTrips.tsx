import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { Empty, ErrorState, Loading } from "../components/States";
import { can, type Me } from "../types";
import { notifySaved } from "../toast";
import type { HrCase } from "./HrOps";

/** «Персонал», этап 2: командировки, авансовые отчёты, табели. Суммы приходят только с правом «Подотчётные суммы» —
 *  без права сервер их не отдаёт, экран пишет «скрыта». Пересечения дат, порядок шагов и комплектность — проверяет сервер. */

export type Trip = { id: string; destination: string; purpose: string; approver: string; approver_id: string | null; approved_at: string | null; can_approve: boolean;
  advance_on: string | null; has_advance: boolean; money_visible: boolean; returned_on: string | null; report_case_id: string | null; report_number?: string;
  finance_obligation_id: string | null; days: number; weekend_days: string[]; advance?: string | null; per_diem?: string | null;
  per_diem_calc?: { rate: number; days: number; total: number } | null };
export type ReportDoc = { id: string; kind: string; kind_label: string; title: string; state: string; state_label: string; remark: string; received_on: string | null;
  file_id: string | null; has_amount: boolean; amount?: string | null; version: number };
export type Report = { id: string; basis: string; trip_id: string | null; trip_case_id?: string | null; trip_number?: string; returned_on: string | null; result: string;
  result_label: string; money_visible: boolean; docs_total: number; docs_waiting: number; docs_issues: number; docs?: ReportDoc[];
  issued?: string | null; spent?: string; balance?: string };
export type Timesheet = { id: string; schedule: string; schedule_label: string; label: string; sender_id: string | null; sender: string; employment_ids: string[];
  headcount: number; files_count: number; review_status: string; staff?: { employment_id: string; employee: string }[] };

const todayIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Moscow" });
const err = (e: unknown) => (e as Error).message;
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, "").slice(0, 32);
const rub = (v?: string | null) => (v == null ? "—" : `${Number(v).toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽`);
const num = (s: string) => (s.trim() ? Number(s.replace(",", ".").replace(/\s/g, "")) : null);
const DOC_KINDS: [string, string][] = [["ticket", "Билет"], ["boarding", "Посадочный талон"], ["receipt", "Кассовый чек"], ["hotel", "Проживание"], ["other", "Другой документ"]];
const DOC_TONE: Record<string, string> = { expected: "warn", received: "info", ok: "ok", issues: "bad", dropped: "" };
const SCHEDULES: [string, string][] = [["rotation", "Вахта"], ["shift", "Сменный график"], ["salary", "Оклад (пятидневка)"]];

type EmpOpt = { id: string; full_name: string; employments: { id: string; employer: string; employer_id?: string; status: string }[] };

function useEmployments() {
  const [rows, setRows] = useState<EmpOpt[]>([]);
  useEffect(() => { api.get<EmpOpt[]>("/api/hr/employees").then(setRows).catch(() => setRows([])); }, []);
  return rows.flatMap((e) => e.employments.filter((m) => m.status !== "terminated").map((m) => ({ id: m.id, label: `${e.full_name} — ${m.employer}` })));
}

function Pick({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const opts = useEmployments();
  return <label className="f">Сотрудник<select value={value} onChange={(x) => onChange(x.target.value)}><option value="">— выберите —</option>
    {opts.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}</select></label>;
}

/* ───────── формы создания */

export function TripForm({ employmentId, onDone }: { employmentId?: string; onDone: (c: HrCase | null) => void }) {
  const [f, setF] = useState({ employment_id: employmentId || "", date_from: "", date_to: "", destination: "", purpose: "" });
  const [msg, setMsg] = useState("");
  const [key] = useState(newKey);
  const set = (k: keyof typeof f) => (x: { target: { value: string } }) => setF({ ...f, [k]: x.target.value });
  const ok = f.employment_id && f.date_from && f.date_to && f.destination.trim() && f.purpose.trim();
  const save = async () => {
    setMsg("");
    try { onDone(await api.postIdem<HrCase>("/api/hr/ops/cases/trip", f, key)); } catch (x) { setMsg(err(x)); }
  };
  return (
    <section className="card hr-form">
      <h3>Новое дело: командировка</h3>
      <div className="row hr-filters">
        {!employmentId && <Pick value={f.employment_id} onChange={(v) => setF({ ...f, employment_id: v })} />}
        <label className="f">С<input type="date" value={f.date_from} onChange={set("date_from")} /></label>
        <label className="f">По<input type="date" value={f.date_to} onChange={set("date_to")} /></label>
        <label className="f">Направление<input value={f.destination} maxLength={255} placeholder="город, организация" onChange={set("destination")} /></label>
      </div>
      <label className="f hr-wide">Цель командировки<textarea rows={2} value={f.purpose} onChange={set("purpose")} /></label>
      <p className="muted">Согласует руководитель подразделения из оргструктуры, если его нет — ЗГД. Пересечение с отпуском, больничным или другой командировкой CRM не допустит; выходные дни в периоде — только предупреждение.</p>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      <div className="row"><button className="btn primary" disabled={!ok} onClick={save}>Открыть дело</button><button className="btn ghost" onClick={() => onDone(null)}>отмена</button></div>
    </section>);
}

export function ReportForm({ me, employmentId, onDone }: { me: Me; employmentId?: string; onDone: (c: HrCase | null) => void }) {
  const [f, setF] = useState({ employment_id: employmentId || "", basis: "", issued: "" });
  const [msg, setMsg] = useState("");
  const [key] = useState(newKey);
  const money = can(me, "hr_imprest", 2);
  const save = async () => {
    setMsg("");
    try { onDone(await api.postIdem<HrCase>("/api/hr/ops/cases/advance-report", { ...f, issued: money ? num(f.issued) : null }, key)); } catch (x) { setMsg(err(x)); }
  };
  return (
    <section className="card hr-form">
      <h3>Новое дело: авансовый отчёт без командировки</h3>
      <div className="row hr-filters">
        {!employmentId && <Pick value={f.employment_id} onChange={(v) => setF({ ...f, employment_id: v })} />}
        {money && <label className="f">Выдано под отчёт, ₽<input inputMode="decimal" value={f.issued} onChange={(x) => setF({ ...f, issued: x.target.value })} /></label>}
      </div>
      <label className="f hr-wide">Основание (на что выдан подотчёт)<textarea rows={2} value={f.basis} onChange={(x) => setF({ ...f, basis: x.target.value })} /></label>
      <p className="muted">Отчёт по командировке создаётся сам после даты возвращения — здесь только отчёты по другим основаниям.</p>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      <div className="row"><button className="btn primary" disabled={!f.employment_id || !f.basis.trim()} onClick={save}>Открыть дело</button><button className="btn ghost" onClick={() => onDone(null)}>отмена</button></div>
    </section>);
}

type Comp = { staff: { employment_id: string; employee: string }[]; missing: string[]; sheets: { case_id: string; schedule: string; label: string; headcount: number; review_status: string }[] };

export function TimesheetForm({ employers, people, onDone }: { employers: { id: string; name: string }[]; people: { id: string; name: string }[]; onDone: (c: HrCase | null) => void }) {
  const [f, setF] = useState({ employer_id: employers[0]?.id || "", period: todayIso().slice(0, 7), schedule: "rotation", label: "", sender_id: "" });
  const [ids, setIds] = useState<string[]>([]);
  const [comp, setComp] = useState<Comp | null>(null);
  const [msg, setMsg] = useState("");
  const [key] = useState(newKey);
  useEffect(() => {
    if (!f.employer_id) return;
    api.get<Comp>(`/api/hr/ops/timesheets/${f.employer_id}/${f.period}`).then((r) => { setComp(r); setIds(r.missing); }).catch((x) => setMsg(err(x)));
  }, [f.employer_id, f.period]);
  const save = async () => {
    setMsg("");
    try { onDone(await api.postIdem<HrCase>("/api/hr/ops/cases/timesheet", { ...f, period: `${f.period}-01`, sender_id: f.sender_id || null, employment_ids: ids }, key)); }
    catch (x) { setMsg(err(x)); }
  };
  const toggle = (id: string) => setIds(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);
  return (
    <section className="card hr-form">
      <h3>Регистрация полученного табеля</h3>
      <div className="row hr-filters">
        <label className="f">Работодатель<select value={f.employer_id} onChange={(x) => setF({ ...f, employer_id: x.target.value })}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
        <label className="f">Месяц<input type="month" value={f.period} onChange={(x) => setF({ ...f, period: x.target.value })} /></label>
        <label className="f">Порядок работы<select value={f.schedule} onChange={(x) => setF({ ...f, schedule: x.target.value })}>{SCHEDULES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">Участок / вахта<input value={f.label} maxLength={128} onChange={(x) => setF({ ...f, label: x.target.value })} /></label>
        <label className="f">От кого<select value={f.sender_id} onChange={(x) => setF({ ...f, sender_id: x.target.value })}><option value="">по настройке «Кто присылает табель»</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      </div>
      {comp && <div className="hr-ts-staff">
        <p className="muted">Состав табеля — {ids.length} из {comp.staff.length}. Отмечены те, кого ещё нет ни в одном табеле этого месяца{comp.sheets.length ? ` (уже зарегистрировано табелей: ${comp.sheets.length})` : ""}.</p>
        <div className="row hr-filters">{comp.staff.map((s) => (
          <label key={s.employment_id} className="hr-check"><input type="checkbox" checked={ids.includes(s.employment_id)} onChange={() => toggle(s.employment_id)} /> {s.employee}</label>))}</div>
      </div>}
      <p className="muted">Файл табеля прикладывается в деле на шаге «Получение табеля»; разбор файла — не в этом этапе.</p>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      <div className="row"><button className="btn primary" disabled={!f.employer_id || ids.length === 0} onClick={save}>Зарегистрировать</button><button className="btn ghost" onClick={() => onDone(null)}>отмена</button></div>
    </section>);
}

/* ───────── карточка дела: сведения */

export function CaseExtraMeta({ c }: { c: HrCase & { trip?: Trip; report?: Report; timesheet?: Timesheet } }) {
  const t = c.trip, r = c.report, ts = c.timesheet;
  return <>
    {t && <>
      <div><span className="muted">Направление</span><b>{t.destination}</b></div>
      <div><span className="muted">Цель</span><b>{t.purpose}</b></div>
      <div><span className="muted">Согласует</span><b>{t.approver || "не определён"}{t.approved_at ? ` · согласовано ${new Date(t.approved_at).toLocaleDateString("ru-RU")}` : ""}</b></div>
      {t.weekend_days.length > 0 && <div><span className="muted">Выходные в периоде</span><b className="hr-warn">{t.weekend_days.length} дн. — работа в выходной оформляется отдельно (ст. 153 ТК)</b></div>}
      <div><span className="muted">Подотчёт</span>{!t.money_visible ? <b>{t.has_advance ? "выдаётся — сумма скрыта (нет права «Подотчётные суммы»)" : "не внесён"}</b>
        : <b>{rub(t.advance)}{t.advance_on ? ` · ${fmtDate(t.advance_on)}` : ""}{t.finance_obligation_id ? " · в Финансах" : ""}</b>}</div>
      {t.money_visible && <div><span className="muted">Суточные</span>{t.per_diem_calc ? <b>{t.per_diem_calc.days} дн. × {t.per_diem_calc.rate.toLocaleString("ru-RU")} ₽ = {rub(String(t.per_diem_calc.total))}</b>
        : <b className="hr-warn">ставка не настроена — «Справочники → Сроки»</b>}</div>}
      {t.returned_on && <div><span className="muted">Вернулся</span><b>{fmtDate(t.returned_on)}</b></div>}
      {t.report_case_id && <div><span className="muted">Авансовый отчёт</span><a className="hr-name" href={`/hr?tab=cases&case=${t.report_case_id}`}>{t.report_number || "открыть"}</a></div>}
    </>}
    {r && <>
      <div><span className="muted">Основание</span><b>{r.trip_case_id ? <a className="hr-name" href={`/hr?tab=cases&case=${r.trip_case_id}`}>{r.trip_number}</a> : null} {r.basis}</b></div>
      {r.returned_on && <div><span className="muted">{r.trip_id ? "Дата возвращения" : "Дата выдачи"}</span><b>{fmtDate(r.returned_on)}</b></div>}
      <div><span className="muted">Документы</span><b>{r.docs_total} · ждём {r.docs_waiting}{r.docs_issues ? ` · замечаний ${r.docs_issues}` : ""}</b></div>
      {r.money_visible ? <div><span className="muted">Итог</span><b>выдано {rub(r.issued)} · подтверждено {rub(r.spent)} · {Number(r.balance || 0) > 0 ? `к доплате ${rub(r.balance)}` : Number(r.balance || 0) < 0 ? `к возврату ${rub(String(-Number(r.balance)))}` : "без остатка"}</b></div>
        : <div><span className="muted">Итог</span><b>{r.result_label || "после проверки"} · суммы скрыты</b></div>}
    </>}
    {ts && <>
      <div><span className="muted">Табель</span><b>{ts.schedule_label}{ts.label ? ` · ${ts.label}` : ""} · {ts.headcount} чел.</b></div>
      <div><span className="muted">От кого</span><b>{ts.sender || <span className="hr-warn">не указан</span>}</b></div>
      <div><span className="muted">Версий файла</span><b>{ts.files_count}</b> <span className={`badge ${ts.review_status === "ok" ? "ok" : ts.review_status === "issues" ? "bad" : ""}`}>
        {ts.review_status === "ok" ? "сверен" : ts.review_status === "issues" ? "расхождения" : "ожидает сверки"}</span></div>
    </>}
  </>;
}

/* ───────── авансовый отчёт: документы */

export function ReportDocs({ c, me, onChange }: { c: HrCase & { report?: Report }; me: Me; onChange: (c: HrCase) => void }) {
  const r = c.report;
  const [msg, setMsg] = useState("");
  const [nk, setNk] = useState("receipt");
  const [amt, setAmt] = useState<Record<string, string>>({});
  if (!r?.docs) return null;
  const edit = can(me, "hr_cases", 2) && c.status === "open";
  const money = can(me, "hr_imprest", 2);
  const put = async (d: ReportDoc, state: string, needRemark = false) => {
    setMsg("");
    let remark = d.remark;
    if (needRemark) {
      const { askPrompt } = await import("../components/Dialogs");
      const v = await askPrompt(state === "dropped" ? "Почему документ не требуется?" : "Замечание по документу:", d.remark, { title: d.title, required: true });
      if (!v) return;
      remark = v;
    }
    try {
      onChange(await api.post<HrCase>(`/api/hr/ops/docs/${d.id}`, { version: d.version, state, remark, amount: money && amt[d.id] ? num(amt[d.id]) : null }));
      notifySaved(() => undefined, "Отметка сохранена");
    } catch (x) { setMsg(err(x)); }
  };
  const add = async () => {
    try { onChange(await api.post<HrCase>(`/api/hr/ops/cases/${c.id}/docs`, { version: c.version, kind: nk })); } catch (x) { setMsg(err(x)); }
  };
  return (
    <section className="card">
      <h3>Документы отчёта</h3>
      <table className="pc-table nv-cards hr-table">
        <thead><tr><th>Документ</th><th>Состояние</th><th>Сумма</th><th>Замечание</th>{edit && <th>Отметить</th>}</tr></thead>
        <tbody>{r.docs.map((d) => (
          <tr key={d.id}>
            <td data-label="Документ">{d.title}</td>
            <td data-label="Состояние"><span className={`badge ${DOC_TONE[d.state] || ""}`}>{d.state_label}</span>{d.received_on ? <div className="pc-sub">{fmtDate(d.received_on)}</div> : null}</td>
            <td data-label="Сумма">{r.money_visible ? (money && edit && d.state !== "dropped"
              ? <input className="hr-amt" inputMode="decimal" aria-label={`Сумма: ${d.title}`} placeholder={d.amount ? String(Number(d.amount)) : "₽"} value={amt[d.id] ?? ""} onChange={(x) => setAmt({ ...amt, [d.id]: x.target.value })} />
              : rub(d.amount)) : d.has_amount ? "скрыта" : "—"}</td>
            <td data-label="Замечание">{d.remark || "—"}</td>
            {edit && <td data-label="Отметить"><div className="row">
              {d.state === "expected" && <button className="btn ghost" onClick={() => put(d, "received")}>получен</button>}
              {d.state !== "expected" && d.state !== "ok" && d.state !== "dropped" && <button className="btn ghost" onClick={() => put(d, "ok")}>проверен</button>}
              {d.state === "ok" && amt[d.id] && <button className="btn ghost" onClick={() => put(d, "ok")}>сохранить сумму</button>}
              {d.state !== "dropped" && d.state !== "ok" && <button className="btn ghost" onClick={() => put(d, "issues", true)}>замечание</button>}
              {d.state === "expected" && <button className="btn ghost" onClick={() => put(d, "dropped", true)}>не требуется</button>}
            </div></td>}
          </tr>))}</tbody>
      </table>
      {edit && <div className="row hr-filters">
        <label className="f">Добавить документ<select value={nk} onChange={(x) => setNk(x.target.value)}>{DOC_KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <button className="btn ghost" onClick={add}>+ документ</button></div>}
      {!r.money_visible && <p className="muted">Суммы видят бухгалтер по зарплате, ЗГД и ФД (право «Подотчётные суммы»).</p>}
      {msg && <div className="alert bad" role="alert">{msg}</div>}
    </section>);
}

/* ───────── шаги этапа 2: дополнительные поля формы шага */

export const STAGE2_NEEDS = ["approve", "advance", "return", "docs", "docs_check", "settle", "file", "ts_review"];
export const STAGE2_DATE: Record<string, string> = { approve: "Дата служебной записки", advance: "Дата выдачи под отчёт", return: "Фактическая дата возвращения", settle: "Дата возврата / доплаты" };

export function StepExtra({ c, me, need, extra, setExtra, people }: { c: HrCase & { trip?: Trip }; me: Me; need: string; extra: Record<string, string>;
  setExtra: (v: Record<string, string>) => void; people: { id: string; name: string }[] }) {
  if (need === "approve") return <p className="muted">{c.trip?.can_approve ? "Вы — согласующий: шаг закроется как «в CRM»." : `Согласует ${c.trip?.approver || "руководитель"} в CRM. Если согласование получено на бумаге — номер и дата записки или скан (подтверждено вручную).`}</p>;
  if (need === "advance") return can(me, "hr_imprest", 2)
    ? <div className="row hr-filters"><label className="f">Сумма под отчёт, ₽<input inputMode="decimal" value={extra.amount || ""} onChange={(x) => setExtra({ ...extra, amount: x.target.value })} /></label>
      <span className="muted">Выплата появится в Финансах как обязательство «к оплате»; без суммы — причина в комментарии.</span></div>
    : <p className="muted">Сумму под отчёт вносит бухгалтер по зарплате, ЗГД или ФД. Без подотчёта — укажите причину в комментарии.</p>;
  if (need === "file") return <div className="row hr-filters"><label className="f">От кого получен<select value={extra.sender_id || ""} onChange={(x) => setExtra({ ...extra, sender_id: x.target.value })}>
    <option value="">{(c as { timesheet?: Timesheet }).timesheet?.sender || "— выберите —"}</option>{people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label></div>;
  if (need === "ts_review") return <div className="row hr-filters"><label className="f">Результат сверки<select value={extra.result || ""} onChange={(x) => setExtra({ ...extra, result: x.target.value })}>
    <option value="">— выберите —</option><option value="ok">без расхождений</option><option value="issues">есть расхождения</option></select></label></div>;
  return null;
}

/* ───────── рабочий день: мои согласования */

type Approval = { type: "trip" | "schedule" | "vacation"; trip_id?: string; item_id?: string; case_id: string; number: string; employee: string; destination?: string; purpose?: string;
  date_from: string; date_to: string; days?: number; year?: number; wish_from?: string | null; wish_to?: string | null; reject_comment?: string; rejected?: boolean; version: number };
const APPROVAL_TITLE: Record<string, string> = { trip: "Командировка", schedule: "График отпусков", vacation: "Отпуск вне графика" };

export function Approvals() {
  const [rows, setRows] = useState<Approval[] | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<Approval[]>("/api/hr/ops/approvals").then(setRows).catch(() => setRows([]));
  useEffect(() => { load(); }, []);
  if (!rows || rows.length === 0) return null;
  const decide = async (a: Approval, approve: boolean) => {
    setMsg("");
    let comment = "";
    if (!approve) {
      const { askPrompt } = await import("../components/Dialogs");
      const v = await askPrompt("Причина отказа:", "", { title: `${APPROVAL_TITLE[a.type]} ${a.number}`, required: true });
      if (!v) return;
      comment = v;
    }
    const url = a.type === "trip" ? `/api/hr/ops/trips/${a.trip_id}/decision` : a.type === "schedule" ? `/api/hr/ops/vacation-plan/${a.item_id}/decision`
      : `/api/hr/ops/cases/${a.case_id}/deviation-decision`;
    try { await api.postIdem(url, { version: a.version, approve, comment }, newKey()); notifySaved(() => undefined, approve ? "Согласовано" : "Отказ записан"); load(); }
    catch (x) { setMsg(err(x)); }
  };
  return (
    <section className="card hr-day-list">
      <h3>Ждут моего согласования <span className="muted">{rows.length}</span></h3>
      <ul>{rows.map((a) => (
        <li key={`${a.type}-${a.trip_id || a.item_id || a.case_id}`}><span className="badge">{APPROVAL_TITLE[a.type]}{a.year ? ` ${a.year}` : ""}</span> <b>{a.number}</b>{" "}
          <span>{a.employee}{a.destination ? ` · ${a.destination}` : ""}</span> <span className="muted">{fmtDate(a.date_from)} — {fmtDate(a.date_to)}{a.days ? ` · ${a.days} дн.` : ""}</span>
          {a.purpose && <div className="pc-sub">{a.purpose}</div>}
          {a.wish_from && a.wish_to && <div className="pc-sub">пожелание: {fmtDate(a.wish_from)} — {fmtDate(a.wish_to)}</div>}
          {(a.reject_comment || a.rejected) && <div className="pc-sub">ранее отказано{a.reject_comment ? `: ${a.reject_comment}` : ""}</div>}
          <div className="row"><button className="btn secondary" onClick={() => decide(a, true)}>Согласовать</button><button className="btn ghost" onClick={() => decide(a, false)}>Отказать</button></div></li>))}</ul>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
    </section>);
}

/* ───────── карточка сотрудника: «Командировки» */

type EmpLite = { id: string; employments: { id: string; employer: string; status: string }[] };

export function EmployeeTrips({ e, me, onOpenCase }: { e: EmpLite; me: Me; onOpenCase: (id: string) => void }) {
  const [rows, setRows] = useState<(HrCase & { trip?: Trip; report?: Report })[] | null>(null);
  const [msg, setMsg] = useState("");
  const [creating, setCreating] = useState<"" | "trip" | "report">("");
  useEffect(() => {
    if (!can(me, "hr_cases")) { setRows([]); return; }
    Promise.all(["trip", "advance_report"].map((k) => api.get<{ items: HrCase[] }>(`/api/hr/ops/cases?status=all&kind=${k}&employee_id=${e.id}`)))
      .then(([a, b]) => setRows([...a.items, ...b.items])).catch((x) => setMsg(err(x)));
  }, [e.id]);
  if (!can(me, "hr_cases")) return <p className="muted">Командировки и авансовые отчёты видят бухгалтер по зарплате, ЗГД и ФД.</p>;
  if (!rows) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const live = e.employments.filter((m) => m.status !== "terminated");
  const trips = rows.filter((c) => c.kind === "trip");
  const reports = rows.filter((c) => c.kind === "advance_report");
  const edit = can(me, "hr_cases", 2);
  const status = (c: HrCase) => c.status === "open" ? `шаг «${c.step_title}»` : c.status === "done" ? "завершено" : "отменено";
  return (
    <div className="hr-abs">
      {edit && live.length > 0 && <div className="row hr-filters">
        <button className="btn secondary" onClick={() => setCreating("trip")}>+ Командировка</button>
        <button className="btn secondary" onClick={() => setCreating("report")}>+ Авансовый отчёт без командировки</button></div>}
      {creating === "trip" && <TripForm employmentId={live[0]?.id} onDone={(c) => { setCreating(""); if (c) onOpenCase(c.id); }} />}
      {creating === "report" && <ReportForm me={me} employmentId={live[0]?.id} onDone={(c) => { setCreating(""); if (c) onOpenCase(c.id); }} />}
      {trips.length === 0 ? <Empty title="Командировок нет" hint="Командировка оформляется делом: заявление, согласование, приказ, ЗУП, подотчёт, возвращение." /> : (
        <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Дело</th><th>Направление</th><th>Период</th><th>Ход</th><th>Авансовый отчёт</th></tr></thead>
          <tbody>{trips.map((c) => {
            const rep = reports.find((r) => r.id === c.trip?.report_case_id);
            return (
              <tr key={c.id} className={c.status === "cancelled" ? "hr-cancelled" : ""}>
                <td className="pc-name"><button className="hr-name" onClick={() => onOpenCase(c.id)}>{c.number}</button></td>
                <td data-label="Направление">{c.trip?.destination}<div className="pc-sub">{c.trip?.purpose}</div></td>
                <td data-label="Период">{c.absence ? `${fmtDate(c.absence.date_from)} — ${c.absence.date_to ? fmtDate(c.absence.date_to) : ""}` : "—"}</td>
                <td data-label="Ход">{status(c)}</td>
                <td data-label="Отчёт">{rep ? <button className="hr-name" onClick={() => onOpenCase(rep.id)}>{rep.number}</button> : "—"}{rep && <> <span className="muted">{status(rep)}</span>{rep.overdue && <span className="badge bad">просрочен</span>}</>}</td>
              </tr>);
          })}</tbody>
        </table>)}
      {reports.filter((r) => !r.report?.trip_id).length > 0 && <section className="card"><h3>Авансовые отчёты по другим основаниям</h3>
        <ul>{reports.filter((r) => !r.report?.trip_id).map((r) => <li key={r.id}><button className="hr-name" onClick={() => onOpenCase(r.id)}>{r.number}</button> {r.report?.basis} · <span className="muted">{status(r)}</span></li>)}</ul></section>}
    </div>);
}
