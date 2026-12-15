import {useEffect,useState} from "react";
import {api} from "../api";
import type {Position} from "./TechnicalFlow";
import {askConfirm} from "./Dialogs";

type Entry={name:string;key:string;section:string;zh:string;kind:string;label:string;risk:string;ai:boolean;technical:string;commercial:string;check:string;requirement:string;value:string;source:string;draft:string;offer:boolean;confirmed:boolean;warning:string;question:string;detail:string;related?:{name:string;value:string;source:string}};
type Result={mode:string;state:string;version:string;aliases:number;items?:(Entry&{leads?:{name:string;source:string;value:string}[]})[];archive?:string[];notes?:string[];model?:string;failed?:boolean;ai?:number;reused?:number};
type Props={machines:Position[];base:string;gd:boolean;director:boolean;blocked:boolean;inspect:(p:Position,name:string)=>void};
const status:Record<string,string>={idle:"Карта ещё не разобрана",pending:"В очереди · обновится автоматически",skipped:"Пропущено · проверьте режим и права",error:"Анализ не завершён. Повторите запуск.",done:"Разбор завершён"};
const modes:Record<string,string>={off:"Только вручную",local:"Автоматически · локально",ai:"Автоматически · с ИИ"};
export default function TechnicalPilot({machines,base,gd,director,blocked,inspect}:Props){
 const [id,pick]=useState(machines[0].id);
 const p=machines.find(x=>x.id===id)||machines[0];
 const url=base+"/"+p.id+"/pilot";
 const [result,set]=useState<Result&{audit?:string[]}>();
 const [expanded,expand]=useState(false);
 const [nonce,bump]=useState(0);
 const [error,fail]=useState("");
 const [busy,wait]=useState(false);
 const [filter,tab]=useState("risk");
 const [search,find]=useState("");
 const [alias,term]=useState("");
 const [key,link]=useState("");
 const [limit,more]=useState(30);
 useEffect(()=>{
    let alive=true,timer:number|undefined;
    const read=async()=>{
      try{
        const r=await api.get<Result>(url+"?revision="+p.revision);
        if(!alive)return;
        set(r);fail("");
        if(r.state==="pending")timer=window.setTimeout(read,15000);
      }catch{if(alive)fail("Не удалось получить разбор. Обновите карту.");}
    };
    void read();
    return ()=>{alive=false;window.clearTimeout(timer)};
 },[url,p.revision,nonce]);
 const send=async(config?:object)=>{
    wait(true);
    try{
      if(config && !await askConfirm("Изменить настройки для всей CRM? В режиме с ИИ во внешний шлюз передаются только коды признаков. Изменение действует для следующих запусков."))return;
      await api.post(url+(config?"-config":""),{revision:p.revision,...(config?{version:result?.version,...config}:{})});
      set(undefined);term("");link("");bump(n=>n+1);
    }catch(e){fail(e instanceof Error?e.message:"Не удалось выполнить запрос");}
    finally{wait(false)}
 };
 const items=result?.items||[];
 const groups:[string,string,typeof items][]=[
   ["risk",director?"Решения КД / ЗГД":"Отклонения и споры",items.filter(x=>["diff","conflict"].includes(x.kind))],
   ["review","Разбор",items.filter(x=>["mode","partial","word","fact"].includes(x.kind))],
   ["missing","Нет ответа",items.filter(x=>x.kind==="missing")],
   ["ask","Дозапрос",items.filter(x=>x.question)],
   ["spec","Спецификация",items],
 ];
 const shown=(groups.find(g=>g[0]===filter)?.[2]||[]).filter(x=>[x.name,x.section,x.source,x.value,x.requirement,...(x.leads||[]).map(l=>l.name+" "+l.source+" "+l.value)].join(" ").toLowerCase().includes(search.toLowerCase()));
 const disabled=busy||blocked;
 return <section className="calcBridge cbBatch factDesk" aria-label="Технический разбор">
   <div className="bhline">
    <div className="cbTitle"><strong>Технический разбор · v{p.revision}</strong>
     <small aria-live="polite">{result?status[result.state]+" · "+modes[result.mode]:"Загрузка…"} {error}</small>
     {result?.items&&<small>{result.ai?"ИИ: "+result.model+" · строк: "+result.ai+" · повторно использовано групп: "+result.reused:"Локальные правила и поиск"}{result.failed?" · ИИ не завершил пакет, остальные рекомендации локальные":""}</small>}
    </div>
    {machines.length>1&&<select aria-label="Машина для разбора" value={p.id} disabled={busy} onChange={e=>{pick(e.target.value);set(undefined);term("");link("");find("");more(30)}}>
      {machines.map((m,i)=><option key={m.id} value={m.id}>{i+1}. {m.model}</option>)}</select>}
    {result?.items&&<button aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?"Свернуть":"Разобрать исключения · "+groups[0][2].length}</button>}
    {(!result?.items||expanded)&&<button disabled={disabled||result?.state==="pending"} onClick={()=>void send()}>{result?.items?"Повторить разбор":"Разобрать карту"}</button>}
   </div>
   {result?.items&&expanded&&<>
    <details><summary>Инженерная сверка · {result.notes?.length} · не подтверждения</summary>{result.notes?.map((n,i)=><p key={i}>{n}</p>)}</details>
    <details><summary>Контроль черновика · замечаний: {result.audit?.length} · без права выпуска</summary>{result.audit?.map((n,i)=><p key={i}>{n}</p>)}</details>
    {result.archive?.map((n,i)=><small key={i}>{n}</small>)}
    <div className="bhline">{groups.map(([code,label,list])=><button key={code} aria-pressed={filter===code} onClick={()=>{tab(code);find("");more(30)}}>{label} · {list.length}</button>)}</div>
    <input aria-label="Поиск по источникам" placeholder="Параметр, требование, файл или ответ" value={search} onChange={e=>{find(e.target.value);more(30)}}/>
    {filter==="ask"?<><small>Внутренний черновик RU / 中文. Проверьте названия, перевод и состав перед отправкой.</small>
      <textarea readOnly aria-label="Единый дозапрос" rows={9} value={shown.map((x,i)=>(i+1)+". "+x.section+" · "+x.name+(x.zh?" / "+x.zh:"")+"\n"+x.question).join("\n\n")}/></>:
    <>
    {filter==="spec"&&<small>Внутренний черновик · без допуска к выпуску. С предложением: {items.filter(x=>x.draft).length}. Без допуска в КП: {items.filter(x=>!x.offer).length}. Проверить даже при заполненном предложении: {items.filter(x=>x.draft&&x.warning).length}.</small>}
    {!shown.length&&<small>Нет строк в этом списке.</small>}
    <div className="factList" key={filter+search}>{shown.slice(0,limit).map(x=><details className="factCard" key={x.key} data-lane={x.kind}>
      <summary>{x.section} · {x.name} · {filter==="spec"?(x.draft||"Не заполнено"):x.label} {x.warning&&" · "+x.warning}</summary>
      <div className="cbSteps"><div>Требование<span>{x.requirement||"Не задано"}</span></div><div>Завод<span>{x.value||"Нет ответа"}</span><small>{x.confirmed?"Подтверждено":"Не подтверждено"} · {x.source}</small></div>
        <div>Предлагаем в КП<span>{x.draft||"Не заполнено"}</span><small>{x.offer?"По решению":"Только черновик"}</small></div></div>
      {x.related&&<p>Похожее поле, не переносить автоматически: {x.related.name} · {x.related.value} · {x.related.source}</p>}
      {x.leads?.map((l,i)=><p key={i}>Архив, проверьте исполнение и редакцию: {l.name} · {l.value} · {l.source}</p>)}
      <p>{x.detail} {x.technical}</p>
      <small>{x.ai?"Выбор ИИ":"Локально"} · {x.check}. {x.commercial} Приоритет: {x.risk==="high"?"повышенный":x.risk==="medium"?"обычный":"требует оценки"}.</small>
      {x.kind==="diff"&&<p>Варианты: раскрыть отличие в КП без допуска в договор, запросить альтернативу или исключить исполнение.</p>}
      {x.question&&<p>{x.question}</p>}
      <button disabled={disabled} onClick={()=>inspect(p,x.name)}>{director?"К решению в карте":"Проверить в карте"}</button>
    </details>)}</div>
    {shown.length>limit&&<button onClick={()=>more(limit+30)}>Ещё строки · {shown.length-limit}</button>}</>}
   </>}
   {gd&&result&&<details><summary>ЗГД · автоматизация и словарь CRM</summary>
    <p>При сохранении карты. Шлюз ИИ получает только коды признаков, без документов и значений. Уже выполненные разборы сохраняют прежний результат до повторного запуска.</p>
    <div className="bhline">{Object.entries(modes).map(([mode,title])=><button key={mode} disabled={disabled||mode===result.mode} aria-pressed={mode===result.mode} onClick={()=>void send({mode})}>{title}</button>)}</div>
    <p>Проверенных связей: {result.aliases}. Только технические термины без имён и реквизитов. Для удаления повторите термин и поле в том же профиле.</p>
    <div className="bhline"><input placeholder="Синоним" aria-label="Синоним" value={alias} onChange={e=>term(e.target.value)}/>
    <select value={key} aria-label="Поле словаря" onChange={e=>link(e.target.value)}><option value="">Поле профиля</option>
      {p.data?.rows.filter(r=>!r.internal&&!/^(custom|position|id|site)\./.test(r.key)).map(r=><option key={r.key} value={r.key}>{r.section} · {r.name}</option>)}</select>
    {[false,true].map(remove=><button key={String(remove)} disabled={disabled||!key||!alias.trim()} onClick={()=>void send({key,alias:alias.trim(),remove})}>{remove?"Отозвать":"Утвердить связь"}</button>)}</div>
   </details>}
 </section>
}
