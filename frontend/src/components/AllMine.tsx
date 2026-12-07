import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Empty, Loading } from "./States";

// D-301: «Все мои» — один список того, что ждёт сотрудника: задачи (мне и свои), поручения мне, задачи по сделкам.
// Только чтение и группировка: каждый элемент открывается на своей вкладке со своими правилами.

type Row = { key: string; type: "task" | "asg" | "deal"; title: string; sub: string; due: string | null; days: number | null; overdue: boolean; url: string };
const TYPE = { task: "Задача", asg: "Поручение", deal: "По сделке" } as const;
const ddmm = (iso: string | null) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}` : "—");
const daysTo = (iso: string | null) => { if (!iso) return null; const t = new Date(); t.setHours(0, 0, 0, 0); return Math.round((new Date(`${iso}T00:00:00`).getTime() - t.getTime()) / 86400000); };

type WT = { id: string; seq: number; title: string; kind: string; status: string; due_on: string | null; days_left: number | null; overdue: boolean; project: string; author: string };
type Asg = { id: string; number: string; title: string; due_on: string | null; overdue: boolean; status_title: string; author: string };
type DT = { id: string; title: string; due: string | null; days_left: number | null; overdue: boolean; deal_id: string | null; deal_number: string | null; client_name?: string; tab?: string; url?: string };

export default function AllMine() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [type, setType] = useState<"" | Row["type"]>("");
  const [when, setWhen] = useState<"" | "overdue" | "today" | "week">("");
  useEffect(() => {
    Promise.all([
      api.get<{ items: WT[] }>("/api/work-tasks").then((r) => r.items).catch(() => [] as WT[]),
      api.get<{ items: Asg[] }>("/api/management/assignments?scope=mine&status=open").then((r) => r.items).catch(() => [] as Asg[]),
      api.get<DT[]>("/api/tasks/my").catch(() => [] as DT[]),
    ]).then(([w, a, d]) => {
      const out: Row[] = [];
      w.filter((t) => ["new", "in_progress", "waiting"].includes(t.status) && (t.kind === "to_me" || t.kind === "own")).forEach((t) => out.push({
        key: `t${t.id}`, type: "task", title: `№${t.seq} ${t.title}`, sub: [t.kind === "to_me" ? `от ${t.author}` : "своя", t.project].filter(Boolean).join(" · "),
        due: t.due_on, days: t.days_left, overdue: t.overdue, url: `/tasks?t=${t.id}` }));
      a.forEach((x) => out.push({ key: `a${x.id}`, type: "asg", title: `${x.number}: ${x.title}`, sub: [x.status_title, x.author && `от ${x.author}`].filter(Boolean).join(" · "),
        due: x.due_on, days: daysTo(x.due_on), overdue: x.overdue, url: `/assignments?open=${x.id}` }));
      d.forEach((x) => out.push({ key: `d${x.id}`, type: "deal", title: x.title, sub: [x.deal_number, x.client_name].filter(Boolean).join(" · "),
        due: x.due ? x.due.slice(0, 10) : null, days: x.days_left ?? daysTo(x.due ? x.due.slice(0, 10) : null), overdue: !!x.overdue,
        url: x.url || (x.deal_id ? `/deals/${x.deal_id}${x.tab && x.tab !== "main" ? `?tab=${x.tab}` : ""}` : "/tasks?s=deals") }));
      out.sort((p, q) => (p.days ?? 9999) - (q.days ?? 9999));
      setRows(out);
    });
  }, []);
  const list = useMemo(() => (rows || []).filter((r) => (!type || r.type === type) && (!when
    || (when === "overdue" ? r.overdue : when === "today" ? r.days !== null && r.days <= 0 : r.days !== null && r.days <= 7))), [rows, type, when]);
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
          {([["", "Любой срок"], ["overdue", "Просрочено"], ["today", "На сегодня"], ["week", "На неделю"]] as const).map(([k, t]) => <button key={k} className={when === k ? "cur" : ""} aria-pressed={when === k} onClick={() => setWhen(k)}>{t}</button>)}
        </div>
      </div>
      {!list.length ? <Empty title="Ничего не ждёт." /> : (
        <ul className="wt-list">{list.map((r) => (
          <li key={r.key} className={`wt-row ${r.overdue ? "late" : ""}`}>
            <span className={`wt-type t-${r.type}`}>{TYPE[r.type]}</span>
            <Link to={r.url} className="wt-row-main"><span className="wt-title">{r.title}</span>{r.sub && <span className="wt-sub">{r.sub}</span>}</Link>
            <span className={`wt-due ${r.overdue ? "bad" : r.days === 0 ? "warn" : ""}`}>{r.overdue && r.days !== null ? `${ddmm(r.due)} · ${-r.days} дн.` : ddmm(r.due)}</span>
          </li>))}</ul>)}
    </div>);
}
