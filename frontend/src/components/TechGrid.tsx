import {useState, type KeyboardEvent} from "react";
import type {Position, GridRow} from "./TechnicalFlow";
import {api} from "../api";

type Edit = {key:string;factory?:string;proposal?:string;confirm?:string};
type Entry = {pid:string; revision:number; edit:Edit};
type Item = {p:Position;r:GridRow};
type Run = (task:()=>Promise<unknown>, message:string)=>Promise<void>;
const preference = "bh.tech.grid.compact";
const via = {phone:"Телефон",message:"Переписка",document:"Документ",meeting:"Встреча"};
const idOf = (p:Position,r:GridRow)=>JSON.stringify([p.id,p.revision,r.key]);

export function useGrid(base:string, run:Run, reload:()=>Promise<void>) {
  const [compact,setCompact]=useState(()=>{try{return localStorage.getItem(preference)==="1"}catch{return false}});
  const [channel,setChannel]=useState<keyof typeof via>("phone");
  const [pending,setPending]=useState<Record<string,Entry>>({});
  const [selected,select]=useState<Set<string>>(new Set());
  const count=Object.keys(pending).length;
  function entry(p:Position,r:GridRow):Entry {
    return pending[idOf(p,r)]||{pid:p.id,revision:p.revision,edit:{key:r.key}};
  }
  function change(p:Position,r:GridRow,field:"factory"|"proposal",value:string,original:string){
    const id=idOf(p,r), current=entry(p,r), edit={...current.edit};
    if(value===original) delete edit[field]; else edit[field]=value;
    const next={...pending};
    if(Object.keys(edit).length===1) delete next[id]; else next[id]={...current,edit};
    setPending(next);
  }
  function commit(confirm?:Item){
    const entries={...pending};
    if(confirm){
      const {p,r}=confirm, current=entry(p,r);
      entries[idOf(p,r)]={...current,edit:{...current.edit,confirm:channel}};
    }
    const groups=new Map<string,{pid:string;revision:number;edits:Edit[]}>();
    for(const {pid,revision,edit} of Object.values(entries)){
      const g=groups.get(pid)||{pid,revision,edits:[]};
      if(g.revision!==revision)return;
      g.edits.push(edit);
      groups.set(pid,g);
    }
    if(!groups.size)return;
    return run(async()=>{
      await api.post(base+"/batch/grid",Array.from(groups.values()));
      setPending({});select(new Set());
      await reload();
    },confirm?"Ответ завода подтверждён · "+via[channel]:"Изменения сохранены · "+count);
  }
  function move(e:KeyboardEvent<HTMLTextAreaElement>,field:string){
    if(e.key!=="Enter"||e.shiftKey||e.nativeEvent.isComposing)return;
    e.preventDefault();
    if(e.ctrlKey||e.metaKey){commit();return}
    const inputs=Array.from(e.currentTarget.closest("table")!.querySelectorAll<HTMLTextAreaElement>('textarea[data-grid="'+field+'"]'));
    const next=inputs[inputs.indexOf(e.currentTarget)+1];
    if(next){next.focus();next.select()}else if(count)commit();
  }
  function choose(items:Item[],on:boolean){
    const next=new Set(selected);
    for(const {p,r} of items){const k=idOf(p,r);if(on)next.add(k);else next.delete(k)}
    select(next);
  }
  const picked=({p,r}:Item)=>selected.has(idOf(p,r));
  return {count,compact,picked,choose,clear:()=>select(new Set()),
    dirty:(p:Position,r:GridRow)=>entry(p,r).edit.factory!==undefined,
    controls:(editable:boolean)=><div className="bhline tgControls">
      <label><input type="checkbox" role="switch" checked={compact} onChange={e=>{
        setCompact(e.target.checked);
        try{localStorage.setItem(preference,e.target.checked?"1":"0")}catch{/* Session only */}
      }}/> Компактный режим</label>
      {editable&&<label>Источник подтверждения <select value={channel} onChange={e=>setChannel(e.target.value as keyof typeof via)}>
        {Object.entries(via).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select></label>}
      {editable&&!compact&&<small>Enter ↓ · Shift + Enter перенос строки · Ctrl / ⌘ + Enter сохранить</small>}
    </div>,
    bar:count>0&&<div className="bhline tgSave">
      <b>Изменено строк: {count}</b>
      <button type="button" className="bhmain" onClick={()=>commit()}>Сохранить изменения</button>
      <button type="button" onClick={()=>setPending({})}>Отменить правки</button>
      <small>Правки не подтверждают ответ и не утверждают КП.</small>
    </div>,
    cell:(p:Position,r:GridRow,field:"factory"|"proposal",editable:boolean,director:boolean)=>{
      const factory=field==="factory", edit=entry(p,r).edit, a=r.answer;
      const answer=edit.factory??a?.value??"";
      const excluded=r.internal||r.blocked;
      const original=factory?a?.value||"":r.decision?.final||r.proposal_draft?.value||answer;
      const value=edit[field]??original;
      const writable=editable&&!excluded&&(!r.decision||(factory&&r.decision.kind==="alternative"))&&(factory||!r.derived);
      const confirmed=a?.confirmed&&edit.factory===undefined;
      const canConfirm=editable&&!excluded&&answer.trim()&&!confirmed&&
        (!r.decision||(r.decision.kind==="director"&&director)||(r.decision.kind==="alternative"&&edit.factory!==undefined))&&
        (edit.factory!==undefined||(a?.confirmation!=="Нет / 否"&&r.preliminary?.result!=="variants"));
      const custom=edit.proposal!==undefined?!!edit.proposal&&edit.proposal!==answer:!!r.proposal_draft;
      return <>
        {writable?<textarea data-grid={field} aria-label={(factory?"Ответ завода: ":"Предлагаем в КП: ")+r.name}
          maxLength={factory?4000:1000} placeholder={factory?"Ввести ответ":"Ввести для КП"} rows={compact?1:2}
          value={value} onKeyDown={e=>move(e,field)} onChange={e=>change(p,r,field,e.target.value,original)}/>
          :<span>{excluded&&!factory?"—":value||"—"}</span>}
        {factory?<>
          {canConfirm?<button type="button" className="tgConfirm" disabled={count>0&&!pending[idOf(p,r)]}
            title={"Источник: "+via[channel]} onClick={()=>commit({p,r})}>
            {r.decision?.kind==="director"?"Подтвердить и снять решение КП":count?"Сохранить правки и подтвердить строку":"Подтвердить"} · {via[channel]}
          </button>:!excluded&&<small>{confirmed?"Подтверждено"+(a?.checked_via?" · "+a.checked_via:""):
            a?.confirmation==="Нет / 否"?"Завод не подтвердил":answer?"Не подтверждено":"Нет ответа"}</small>}
        </>:!excluded&&<small>{r.offer?"Принято в КП":r.decision?"Вне КП":custom?"Черновик БХ":edit.proposal===""?"Вернётся ответ завода":answer?"По ответу завода · проект":"Нет значения"}
          {r.proposal_draft&&writable&&<button type="button" className="tgConfirm" onClick={()=>change(p,r,"proposal","",original)}>Сбросить черновик</button>}
        </small>}
      </>;
    }
  };
}
