import {useState} from "react";
import {api} from "../api";
import type {Position} from "./TechnicalFlow";

type Query = {key:string;name:string;question:string;label:string;ai:boolean};
type Result = {file:string;ready:number;pending:number;grouped:number};

export default function TechAiActions({base,position,run,blocked}:{
  base:string;position:Position;blocked:boolean;run:(task:()=>Promise<unknown>,message?:string)=>void
}) {
  const [queries,setQueries]=useState<Query[]>([]);
  const [spec,setSpec]=useState<Result>();
  const [selected,pick]=useState<string[]>([]);
  const {revision,id}=position;
  const url=base+"/"+id;
  const rows=new Map(position.data?.rows.map(r=>[r.key,r]));
  return <section className="tw" aria-label="ИИ по позиции">
    <div className="bhline">
      <b>ИИ · {position.model}</b>
      <button disabled={blocked} onClick={()=>run(async()=>{
        const result=await api.post<Query[]>(url+"/ai-questions",{revision});
        setQueries(result);pick([]);
      })}>Подготовить вопросы заводу</button>
      <button disabled={blocked} onClick={()=>run(async()=>{
        setSpec(await api.post<Result>(url+"/ai-spec",{revision}));
      })}>Собрать черновик спецификации</button>
    </div>
    <small>По нажатию через шлюз CRM: названия, разделы, единицы и признаки сверки. Без вложений, цен и самих ответов. Ничего не отправляется заводу.</small>
    {spec && <div className="bhline">
      <span>По разделам ИИ: {spec.grouped} · в спецификации: {spec.ready} · на проверке: {spec.pending}</span>
      <a download={"Техническая сверка R"+revision+".xlsx"} href={"data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,"+spec.file}>Скачать внутренний черновик</a>
    </div>}
    {!!queries.length && <details open>
      <summary>Вопросы · {queries.length} · выбрано {selected.length}</summary>
      <div className="bhline">
        <button onClick={()=>pick(queries.filter(q=>rows.get(q.key)?.preliminary?.result==="mismatch").map(q=>q.key))}>Только возможные отклонения</button>
        <button onClick={()=>pick(queries.map(q=>q.key))}>Выбрать все</button>
        <button onClick={()=>pick([])}>Снять выбор</button>
      </div>
      {!!selected.length && <textarea aria-label="Текст дозапроса" readOnly rows={6} style={{width:"100%"}} value={queries.filter(q=>selected.includes(q.key)).map(q=>q.name+": "+q.question).join("\n")}/>}
      {queries.map(q=><div key={q.key}><label><input type="checkbox" checked={selected.includes(q.key)}
        onChange={e=>pick(e.target.checked?[...selected,q.key]:selected.filter(k=>k!==q.key))}/>
        {q.name} · {q.label}{q.ai?" · ИИ":""}</label>
        <small>{rows.get(q.key)?.requirement} → {rows.get(q.key)?.answer?.value||"нет ответа"}</small>
        <p>{q.question}</p></div>)}
    </details>}
  </section>
}
