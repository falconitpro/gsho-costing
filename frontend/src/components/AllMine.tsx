import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { askPrompt } from "./Dialogs";
import { Empty, Loading } from "./States";

// D-301: «Все мои» — один список того, что ждёт сотрудника: задачи (мне и свои), поручения мне, задачи по сделкам.
// Только чтение и группировка: каждый элемент открывается на своей вкладке со своими правилами.

type Row = { key: string; type: "task" | "asg" | "deal"; title: string; sub: string; due: string | null; days: number | null; overdue: boolean; url: string;
  check?: "work" | "step" | "in_deal"; id?: string; done?: boolean; fresh?: boolean };
const TYPE = { task: "Задача", asg: "Поручение", deal: "По сделке" } as const;
const ddmm = (iso: string | null) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}` : "—");
const daysTo = (iso: string | null) => { if (!iso) return null; const t = new Date(); t.setHours(0, 0, 0, 0); return Math.round((new Date(`${iso}T00:00:00`).getTime() - t.getTime()) / 86400000); };

type WT = { id: string; seq: number; title: string; kind: string; status: string; due_on: string | null; days_left: number | null; overdue: boolean; project: string; author: string; created_at: string | null };
type Asg = { id: string; number: string; title: string; due_on: string | null; overdue: boolean; status_title: string; author: string };
type DT = { id: string; title: string; due: string | null; days_left: number | null; overdue: boolean; deal_id: string | null; deal_number: string | null; client_name?: string; tab?: string; url?: string;
  kind?: string; can_close?: boolean; closes_in_deal?: boolean };

export default function AllMine() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [msg, setMsg] = useState("");
  const mark = (r: Row, done: boolean) => setRows((xs) => (xs || []).map((x) => (x.key === r.key ? { ...x, done } : x)));
  const tick = async (r: Row) => {
    setMsg("");
    if (r.check === "work") {
      mark(r, !r.done);
      api.patch(`/api/work-tasks/${r.id}`, { status: r.done ? "new" : "done" }).catch((e) => { mark(r, !!r.done); setMsg((e as Error).message); });
      return;
    }
    if (r.check === "step" && !r.done) {
      const c = await askPrompt(`Шаг сделки «${r.title}» сделан вне системы? Что сделано (например, «согласовано по телефону»):`, "");
      if (c === null) return;
      api.post(`/api/tasks/${r.id}/done`, { comment: c }).then(() => mark(r, true)).catch((e) => setMsg((e as Error).message));
    }
  };
  const [type, setType] = useState<"" | Row["type"]>("");
  const [when, setWhen] = useState<"" | "overdue" | "today" | "week">("today");   // D-305: по умолчанию «Сегодня», просроченные — отдельно
  useEffect(() => {
    Promise.all([
      api.get<{ items: WT[] }>("/api/work-tasks").then((r) => r.items).catch(() => [] as WT[]),
      api.get<{ items: Asg[] }>("/api/management/assignments?scope=mine&status=open").then((r) => r.items).catch(() => [] as Asg[]),
      api.get<DT[]>("/api/tasks/my").catch(() => [] as DT[]),
    ]).then(([w, a, d]) => {
      const out: Row[] = [];
      w.filter((t) => ["new", "in_progress", "waiting"].includes(t.status) && (t.kind === "to_me" || t.kind === "own")).forEach((t) => out.push({
        key: `t${t.id}`, type: "task", title: `№${t.seq} ${t.title}`, sub: [t.kind === "to_me" ? `от ${t.author}` : "своя", t.project].filter(Boolean).join(" · "),
        due: t.due_on, days: t.days_left, overdue: t.overdue, url: `/tasks?t=${t.id}`, check: "work", id: t.id,
        fresh: t.status === "new" && !!t.created_at && Date.now() - new Date(t.created_at).getTime() < 86400000 }));   // D-304: новая без срока — в «Сегодня»
      a.forEach((x) => out.push({ key: `a${x.id}`, type: "asg", title: `${x.number}: ${x.title}`, sub: [x.status_title, x.author && `от ${x.author}`].filter(Boolean).join(" · "),
        due: x.due_on, days: daysTo(x.due_on), overdue: x.overdue, url: `/assignments?open=${x.id}` }));
      d.forEach((x) => out.push({ key: `d${x.id}`, type: "deal", title: x.title, sub: [x.deal_number, x.client_name].filter(Boolean).join(" · "),
        due: x.due ? x.due.slice(0, 10) : null, days: x.days_left ?? daysTo(x.due ? x.due.slice(0, 10) : null), overdue: !!x.overdue,
        url: x.url || (x.deal_id ? `/deals/${x.deal_id}${x.tab && x.tab !== "main" ? `?tab=${x.tab}` : ""}` : "/tasks?s=deals"),
        // D-303: шаг сделки — галочка, как «✓ Выполнено» на вкладке «По сделкам» (с комментарием); согласования — только в сделке
        check: x.kind ? undefined : x.closes_in_deal ? "in_deal" : x.can_close ? "step" : undefined, id: x.id }));
      out.sort((p, q) => (p.days ?? 9999) - (q.days ?? 9999));
      setRows(out);
    });
  }, []);
  const list = useMemo(() => (rows || []).filter((r) => (!type || r.type === type) && (when === "overdue" ? r.overdue
    : !r.overdue && (!when || (when === "today" ? r.days === 0 || (r.days === null && !!r.fresh) : r.days !== null && r.days <= 7)))), [rows, type, when]);
  const lateN = (rows || []).filter((r) => r.overdue && (!type || r.type === type)).length;
  const n = (t: Row["type"]) => (rows || []).filter((r) => r.type === t).length;
  if (rows === null) return <Loading p />;
  return (
    <div className="wt">
      <div className="wt-head">
        <div className="wt-views" role="group" aria-label="Тип">
          <button className={!type ? "cur" : ""} aria-pressed={!type} onClick={() => setType("")}>Все<em>{rows.length}</em></button>
          {(["task", "asg", "deal"] as const).map((t) => <button key={t} className={type === t ? "cur" : ""} aria-pressed={type === t} onClick={() => setType(t)}>{t === "task" ? "Задачи" : t === "asg" ? "Поручения" : "По сделкам"}<em>{n(t)}</em></button>)}
        </div>
        <div className="wt-views" role="group" aria-label="Срок">
          {([["today", "Сегодня"], ["overdue", "Просроченные"], ["week", "На неделю"], ["", "Все сроки"]] as const).map(([k, t]) => <button key={k} className={`${when === k ? "cur" : ""}${k === "overdue" && lateN ? " late" : ""}`} aria-pressed={when === k} onClick={() => setWhen(k)}>{t}{k === "overdue" && lateN ? <em>{lateN}</em> : null}</button>)}
        </div>
      </div>
      {msg && <div className="alert error">{msg}</div>}
      {!list.length ? <Empty title={when === "today" ? "На сегодня ничего нет." : when === "overdue" ? "Просроченного нет." : "Ничего не ждёт."} /> : (
        <ul className="wt-list">{list.map((r) => (
          <li key={r.key} className={`wt-row ${r.overdue && !r.done ? "late" : ""} ${r.done ? "done" : ""}`}>
            {r.check === "work" || r.check === "step"
              ? <button type="button" className={`wt-check${r.done ? " on" : ""}`} disabled={r.check === "step" && r.done} onClick={() => tick(r)} aria-pressed={!!r.done}
                  aria-label={r.done ? `Выполнено: ${r.title}` : `Отметить выполненным: ${r.title}`} title={r.check === "step" ? "Шаг сделан вне системы — отметить с комментарием" : "Отметить выполненной"}>
                  <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 10.5l3.2 3.2L15 7" /></svg></button>
              : <span className="wt-check-gap" aria-hidden="true" />}
            <span className={`wt-type t-${r.type}`}>{TYPE[r.type]}</span>
            <Link to={r.url} className="wt-row-main"><span className="wt-title">{r.title}</span>
              <span className="wt-sub">{[r.sub, r.check === "in_deal" ? "закрывается в сделке" : ""].filter(Boolean).join(" · ")}</span></Link>
            <span className={`wt-due ${r.overdue ? "bad" : r.days === 0 ? "warn" : ""}`}>{r.overdue && r.days !== null ? `${ddmm(r.due)} · ${-r.days} дн.` : ddmm(r.due)}</span>
          </li>))}</ul>)}
    </div>);
}
