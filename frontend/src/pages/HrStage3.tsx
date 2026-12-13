import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { useQueryParam } from "../components/Levels";
import { askPrompt } from "../components/Dialogs";
import { Empty, ErrorState, Loading } from "../components/States";
import { can, type Me } from "../types";
import { notifySaved } from "../toast";
import type { HrCase } from "./HrOps";

/** «Персонал», этап 3: график отпусков (версии, части отпуска, согласование, приказ, ознакомление), увольнение, требования СФР.
 *  Все проверки — на сервере: пересечения, ст. 125 ТК, порядок шагов, права; экран показывает ответ сервера как есть. */

type Usage = { state: string; label: string; case_ids: string[]; notice_due: string | null };
export type PlanItem = { id: string; employee_id: string; employee: string; personnel_no: string; employment_id: string; wish_from: string | null; wish_to: string | null;
  wish_note: string; date_from: string; date_to: string; days: number; note: string; approver: string; approved_at: string | null; approved_by: string;
  approve_confirm: string; approve_confirm_label: string; reject_comment: string; ack_on: string | null; ack_confirm: string; ack_confirm_label: string; ack_ref: string;
  has_login: boolean; changed: boolean | null; was: { date_from: string; date_to: string } | null; version: number; usage?: Usage;
  schedule_id?: string; year?: number; version_no?: number; outside?: boolean; i_approve?: boolean };
type Staff = { employment_id: string; employee_id: string; employee: string; in_schedule: boolean; excluded: string };
type Deviation = { absence_id: string; employee: string; date_from: string; date_to: string; case_id: string | null; number: string; approved: boolean };
export type Schedule = { id: string; case_id: string; number: string; year: number; version_no: number; status: string; status_label: string; reason: string; parent_id: string | null;
  approved_on: string | null; office_doc_id: string | null; items_total: number; approved_items: number; acked_items: number; version: number; author: string;
  created_at: string; can_edit: boolean; order?: { number: string; signed_on: string | null; status: string } | null; items?: PlanItem[]; staff?: Staff[]; deviations?: Deviation[] };
export type Termination = { id: string; event_id: string; last_day: string; comp_days: number | null; comp_as_of: string | null; order_signed_on: string | null; paid_on: string | null;
  book_kind: string; book_label: string; book_on: string | null; has_amount: boolean; money_visible: boolean; finance_obligation_id: string | null; amount?: string;
  order: { id: string; number: string; status: string; signed: boolean } | null; efs_due: string | null; paid_late: boolean; book_late: boolean; version: number };
type SfrItem = { id: string; title: string; state: string; state_label: string; remark: string; owner: string; file_id: string | null; version: number };
export type Sfr = { id: string; kind: string; kind_label: string; req_no: string; req_date: string; channel_label: string; posted_on: string | null; received_on: string; subject: string;
  due: string | null; notice_due: string | null; notice_on: string | null; extended_to: string | null; answer_status: string; answer_label: string; sent_on: string | null;
  receipt_no: string; receipt_on: string | null; version: number; items_total: number; items_waiting: number; items?: SfrItem[] };
type S3Case = HrCase & { schedule?: Schedule; termination?: Termination; sfr?: Sfr };

const err = (e: unknown) => (e as Error).message;
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, "").slice(0, 32);
const todayIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Moscow" });
const range = (a: string, b: string) => `${fmtDate(a)} — ${fmtDate(b)}`;
const USAGE_TONE: Record<string, string> = { used: "ok", booked: "info", planned: "", soon: "warn", late: "bad", missed: "bad" };
const STATUS_TONE: Record<string, string> = { draft: "info", approved: "ok", superseded: "", cancelled: "" };

/** Поля даты и номера для шагов этапа 3 — в общей строке «номер / дата» карточки дела. */
export const STAGE3_DATE: Record<string, string> = { term_balance: "Остаток на дату", term_pay: "Дата выплаты", term_book: "Дата выдачи", sfr_send: "Дата отправки",
  sfr_receipt: "Дата квитанции" };
export const STAGE3_NO: Record<string, string> = { sfr_receipt: "№ квитанции" };
export const STAGE3_FILE = ["sfr_answer"];
export const STAGE3_CRM = ["vs_wishes", "vs_draft", "vs_approve", "vs_ack", "term_order", "sfr_items", "sfr_answer"];

export function Stage3Meta({ c }: { c: S3Case }) {
  const s = c.schedule, t = c.termination, r = c.sfr;
  return <>
    {s && <>
      <div><span className="muted">График</span><b>{s.year} год · версия {s.version_no} <span className={`badge ${STATUS_TONE[s.status]}`}>{s.status_label}</span></b></div>
      {s.reason && <div><span className="muted">Причина изменения</span><b>{s.reason}</b></div>}
      <div><span className="muted">Строк</span><b>{s.items_total} · согласовано {s.approved_items} · ознакомлены {s.acked_items}</b></div>
      <div><span className="muted">Раздел</span><a className="hr-name" href={`/hr?tab=vac&vs=${s.id}`}>открыть график</a></div>
    </>}
    {t && <>
      <div><span className="muted">Последний день</span><b>{fmtDate(t.last_day)}</b></div>
      <div><span className="muted">Приказ</span>{t.order ? <b>{t.order.number || "черновик"} <span className={`badge ${t.order.signed ? "ok" : "warn"}`}>{t.order.signed ? "подписан" : t.order.status}</span></b>
        : <b className="hr-warn">не сформирован — карточка сотрудника → Кадры</b>}</div>
      {t.efs_due && <div><span className="muted">ЕФС-1 до</span><b>{fmtDate(t.efs_due)}</b></div>}
      <div><span className="muted">Компенсация отпуска</span><b>{t.comp_days == null ? "остаток не внесён" : `${t.comp_days} дн. на ${fmtDate(t.comp_as_of || "")} · подтверждено вручную`}</b></div>
      <div><span className="muted">Окончательный расчёт</span><b>{t.paid_on ? fmtDate(t.paid_on) : "не выплачен"}{t.paid_late && <span className="badge bad">позже дня увольнения</span>}
        {!t.money_visible ? (t.has_amount ? " · сумма скрыта (нет права «Оплата труда»)" : "") : t.amount ? ` · ${Number(t.amount).toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ₽` : ""}
        {t.finance_obligation_id ? " · в Финансах" : ""}</b></div>
      <div><span className="muted">Трудовая книжка / СТД-Р</span><b>{t.book_on ? `${t.book_label}, ${fmtDate(t.book_on)}` : "не выдано"}{t.book_late && <span className="badge bad">позже дня увольнения</span>}</b></div>
    </>}
    {r && <>
      <div><span className="muted">Требование</span><b>№ {r.req_no} от {fmtDate(r.req_date)} · {r.kind_label}</b></div>
      <div><span className="muted">Получено</span><b>{fmtDate(r.received_on)} · {r.channel_label}{r.posted_on ? ` (отправлено ${fmtDate(r.posted_on)})` : ""}</b></div>
      <div><span className="muted">Срок ответа</span><b>{r.due ? fmtDate(r.due) : <span className="hr-warn">не настроен</span>}{r.extended_to ? " · продлён СФР" : ""}</b></div>
      {r.notice_on && <div><span className="muted">Уведомление</span><b>{fmtDate(r.notice_on)}</b></div>}
      <div><span className="muted">Ответ</span><span className={`badge ${r.answer_status === "accepted" ? "ok" : r.answer_status === "rejected" ? "bad" : r.answer_status === "none" ? "" : "info"}`}>{r.answer_label}</span>
        {r.receipt_no && <b> квитанция {r.receipt_no} от {fmtDate(r.receipt_on || "")}</b>}</div>
      {r.subject && <div><span className="muted">Предмет</span><b>{r.subject}</b></div>}
    </>}
  </>;
}

export function Stage3Step({ c, me, need, extra, setExtra, onChange }: { c: S3Case; me: Me; need: string; extra: Record<string, string>;
  setExtra: (v: Record<string, string>) => void; onChange: (c: HrCase) => void }) {
  const [msg, setMsg] = useState("");
  const s = c.schedule, r = c.sfr;
  const run = async (p: Promise<HrCase>, ok: string) => { setMsg(""); try { onChange(await p); notifySaved(() => undefined, ok); } catch (x) { setMsg(err(x)); } };
  if (need.startsWith("vs_") && s) {
    const text: Record<string, string> = {
      vs_wishes: "Пожелания вносятся в разделе «График отпусков». Кто не в графике — исключите с причиной; если пожелания не поступили — закройте шаг с комментарием.",
      vs_draft: `Запланировано строк: ${s.items_total}. CRM не пропустит сотрудника без отпуска и без причины, а также без части ≥ 14 дней — без комментария.`,
      vs_approve: `Согласовано ${s.approved_items} из ${s.items_total}. Руководители видят свои строки в «Рабочем дне».`,
      vs_ack: `Ознакомлены ${s.acked_items} из ${s.items_total}. У кого есть вход в CRM — по листу ознакомления Канцелярии; остальных отметьте в графике.` };
    return <div className="row hr-filters"><p className="muted">{text[need]}</p><a className="btn secondary" href={`/hr?tab=vac&vs=${s.id}`}>Открыть график</a></div>;
  }
  if (need === "term_order") return <p className="muted">{c.termination?.order ? `Приказ ${c.termination.order.number || "(черновик)"} — ${c.termination.order.signed ? "подписан, шаг можно закрыть" : "ждёт подписания в Канцелярии"}.`
    : "Сформируйте приказ на карточке сотрудника: вкладка «Кадры», событие увольнения → «Приказ»."}</p>;
  if (need === "term_balance") return <div className="row hr-filters"><label className="f">Неиспользованный отпуск, дн. (из ЗУП)<input inputMode="decimal" value={extra.days || ""} onChange={(x) => setExtra({ ...extra, days: x.target.value })} /></label></div>;
  if (need === "term_pay") return can(me, "hr_payroll", 2)
    ? <div className="row hr-filters"><label className="f">Сумма окончательного расчёта, ₽ (необязательно)<input inputMode="decimal" value={extra.amount || ""} onChange={(x) => setExtra({ ...extra, amount: x.target.value })} /></label>
      <span className="muted">С суммой выплата появится в Финансах со сроком «в день увольнения».</span></div>
    : <p className="muted">Сумму вносит сотрудник с правом «Оплата труда»; дата выплаты — обязательна.</p>;
  if (need === "term_book") return <div className="row hr-filters"><label className="f">Что выдано<select value={extra.option || ""} onChange={(x) => setExtra({ ...extra, option: x.target.value })}>
    <option value="">— выберите —</option><option value="paper">трудовая книжка</option><option value="std">СТД-Р</option><option value="both">трудовая книжка и СТД-Р</option></select></label></div>;
  if (need === "sfr_send") return <div className="row hr-filters"><label className="f">Способ<select value={extra.option || ""} onChange={(x) => setExtra({ ...extra, option: x.target.value })}>
    <option value="">— выберите —</option><option value="tks">ТКС</option><option value="mail">почта</option><option value="personal">лично</option></select></label><NoticeButton c={c} onChange={onChange} /></div>;
  if (need === "sfr_receipt") return <div className="row hr-filters"><label className="f">Результат<select value={extra.result || ""} onChange={(x) => setExtra({ ...extra, result: x.target.value })}>
    <option value="">— выберите —</option><option value="accepted">принято СФР</option><option value="rejected">не принято — готовить заново</option></select></label></div>;
  if (need === "sfr_answer") return <div className="row hr-filters"><span className="muted">Приложите файл ответа ниже. «Ответ готов» — ещё не «отправлено».</span><NoticeButton c={c} onChange={onChange} /></div>;
  if (need === "sfr_items" && r) {
    const upd = async (it: SfrItem, state: string) => {
      const remark = state === "dropped" ? await askPrompt("Почему позиция не требуется?", "", { title: it.title, required: true })
        : await askPrompt("Где документ или что приложено (файл можно приложить к делу):", it.remark, { title: it.title, required: true });
      if (!remark) return;
      run(api.patch<HrCase>(`/api/hr/ops/sfr-items/${it.id}`, { version: it.version, state, remark }), "Позиция обновлена");
    };
    const add = async () => {
      const t = await askPrompt("Что ещё запрошено:", "", { title: "Позиция требования", required: true });
      if (t) run(api.post<HrCase>(`/api/hr/ops/cases/${c.id}/sfr-items`, { title: t }), "Позиция добавлена");
    };
    return <div>
      <table className="pc-table nv-cards hr-table"><thead><tr><th>Позиция</th><th>Состояние</th><th>Пояснение</th><th /></tr></thead>
        <tbody>{(r.items || []).map((it) => <tr key={it.id}><td className="pc-name">{it.title}</td>
          <td data-label="Состояние"><span className={`badge ${it.state === "ready" ? "ok" : it.state === "dropped" ? "" : "warn"}`}>{it.state_label}</span></td>
          <td data-label="Пояснение">{it.remark || "—"}</td>
          <td data-label=""><div className="row"><button className="btn ghost" onClick={() => upd(it, "ready")}>Готово</button><button className="btn ghost" onClick={() => upd(it, "dropped")}>Не требуется</button></div></td></tr>)}</tbody></table>
      <div className="row"><button className="btn ghost" onClick={add}>+ позиция</button><NoticeButton c={c} onChange={onChange} /></div>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
    </div>;
  }
  return null;
}

function NoticeButton({ c, onChange }: { c: S3Case; onChange: (c: HrCase) => void }) {
  const [msg, setMsg] = useState("");
  const go = async () => {
    const on = await askPrompt("Дата уведомления СФР о невозможности представить в срок (ГГГГ-ММ-ДД):", todayIso(), { title: "Уведомление в СФР", required: true });
    if (!on) return;
    const to = await askPrompt("Новый срок, если СФР его установил (ГГГГ-ММ-ДД, можно пусто):", "", { title: "Уведомление в СФР" });
    const ref = await askPrompt("Номер или способ (ТКС, письмо):", "", { title: "Уведомление в СФР" });
    try { onChange(await api.post<HrCase>(`/api/hr/ops/cases/${c.id}/sfr-notice`, { version: c.version, notice_on: on, extended_to: to || null, ref: ref || "" })); notifySaved(() => undefined, "Уведомление записано"); }
    catch (x) { setMsg(err(x)); }
  };
  return <>{c.sfr?.notice_due && !c.sfr.notice_on && <span className="muted">уведомить до {fmtDate(c.sfr.notice_due)}</span>}
    <button className="btn ghost" onClick={go}>Уведомление о невозможности в срок</button>{msg && <span className="alert bad" role="alert">{msg}</span>}</>;
}

/* ───────── формы создания */

type Opt = { id: string; name: string };

export function SfrForm({ employers, onDone }: { employers: Opt[]; onDone: (c: HrCase | null) => void }) {
  const [f, setF] = useState({ employer_id: employers[0]?.id || "", kind: "docs", req_no: "", req_date: todayIso(), channel: "tks", posted_on: "", received_on: todayIso(), subject: "", items: "" });
  const [msg, setMsg] = useState("");
  const save = async () => {
    setMsg("");
    try {
      onDone(await api.postIdem<HrCase>("/api/hr/ops/sfr", { ...f, posted_on: f.posted_on || null, received_on: f.received_on || null,
        items: f.items.split("\n").map((x) => x.trim()).filter(Boolean) }, newKey()));
    } catch (x) { setMsg(err(x)); }
  };
  return (
    <section className="card hr-form"><h3>Требование СФР</h3>
      <div className="row hr-filters">
        <label className="f">Работодатель<select value={f.employer_id} onChange={(x) => setF({ ...f, employer_id: x.target.value })}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
        <label className="f">Вид<select value={f.kind} onChange={(x) => setF({ ...f, kind: x.target.value })}><option value="docs">представление документов</option>
          <option value="efs_fix">пояснения / исправления ЕФС-1</option><option value="sick">пособия и ЭЛН</option><option value="other">другое</option></select></label>
        <label className="f">№ требования<input value={f.req_no} maxLength={64} onChange={(x) => setF({ ...f, req_no: x.target.value })} /></label>
        <label className="f">Дата требования<input type="date" value={f.req_date} onChange={(x) => setF({ ...f, req_date: x.target.value })} /></label>
        <label className="f">Получено<select value={f.channel} onChange={(x) => setF({ ...f, channel: x.target.value, received_on: x.target.value === "mail" ? "" : f.received_on })}>
          <option value="tks">по ТКС</option><option value="mail">заказным письмом</option><option value="personal">лично под подпись</option></select></label>
        {f.channel === "mail" && <label className="f">Дата отправки письма<input type="date" value={f.posted_on} onChange={(x) => setF({ ...f, posted_on: x.target.value })} /></label>}
        <label className="f">Дата получения{f.channel === "mail" ? " (пусто — расчётно)" : ""}<input type="date" value={f.received_on} onChange={(x) => setF({ ...f, received_on: x.target.value })} /></label>
      </div>
      <label className="f hr-wide">Предмет<input value={f.subject} onChange={(x) => setF({ ...f, subject: x.target.value })} /></label>
      <label className="f hr-wide">Что запрошено — по строке на позицию<textarea rows={3} value={f.items} onChange={(x) => setF({ ...f, items: x.target.value })} /></label>
      {f.kind === "sick" && <p className="muted">Требование по пособиям видят только бухгалтер по зарплате, ЗГД и ФД.</p>}
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      <div className="row"><button className="btn primary" onClick={save}>Зарегистрировать</button><button className="btn ghost" onClick={() => onDone(null)}>Отмена</button></div>
    </section>);
}

/* ───────── рабочий день: увольнения без дела */

export function MissingTerminations({ me, onOpen }: { me: Me; onOpen: (id: string) => void }) {
  const [rows, setRows] = useState<{ event_id: string; employee: string; last_day: string }[]>([]);
  const [msg, setMsg] = useState("");
  useEffect(() => { api.get<{ items: typeof rows }>("/api/hr/ops/terminations/missing").then((r) => setRows(r.items)).catch(() => setRows([])); }, []);
  if (rows.length === 0) return null;
  const open = async (id: string) => {
    try { const c = await api.postIdem<HrCase>("/api/hr/ops/terminations", { event_id: id }, newKey()); onOpen(c.id); } catch (x) { setMsg(err(x)); }
  };
  return <section className="card hr-day-list"><h3>Увольнения без дела <span className="muted">{rows.length}</span></h3>
    <p className="muted">Например, загружены из ЗУП. Окончательный расчёт и трудовая книжка — в день увольнения.</p>
    <ul>{rows.map((r) => <li key={r.event_id}><b>{r.employee}</b> <span className="muted">последний день {fmtDate(r.last_day)}</span>
      {can(me, "hr_cases", 2) && <button className="btn ghost" onClick={() => open(r.event_id)}>Открыть дело</button>}</li>)}</ul>
    {msg && <div className="alert bad" role="alert">{msg}</div>}</section>;
}

/* ───────── раздел «График отпусков» */

export function VacationSchedules({ me, employers }: { me: Me; employers: Opt[] }) {
  const [sid, setSid] = useQueryParam("vs");
  const [emp, setEmp] = useState(employers[0]?.id || "");
  const [year, setYear] = useState(new Date().getFullYear() + 1);
  const [rows, setRows] = useState<Schedule[] | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.get<{ items: Schedule[] }>(`/api/hr/ops/vacation-schedules?employer_id=${emp}&year=${year}`).then((r) => setRows(r.items)).catch((x) => setMsg(err(x)));
  useEffect(() => { if (!sid) load(); }, [emp, year, sid]);
  const edit = can(me, "hr_cases", 2);
  if (sid) return <ScheduleCard id={sid} me={me} onBack={() => setSid(null)} onOpen={(x) => setSid(x)} />;
  const create = async () => {
    setMsg("");
    try { const c = await api.postIdem<HrCase & { schedule: Schedule }>("/api/hr/ops/vacation-schedules", { employer_id: emp, year }, newKey()); setSid(c.schedule.id); }
    catch (x) { setMsg(err(x)); }
  };
  return (
    <div className="hr-cases">
      <div className="row hr-filters">
        <label className="f">Работодатель<select value={emp} onChange={(x) => setEmp(x.target.value)}>{employers.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
        <label className="f">Год<input type="number" value={year} onChange={(x) => setYear(Number(x.target.value))} /></label>
        {edit && rows && !rows.some((r) => r.status !== "cancelled") && <button className="btn primary" onClick={create}>Начать график на {year} год</button>}
      </div>
      <p className="muted">График утверждается приказом не позднее чем за две недели до нового года (ст. 123 ТК). Утверждённая версия не меняется — изменения вносятся новой версией с причиной.</p>
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      {!rows ? <Loading /> : rows.length === 0 ? <Empty title={`Графика на ${year} год нет`} hint={edit ? "Начните график: сбор пожеланий → проект → согласование → приказ → ознакомление." : "График ведут бухгалтер по зарплате, ЗГД и ФД."} /> : (
        <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Версия</th><th>Статус</th><th>Строк</th><th>Согласовано</th><th>Ознакомлены</th><th>Приказ</th><th>Автор</th></tr></thead>
          <tbody>{rows.map((s) => <tr key={s.id} className="hr-row" onClick={() => setSid(s.id)}>
            <td className="pc-name"><b>{s.year} · v{s.version_no}</b> <span className="muted">{s.number}</span>{s.reason && <div className="pc-sub">{s.reason}</div>}</td>
            <td data-label="Статус"><span className={`badge ${STATUS_TONE[s.status]}`}>{s.status_label}</span></td>
            <td data-label="Строк">{s.items_total}</td><td data-label="Согласовано">{s.approved_items}</td><td data-label="Ознакомлены">{s.acked_items}</td>
            <td data-label="Приказ">{s.order ? `${s.order.number || "черновик"}${s.order.signed_on ? ` от ${fmtDate(s.order.signed_on)}` : ""}` : "—"}</td>
            <td data-label="Автор">{s.author}</td></tr>)}</tbody>
        </table>)}
    </div>);
}

function ScheduleCard({ id, me, onBack, onOpen }: { id: string; me: Me; onBack: () => void; onOpen: (id: string) => void }) {
  const [s, setS] = useState<Schedule | null>(null);
  const [c, setC] = useState<HrCase | null>(null);
  const [msg, setMsg] = useState("");
  const [f, setF] = useState({ employment_id: "", date_from: "", date_to: "", wish_from: "", wish_to: "", wish_note: "", note: "" });
  const [editing, setEditing] = useState<PlanItem | null>(null);
  const load = () => api.get<Schedule>(`/api/hr/ops/vacation-schedules/${id}`).then((x) => { setS(x); api.get<HrCase>(`/api/hr/ops/cases/${x.case_id}`).then(setC).catch(() => setC(null)); }).catch((x) => setMsg(err(x)));
  useEffect(() => { load(); }, [id]);
  if (!s) return msg ? <ErrorState hint={msg} /> : <Loading />;
  const edit = can(me, "hr_cases", 2);
  const run = async (p: Promise<unknown>, ok: string) => { setMsg(""); try { await p; notifySaved(() => undefined, ok); load(); return true; } catch (x) { setMsg(err(x)); return false; } };
  const save = async () => {
    const body = { ...f, wish_from: f.wish_from || null, wish_to: f.wish_to || null };
    const ok = editing ? await run(api.patch(`/api/hr/ops/vacation-plan/${editing.id}`, { ...body, version: editing.version }), "Даты изменены")
      : await run(api.post(`/api/hr/ops/vacation-schedules/${s.id}/items`, body), "Часть отпуска добавлена");
    if (ok) { setEditing(null); setF({ ...f, date_from: "", date_to: "", wish_from: "", wish_to: "", wish_note: "", note: "" }); }
  };
  const remove = async (i: PlanItem) => {
    const why = await askPrompt("Убрать часть отпуска из проекта? Причина:", "", { title: i.employee, required: true });
    if (why) run(api.post(`/api/hr/ops/vacation-plan/${i.id}/remove`, { version: i.version, reason: why }), "Убрано");
  };
  const exclude = async (st: Staff) => {
    const why = st.excluded ? "" : await askPrompt("Почему сотрудник не включается в график (декрет, увольнение, приём в конце года)?", "", { title: st.employee, required: true });
    if (!st.excluded && !why) return;
    run(api.post(`/api/hr/ops/vacation-schedules/${s.id}/exclusion`, { version: s.version, employment_id: st.employment_id, reason: why }), st.excluded ? "Снова в графике" : "Исключён с причиной");
  };
  const ack = async (st: Staff) => {
    const on = await askPrompt("Дата ознакомления (ГГГГ-ММ-ДД):", todayIso(), { title: st.employee, required: true });
    if (!on) return;
    const ref = await askPrompt("Способ или номер (лист ознакомления, ЭКДО):", "лист ознакомления", { title: st.employee, required: true });
    if (ref) run(api.post(`/api/hr/ops/vacation-schedules/${s.id}/ack`, { version: s.version, employment_id: st.employment_id, ack_on: on, ack_ref: ref }), "Ознакомление отмечено");
  };
  const decide = async (i: PlanItem, approve: boolean) => {
    const comment = approve ? "" : await askPrompt("Причина отказа:", "", { title: i.employee, required: true });
    if (!approve && !comment) return;
    const memo = i.i_approve ? "" : await askPrompt(`Согласование за руководителя (${i.approver}) — номер служебной записки:`, "", { title: i.employee, required: true });
    if (!i.i_approve && !memo) return;
    run(api.post(`/api/hr/ops/vacation-plan/${i.id}/decision`, { version: i.version, approve, comment: comment || "", ext_no: memo || "", ext_date: memo ? todayIso() : null }), approve ? "Согласовано" : "Отказ записан");
  };
  const revise = async () => {
    const why = await askPrompt("Причина изменения утверждённого графика:", "", { title: `График ${s.year}`, required: true });
    if (!why) return;
    try { const r = await api.postIdem<HrCase & { schedule: Schedule }>(`/api/hr/ops/vacation-schedules/${s.id}/revise`, { version: s.version, reason: why }, newKey()); onOpen(r.schedule.id); }
    catch (x) { setMsg(err(x)); }
  };
  const items = s.items || [];
  const step = c?.status === "open" ? c.step : "";
  const ackOf = (st: Staff) => items.filter((i) => i.employment_id === st.employment_id);
  return (
    <div className="hr-case">
      <div className="row"><button className="btn ghost" onClick={onBack}>← к графикам</button></div>
      <div className="page-head"><h2>График отпусков на {s.year} год · версия {s.version_no}</h2><span className={`badge ${STATUS_TONE[s.status]}`}>{s.status_label}</span>
        <a className="hr-name" href={`/hr?tab=cases&case=${s.case_id}`}>{s.number}{c?.step_title ? ` · шаг «${c.step_title}»` : ""}</a></div>
      {s.reason && <p className="muted">Причина изменения: {s.reason}</p>}
      {s.order && <p className="muted">Приказ {s.order.number || "черновик"}{s.order.signed_on ? ` от ${fmtDate(s.order.signed_on)}` : ""} — {s.order.status === "draft" ? "черновик в Канцелярии" : s.order.status}</p>}
      {((edit && s.status === "approved") || s.parent_id) && <div className="row">
        {edit && s.status === "approved" && <button className="btn secondary" onClick={revise}>Новая версия (изменение графика)</button>}
        {s.parent_id && <button className="btn ghost" onClick={() => onOpen(s.parent_id!)}>Предыдущая версия</button>}
      </div>}
      {msg && <div className="alert bad" role="alert">{msg}</div>}
      {edit && s.can_edit && <section className="card hr-form"><h3>{editing ? `Изменить даты: ${editing.employee}` : "Часть отпуска"}</h3>
        <div className="row hr-filters">
          {!editing && <label className="f">Сотрудник<select value={f.employment_id} onChange={(x) => setF({ ...f, employment_id: x.target.value })}><option value="">— выберите —</option>
            {(s.staff || []).filter((x) => !x.excluded).map((x) => <option key={x.employment_id} value={x.employment_id}>{x.employee}</option>)}</select></label>}
          <label className="f">Пожелание с<input type="date" value={f.wish_from} onChange={(x) => setF({ ...f, wish_from: x.target.value })} /></label>
          <label className="f">по<input type="date" value={f.wish_to} onChange={(x) => setF({ ...f, wish_to: x.target.value })} /></label>
          <label className="f">План с<input type="date" value={f.date_from} onChange={(x) => setF({ ...f, date_from: x.target.value })} /></label>
          <label className="f">по<input type="date" value={f.date_to} onChange={(x) => setF({ ...f, date_to: x.target.value })} /></label>
          <label className="f">Примечание<input value={f.note} onChange={(x) => setF({ ...f, note: x.target.value })} /></label>
        </div>
        <div className="row"><button className="btn primary" disabled={!f.date_from || !f.date_to || (!editing && !f.employment_id)} onClick={save}>{editing ? "Сохранить даты" : "Добавить"}</button>
          {editing && <button className="btn ghost" onClick={() => setEditing(null)}>Отмена</button>}
          <span className="muted">Дни считаются без нерабочих праздников; пересечения CRM не допускает; новые даты — согласование и ознакомление заново.</span></div>
      </section>}
      {items.length === 0 ? <Empty title="Частей отпуска нет" hint="Внесите пожелания и плановые даты сотрудников." /> : (
        <table className="pc-table nv-cards hr-table">
          <thead><tr><th>Сотрудник</th><th>Пожелание</th><th>План</th><th>Дней</th><th>Согласование</th><th>Ознакомление</th>{s.status === "approved" && <th>Использование</th>}<th /></tr></thead>
          <tbody>{items.map((i) => <tr key={i.id}>
            <td className="pc-name"><b>{i.employee}</b> <span className="muted">{i.personnel_no}</span>{i.outside && <div><span className="badge bad">не работает в {s.year} году — уберите</span></div>}{i.note && <div className="pc-sub">{i.note}</div>}</td>
            <td data-label="Пожелание">{i.wish_from && i.wish_to ? range(i.wish_from, i.wish_to) : "—"}{i.wish_note && <div className="pc-sub">{i.wish_note}</div>}</td>
            <td data-label="План">{range(i.date_from, i.date_to)}{i.changed && <span className="badge warn">изменено</span>}{i.was && <div className="pc-sub">было {range(i.was.date_from, i.was.date_to)}</div>}</td>
            <td data-label="Дней">{i.days}</td>
            <td data-label="Согласование">{i.approved_at ? <span className={`badge ${i.approve_confirm === "crm" ? "info" : "warn"}`}>{i.approved_by} · {i.approve_confirm_label}</span>
              : i.reject_comment ? <span className="badge bad">отказ: {i.reject_comment}</span> : <span className="muted">ждёт: {i.approver}</span>}</td>
            <td data-label="Ознакомление">{i.ack_on ? <span className={`badge ${i.ack_confirm === "crm" ? "info" : "warn"}`}>{fmtDate(i.ack_on)} · {i.ack_confirm_label}</span>
              : <span className="muted">{i.has_login ? "лист в Канцелярии" : "без входа в CRM — вручную"}</span>}</td>
            {s.status === "approved" && <td data-label="Использование">{i.usage && <span className={`badge ${USAGE_TONE[i.usage.state]}`}>{i.usage.label}</span>}
              {i.usage?.notice_due && <div className="pc-sub">известить до {fmtDate(i.usage.notice_due)}</div>}</td>}
            <td data-label="">{edit && s.can_edit && <div className="row">
              <button className="btn ghost" onClick={() => { setEditing(i); setF({ ...f, employment_id: i.employment_id, date_from: i.date_from, date_to: i.date_to, wish_from: i.wish_from || "", wish_to: i.wish_to || "", wish_note: i.wish_note, note: i.note }); }}>Даты</button>
              <button className="btn ghost" onClick={() => remove(i)}>Убрать</button></div>}
              {step === "approve" && !i.approved_at && <div className="row"><button className="btn secondary" onClick={() => decide(i, true)}>Согласовать</button><button className="btn ghost" onClick={() => decide(i, false)}>Отказать</button></div>}</td>
          </tr>)}</tbody>
        </table>)}
      {(s.staff || []).length > 0 && <section className="card"><h3>Сотрудники года <span className="muted">{(s.staff || []).length}</span></h3>
        <ul className="hr-hist">{(s.staff || []).map((st) => <li key={st.employment_id}><b>{st.employee}</b>{" "}
          {st.excluded ? <span className="badge">не в графике: {st.excluded}</span> : st.in_schedule ? <span className="badge ok">в графике</span> : <span className="badge warn">нет дат</span>}
          {edit && s.can_edit && !st.in_schedule && <button className="btn ghost" onClick={() => exclude(st)}>{st.excluded ? "Вернуть в график" : "Не включать (с причиной)"}</button>}
          {edit && step === "ack" && ackOf(st).some((i) => !i.ack_on) && <button className="btn ghost" onClick={() => ack(st)}>Отметить ознакомление</button>}</li>)}</ul></section>}
      {s.deviations && s.deviations.length > 0 && <section className="card"><h3>Отпуска вне графика <span className="muted">{s.deviations.length}</span></h3>
        <ul>{s.deviations.map((d) => <li key={d.absence_id}><b>{d.employee}</b> {range(d.date_from, d.date_to)} {d.case_id && <a className="hr-name" href={`/hr?tab=cases&case=${d.case_id}`}>{d.number}</a>}
          <span className={`badge ${d.approved ? "ok" : "warn"}`}>{d.approved ? "отклонение согласовано" : "ждёт согласования руководителя"}</span></li>)}</ul></section>}
    </div>);
}

/* ───────── карточка сотрудника: плановые отпуска */

export function EmployeePlan({ employeeId, me }: { employeeId: string; me: Me }) {
  const [rows, setRows] = useState<PlanItem[] | null>(null);
  useEffect(() => { if (can(me, "hr_cases")) api.get<{ items: PlanItem[] }>(`/api/hr/ops/vacation-plan?employee_id=${employeeId}`).then((r) => setRows(r.items)).catch(() => setRows([])); }, [employeeId]);
  if (!rows || rows.length === 0) return null;
  return <section className="card"><h3>Плановые отпуска по графику</h3>
    <ul>{rows.map((i) => <li key={i.id}><b>{range(i.date_from, i.date_to)}</b> · {i.days} дн. <span className="muted">график {i.year}, v{i.version_no}</span>{" "}
      {i.usage && <span className={`badge ${USAGE_TONE[i.usage.state]}`}>{i.usage.label}</span>}
      {i.ack_on ? <span className="badge ok">ознакомлен {fmtDate(i.ack_on)}</span> : <span className="badge warn">не ознакомлен</span>}
      {i.usage?.notice_due && i.usage.state !== "used" && <span className="muted"> известить до {fmtDate(i.usage.notice_due)}</span>}</li>)}</ul></section>;
}
