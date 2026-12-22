import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";
import { Empty, ErrorState, Loading } from "../States";

type Kind = "all" | "task" | "work_task" | "assignment" | "office";
type Entry = { key: string; source_type: Exclude<Kind,"all">; title: string; target_link: string; required_action: string;
  status: string; due_at: string | null; overdue: boolean; context: string; priority: string };
type Result = { items: Entry[]; total: number; counts: Partial<Record<Kind,number>>; generated_at: string };
const kinds: {key: Kind; title: string}[] = [
  {key:"all",title:"Все"}, {key:"task",title:"Сделки"}, {key:"work_task",title:"Задачи"},
  {key:"assignment",title:"Поручения"}, {key:"office",title:"Документы"},
];
const PAGE = 8;
const date = (d: string) => d.slice(8,10) + "." + d.slice(5,7);

export default function ActionQueue({ meId, heading = "Мои действия" }: { meId: string; heading?: string }) {
  const [kind,setKind] = useState<Kind>("all");
  const [offset,setOffset] = useState(0);
  const [result,setResult] = useState<Result|null>(null);
  const [error,setError] = useState("");
  const [refresh,setRefresh] = useState(0);
  useEffect(() => {
    let live = true;
    setError(""); setResult(null);
    api.get<Result>(`/api/workplace/actions?kind=${kind}&offset=${offset}&limit=${PAGE}`)
      .then(r => {
        if (!live) return;
        // A task can be closed or access revoked while the user is on the last page.
        // Rebase to the last available page rather than trapping the user in an empty result.
        const lastOffset = Math.max(0, Math.floor((r.total - 1) / PAGE) * PAGE);
        if (offset > lastOffset) { setOffset(lastOffset); return; }
        setResult(r);
      }).catch(e => { if (live) setError(String(e.message || e)); });
    return () => { live = false; };
  },[meId,kind,offset,refresh]);
  return <section className="card bh-action-queue" aria-label={heading}>
    <div className="bh-title"><h2>{heading}</h2><button type="button" onClick={()=>{setOffset(0);setRefresh(x=>x+1);}}>Обновить</button></div>
    <div className="bh-action-filter" role="group" aria-label="Виды действий">
      {kinds.map(k => <button key={k.key} type="button" aria-pressed={kind===k.key} onClick={()=>{setKind(k.key);setOffset(0);}}>
        {k.title}{result ? ` · ${result.counts[k.key] || 0}` : ""}
      </button>)}
    </div>
    <div className="bh-action-body" role="region" aria-label="Список действий" tabIndex={0}>
    {error ? <ErrorState hint={error} onRetry={()=>setRefresh(x=>x+1)}/> : !result ? <Loading text="Загрузка очереди…"/> :
      result.items.length ? <ul className="bh-action-list">{result.items.map(x=><li key={x.key}>
        <div><Link to={x.target_link}><strong>{x.title}</strong></Link><small>{x.context || kinds.find(k=>k.key===x.source_type)?.title} · {x.required_action}</small></div>
        <span className={x.overdue?"bad":""}>{x.due_at ? (x.overdue?"Просрочено · ":"до ")+date(x.due_at) : "Без срока"}</span>
      </li>)}</ul> : <Empty card={false} title="Нет действий в этом разделе"/>}
    </div>
    {result && result.total>PAGE && <div className="bh-action-pager">
      <button className="btn ghost" disabled={offset===0} onClick={()=>setOffset(x=>Math.max(0,x-PAGE))}>Назад</button>
      <span>{offset+1}–{Math.min(offset+PAGE,result.total)} из {result.total}</span>
      <button className="btn ghost" disabled={offset+PAGE>=result.total} onClick={()=>setOffset(x=>x+PAGE)}>Далее</button>
    </div>}
  </section>;
}
