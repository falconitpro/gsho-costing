import {useState} from "react";
import {api} from "../api";

const lanes={diff:"Отклонения",conflict:"Противоречия",ask:"Уточнить у завода",suggest:"Проверить разбор",ready:"Готово"};
type Lane=keyof typeof lanes;
type Link={name:string;key:string;section:string;requirement:string;value:string;converted:string;decision:string;confirmed:boolean};
export type Fact={id:string;name:string;value:string;lane:Lane|"existing";reason:string;links:Link[];parts:[string,string][];saved?:string[]};
type Item={key:string;fact?:Fact;source:string;title:string;before:string;state:string;reason:string};
type Packet={p:{id:string;model:string};d:{token:string;revision:number;fields:Item[];undo:boolean}};
type Actions={base:string;blocked:boolean;run:(work:()=>Promise<unknown>,notice?:string)=>void;reload:()=>Promise<void>;inspect?:(name:string)=>void;chosen:(pid:string,key:string)=>boolean;toggle:(pid:string,keys:string[],checked:boolean)=>void};
type Group={f:Fact;items:Item[];packet:Packet};
const label=(lane:Fact["lane"])=>lane==="existing"?"suggest":lane;
const decision:Record<string,string>={director:"Решение руководителя",agreed:"Согласовано",accept:"Принято",local:"Доработка",reject:"Не принято",alternative:"Альтернатива",offer:"Только КП"};

function FactCard({group,actions}:{group:Group;actions:Actions}){
  const {f,items,packet:{p,d}}=group;
  const {base,blocked,run,reload,inspect}=actions;
  const [values,set]=useState(f.saved||f.parts.map(x=>x[1]));
  const [tip,show]=useState<{order:number[];tip:string;mapping?:[number,number][]}>();
  const payload={revision:d.revision,token:d.token,fact:f.id};
  const save=(v:string[])=>run(async()=>{
    await api.post(base+"/"+p.id+"/fact-note",{...payload,values:v});
    await reload();
  },v.length?"Черновик разнесения сохранён. Ответ завода и визы не изменены.":"Черновик удалён. Исходные ответы сохранены.");
  const canEdit=f.parts.length>0&&(f.lane==="suggest"||f.lane==="ask");
  const keys=items.filter(x=>x.state==="draft").map(x=>x.key);
  const chosen=keys.filter(k=>actions.chosen(p.id,k)).length;
  const source=items.find(x=>x.source.includes(" → "))?.source||items[0].source;
  return <details className="factCard" data-lane={f.lane}>
    <summary><span>{f.name} · {f.value}</span>
      <small>{p.model||"Машина"} · {source.split(" · ")[2]} · связей: {f.links.length}{f.saved?" · черновик сохранён":""}</small>
      <small>{f.reason}</small></summary>
    <small>Источник: {source}</small>
    {keys.length>0&&<button type="button" disabled={blocked} onClick={()=>actions.toggle(p.id,keys,chosen!==keys.length)}>
      {chosen===keys.length?"Снять выбор":"Выбрать для оценки"} · {chosen} из {keys.length}</button>}
    {f.links.map(l=><div className="factLink" key={l.key}>
      <div><b>{l.name}</b><small>{l.section}</small></div>
      <div>ТЗ: {l.requirement||"без ограничения"}<small>{l.value}{l.converted&&l.converted!==l.value?" = "+l.converted:""}</small></div>
      <div><small>{l.confirmed?"Подтверждено заводом":"Нет подтверждения завода"}{l.decision?" · "+(decision[l.decision]||"Есть решение"):""}</small>
      {inspect&&<button type="button" disabled={blocked} onClick={()=>inspect(l.name)}>К строке</button>}</div>
    </div>)}
    {items.map((x,i)=><small key={i}>Расчёт: {x.title} · {x.before||"не заполнено"}{x.state==="review"&&x.reason!==f.reason?" · "+x.reason:""}</small>)}
    {f.parts.length>0&&<div className="cbOptions">
      <b>Разнесение ответа · черновик</b>
      {(tip?.order||f.parts.map((_,i)=>i)).map(i=><label key={i}>{f.parts[i][0]}
        <input disabled={blocked||!canEdit} maxLength={300} value={values[i]} onChange={e=>set(values.map((v,j)=>i===j?e.target.value:v))}/>
        {tip?.mapping?.filter(([part])=>i===part).map(([,link])=><small key={link}>Предложение ИИ: {f.links[link].name} · {f.links[link].requirement}</small>)}
      </label>)}
      {canEdit&&<>
        <small>Сохранение создаёт ревизию только для разбора. Не переносит значения в КП или расчёт. ИИ получает только коды типов параметров.</small>
        {tip&&<p>Совет ИИ: {tip.tip}</p>}
        {d.undo&&<small>Новая ревизия отключит отмену предыдущего переноса.</small>}
        <div className="bhline">
          <button disabled={blocked} onClick={()=>run(async()=>show(await api.post<NonNullable<typeof tip>>(base+"/"+p.id+"/fact-advice",payload)))}>Проверить разнесение с ИИ</button>
          <button className="bhmain" disabled={blocked||values.some(x=>!x.trim())||JSON.stringify(f.saved)===JSON.stringify(values)} onClick={()=>save(values)}>Сохранить разнесение</button>
          {f.saved&&<button disabled={blocked} onClick={()=>save([])}>Убрать черновик</button>}
        </div>
      </>}
    </div>}
  </details>;
}

export default function FactDesk({packet,...actions}:Actions&{packet:Packet[]}){
  const groups=packet.flatMap(entry=>{
    const map=new Map<string,Group>();
    for(const x of entry.d.fields){
      if(!x.fact)continue;
      const g=map.get(x.fact.id)||{f:x.fact,items:[] as Item[],packet:entry};
      g.items.push(x);map.set(x.fact.id,g);
    }
    return [...map.values()];
  });
  const keys=Object.keys(lanes) as Lane[];
  const [lane,choose]=useState<Lane>(()=>keys.find(k=>groups.some(g=>label(g.f.lane)===k))||"ready");
  const [term,search]=useState("");
  if(!groups.length)return null;
  const visible=groups.filter(({f,items,packet:{p}})=>label(f.lane)===lane&&
    [p.model,f.name,f.value,f.reason,items[0].source,...f.links.map(l=>l.name+" "+l.requirement)].join(" ").toLowerCase().includes(term.toLowerCase().trim()));
  const questions=[...new Set(visible.map(g=>g.packet.p.id+g.f.name+": "+g.f.reason))];
  return <details className="factDesk cbOptions" open>
    <summary>Разбор по источникам · {groups.length}</summary>
    <small>Одна карточка на ячейку машины. Здесь показаны связанные ответы, составные значения и отклонения. Ниже счётчики относятся к полям расчёта.</small>
    <div className="bhline cbFocus">{keys.map(k=><button key={k} aria-pressed={lane===k} onClick={()=>{choose(k);search("")}}>{lanes[k]} · {groups.filter(g=>label(g.f.lane)===k).length}</button>)}</div>
    <input type="search" value={term} onChange={e=>search(e.target.value)} placeholder="Параметр, машина или ячейка" aria-label="Поиск по связанным ответам"/>
    {lane==="ask"&&visible.length>0&&<details><summary>Черновик дозапроса · {questions.length}</summary>
      <small>Перед отправкой проверьте адресата и комплектацию. Ничего не отправляется автоматически.</small>
      {packet.map(({p})=>{
        const qs=[...new Set(visible.filter(g=>g.packet.p.id===p.id).map(g=>g.f.name+": "+g.f.reason))];
        return qs.length?<div key={p.id}><b>{p.model}</b><ol>{qs.map(q=><li key={q}>{q}</li>)}</ol></div>:null;
      })}</details>}
    <div className="factList">{groups.map(g=><div key={g.packet.p.id+g.f.id} hidden={!visible.includes(g)}>
      {(visible.includes(g)||g.f.parts.length>0)&&<FactCard group={g} actions={actions}/>}
    </div>)}{!visible.length&&<small>В этом списке нет подходящих источников.</small>}</div>
  </details>;
}
