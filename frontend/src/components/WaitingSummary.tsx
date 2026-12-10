import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";

/** D-318 (этап 5в): сводка «кто что ждёт» по сделке — от кого ждём, что, с какого числа и к какому сроку. */
type It = { kind: "task" | "deviation" | "factory"; title: string; since: string | null; due: string | null; overdue_days: number; waiting_days?: number | null; tab: string };
type Group = { key: string; who: string; role: string; items: It[]; overdue: number };
type Data = { groups: Group[]; total: number; overdue: number };

export default function WaitingSummary({ dealId, stamp, onOpen }: { dealId: string; stamp?: unknown; onOpen?: (tab: string) => boolean }) {
  const [d, setD] = useState<Data | null>(null);
  useEffect(() => { api.get<Data>(`/api/deals/${dealId}/waiting`).then(setD).catch(() => setD(null)); }, [dealId, stamp]);
  if (!d) return null;
  return (
    <div className="card wwt-card">
      <div className="section-head">
        <h2>Кто что ждёт{" "}
          {d.overdue > 0 ? <span className="badge bad">просрочено: {d.overdue}</span> : d.total > 0 && <span className="badge">открыто: {d.total}</span>}
        </h2>
      </div>
      {d.groups.length === 0 ? <p className="muted">По сделке никто ничего не ждёт: открытых задач, замечаний и запросов нет.</p> : (
        <div className="wwt-groups">{d.groups.map((g) => (
          <div key={g.key} className={"wwt-group" + (g.overdue ? " wwt-late" : "")}>
            <div className="wwt-who"><b>{g.who}</b>{g.role && g.role !== g.who && <span className="muted"> · {g.role}</span>}</div>
            <ul className="wwt-list">{g.items.map((i, n) => (
              <li key={n}>
                {i.tab && onOpen ? <button type="button" className="linkbtn" onClick={() => onOpen(i.tab)}>{i.title}</button> : <span>{i.title}</span>}
                <span className="muted wwt-when">
                  {i.kind === "factory" ? (i.since ? ` · запрос ${fmtDate(i.since)}${i.waiting_days ? `, ждём ${i.waiting_days} дн.` : ""}` : " · ждём ответа")
                    : i.due ? ` · срок ${fmtDate(i.due)}` : ""}
                </span>
                {i.overdue_days > 0 && <span className="badge bad"> просрочено {i.overdue_days} дн.</span>}
              </li>))}
            </ul>
          </div>))}
        </div>)}
    </div>
  );
}
