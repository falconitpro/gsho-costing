import { useState } from "react";
import { api } from "../api";

type Group = {line:number; qty:number; label:string; planned_delivery:string|null; service_hours:number|null};
export type GroupPlan = {snapshot:string;revision:number;editable:boolean;lines:{n:number;designation:string;qty:number}[];groups:Group[]};

export default function MachineGroups({dealId,plan}:{dealId:string;plan:GroupPlan}) {
  const [base,setBase]=useState(plan);
  const [rows,setRows]=useState<Group[]>(plan.groups.length ? plan.groups : plan.lines.map(l=>({line:l.n,qty:l.qty,label:"Партия 1",planned_delivery:null,service_hours:null})));
  const [reason,setReason]=useState(""), [msg,setMsg]=useState(""), [busy,setBusy]=useState(false);
  const editable=plan.editable && !busy;
  const patch=(i:number,change:Partial<Group>)=>setRows(rows.map((r,j)=>i===j?{...r,...change}:r));
  const total=(n:number)=>rows.filter(r=>r.line===n).reduce((s,r)=>s+r.qty,0);
  async function save(){
    setBusy(true);setMsg("");
    try {
      const saved=await api.put<GroupPlan>(`/api/deals/${dealId}/execution/machine-groups`,{snapshot:base.snapshot,revision:base.revision,groups:rows,reason});
      setBase(saved);setRows(saved.groups);setReason("");setMsg("Распределение сохранено.");
    } catch(e){setMsg((e as Error).message)} finally{setBusy(false)}
  }
  return <section className="card"><h2>Группы поставки по принятому КП</h2>
    <p>Внутренний план, версия {base.revision}. Даты и сервис по группам не изменяют договор, скидки или платежи.</p>
    {base.revision===0 && <p>Распределение ещё не сохранено.</p>}
    {plan.lines.map(l=><fieldset key={l.n} disabled={!editable}>
      <legend>Строка {l.n}: {l.designation} · распределено {total(l.n)} из {l.qty} шт.</legend>
      {rows.map((r,i)=>r.line!==l.n?null:<div className="row" key={i} style={{flexWrap:"wrap"}}>
        <label className="f">Группа<input maxLength={100} value={r.label} onChange={e=>patch(i,{label:e.target.value})}/></label>
        <label className="f">Машин<input type="number" min={1} max={l.qty} value={r.qty||""} onChange={e=>patch(i,{qty:Number(e.target.value)})}/></label>
        <label className="f">План поставки<input type="date" value={r.planned_delivery||""} onChange={e=>patch(i,{planned_delivery:e.target.value||null})}/></label>
        <label className="f">Сервис, м·ч<input type="number" min={0} placeholder="Не определён" value={r.service_hours??""} onChange={e=>patch(i,{service_hours:e.target.value===""?null:Number(e.target.value)})}/></label>
        {editable && <button className="btn ghost" onClick={()=>setRows(rows.filter((_,j)=>i!==j))}>Убрать группу</button>}
      </div>)}
      {editable && <button className="btn secondary" onClick={()=>setRows([...rows,{line:l.n,qty:Math.max(1,l.qty-total(l.n)),label:"",planned_delivery:null,service_hours:null}])}>Добавить группу</button>}
    </fieldset>)}
    {editable && <label className="f">Основание распределения<input value={reason} maxLength={500} onChange={e=>setReason(e.target.value)}/></label>}
    {plan.editable && <button className="btn" disabled={!editable||reason.trim().length<3||plan.lines.some(l=>total(l.n)!==l.qty)||rows.some(r=>r.qty<1||!r.label.trim())} onClick={save}>Сохранить распределение</button>}
    {msg && <p role="status">{msg}</p>}
  </section>;
}
