import {useEffect,useState,useRef} from "react";
import {api} from "../api";
import type {Position} from "./TechnicalFlow";
import {askConfirm} from "./Dialogs";
import "./technicalPilot.css";
import PilotRun,{runStatus,unavailable} from "./PilotRun";
import {origin,participation,reviewDecisions} from "./techTasks";

type Entry={aiOrigin?:string;semanticOrigin?:string;semantic?:string;name:string;key:string;section:string;zh:string;kind:string;label:string;risk:string;ai:boolean;technical:string;commercial:string;check:string;requirement:string;value:string;source:string;draft:string;offer:boolean;confirmed:boolean;warning:string;question:string;detail:string;related?:{name:string;value:string;source:string}};
type Result={mode:string;state:string;version:string;aliases:number;items?:(Entry&{leads?:{name:string;source:string;value:string}[]})[];archive?:string[];notes?:string[];model?:string;failed?:boolean;ai?:number;reused?:number};
export type Brief={level:string;delta:string;recommendation:string;offer:string;request:string;review:string;confirmed:boolean};
export type Choice={members:string[];options:{battery:string;mass:number;payload:number;total:number;delta:number|null;edits:{key:string;proposal:string}[]}[]};
type Decision={brief?:Brief;kind:string;title:string;members:string[];risk:string;impact:string;delta:string;resolved:boolean};
export type Analysis=Result&{runMode?:string;permitted?:boolean;newGroups?:number;pendingGroups?:number;semanticGroups?:{fresh:number;reused:number;missing:number};checks?:{members:string[];reason:string}[];format?:number;audit?:string[];decisions?:Decision[];packets?:{route:string;title:string;question:string;specifics:string[];suggestions?:string[];keys:string[]}[];
 linkedReview?:{kind:"duplicate"|"choice";members:string[];title:string;reason:string;conflict:boolean}[];
 reviewDesk?:{items:{key:string;category:string;reason:string;disputed:boolean;tips:string[];parts:string[];source:string;request:string;owner:string;question:string;approved:boolean;proposal:string;basis:string;priority?:string;origin?:string|null;preliminary?:{value:string;file:string;fromKey:string}|null}[];counts:Record<string,number>};
 continuation?:string;reason?:string;reserveAvailable?:boolean;reserveApproved?:boolean;reserveModel?:string;recoveryEnabled?:boolean;
 page?:{groups:number;waiting:number;resumed:number;awaitingSecond:number};
 validation?:{outcome:string;stages:Record<string,{recovered?:number;extraCalls?:number;reserveCalls?:number;finalReasons?:Record<string,number>}>};
 choice?:Choice;aiTrace?:Record<string,{attempts:number;replies:number;blocked:number;errors:number}>;
 streams?:Record<string,number>;semanticStats?:{accepted:number;contested:number;skipped:number};
 configurations?:{battery:string;mass:number;payload:number;total:number;limit:number|null;delta:number|null}[]};
type Detail=NonNullable<Result["items"]>[number]&{semantic?:string;previous?:string;specific?:string;route?:string;confidence?:string;delta?:string;number?:number};
type Props={machines:Position[];base:string;gd:boolean;director:boolean;blocked:boolean;inspect:(p:Position,name:string,keys:string[])=>void};
const modes:Record<string,string>={off:"Только вручную",local:"Автоматически · локально",ai:"ИИ · коды",semantic:"ИИ · технический словарь и вторая проверка"};
export default function TechnicalPilot({machines,base,gd,director,blocked,inspect,notify}:Props & {notify?:(data:Analysis)=>void}){
 const listener=useRef(notify);
 useEffect(()=>{listener.current=notify},[notify]);
 const [id,pick]=useState(machines[0].id);
 const p=machines.find(x=>x.id===id)||machines[0];
 const url=base+"/"+p.id+"/pilot";
 const [result,set]=useState<Analysis>();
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
        set(r);listener.current?.(r);fail("");
        if(r.state==="pending")timer=window.setTimeout(read,15000);
      }catch{if(alive){set(unavailable);listener.current?.(unavailable);fail("")}}
    };
    void read();
    return ()=>{alive=false;window.clearTimeout(timer)};
 },[url,p.revision,nonce]);
 const send=async(config:object)=>{
    wait(true);
    try{
      if(config && !await askConfirm("reserve" in config&&config.reserve?"Разрешить YandexGPT Lite для всей CRM только на последней попытке восстановления? Только коды и термины. Возможны расходы в пределах общих лимитов.":"mode" in config&&config.mode==="semantic"?"Разрешить для всей CRM два дополнительных анализа через внешний шлюз? Передаются только термины из закрытого словаря по параметру, требованию, ответу и примечанию. Не передаются исходные строки, файлы, числа сделки и реквизиты. Возможны дополнительные расходы.":"Изменить настройки для всей CRM? Изменение действует для следующих запусков."))return;
      await api.post(url+"-config",{revision:p.revision,version:result?.version,...config});
      set(undefined);term("");link("");bump(n=>n+1);
    }catch(e){fail(e instanceof Error?e.message:"Не удалось выполнить запрос");}
    finally{wait(false)}
 };
 const items:Detail[]=result?.items||[];
 const index=new Map(items.map(x=>[x.key,x]));
 const decisions=reviewDecisions(result);
 const checks=result?.checks||[];
 const clarified=new Set(checks.flatMap(x=>x.members));
 const packets=result?.packets||[];
 const modern=result?.format===2;
 const stats=result?.semanticStats;
 const diff=decisions.filter(x=>x.kind==="diff").length;
 const matches=(x:Detail)=>[x.name,x.section,x.source,x.value,x.requirement,...(x.leads||[]).map(l=>l.name+" "+l.source+" "+l.value)].join(" ").toLowerCase().includes(search.toLowerCase());
 const members=(keys:string[])=>keys.flatMap(k=>index.get(k)||[]);
 const questions=packets.filter(g=>members(g.keys).some(matches));
 const visible=decisions.filter(d=>members(d.members).some(matches));
 const download=async(kind:string)=>{
   wait(true);
   try{await api.download(url+"-book?revision="+p.revision+"&kind="+kind)}
   catch(e){fail(e instanceof Error?e.message:"Не удалось собрать файл")}
   finally{wait(false)}
 };
 const groups:[string,string,typeof items][]=[
   ["risk",director?"Решения КД / ЗГД":"Отклонения и споры",items.filter(x=>["diff","conflict"].includes(x.kind))],
   ["review","Разбор",items.filter(x=>clarified.has(x.key)||["mode","partial","word","fact"].includes(x.kind))],
   ["missing","Нет ответа",items.filter(x=>x.kind==="missing")],
   ["ask","Дозапрос",items.filter(x=>x.question)],
   ["spec","Спецификация",items],
 ];
 const shown=(groups.find(g=>g[0]===filter)?.[2]||[]).filter(matches);
 const disabled=busy||blocked;
 return <section className="calcBridge cbBatch factDesk" aria-label="Технический разбор">
   {!notify&&<div className="bhline">
    <div className="cbTitle"><strong>Технический разбор</strong>
     <small aria-live="polite">{runStatus(result)}</small>
    </div>
    {machines.length>1&&<select aria-label="Машина для разбора" value={p.id} disabled={busy} onChange={e=>{pick(e.target.value);set(undefined);term("");link("");find("");more(30)}}>
      {machines.map((m,i)=><option key={m.id} value={m.id}>{i+1}. {m.model}</option>)}</select>}
    <PilotRun key={p.id} base={base} p={p} result={result} retry={()=>bump(n=>n+1)} blocked={disabled} fail={fail} started={()=>{set(r=>r&&{...r,state:"pending",items:undefined});expand(false);bump(n=>n+1)}}/>
   </div>}
   {!notify&&result?.state==="done"&&!!result.reviewDesk?.items.length&&<details className="tpMore" key={p.id+p.revision}>
    <summary>Проверить перед КП · {result.reviewDesk.items.length} стр.</summary>
    <small>Разные подсказки ИИ означают разные вопросы, а не два решения о соответствии.</small>
    {result.reviewDesk.items.map(r=><details key={r.key}><summary>{r.category} · {index.get(r.key)?.name} · {r.owner}</summary>
      <p>{r.basis}</p>{r.tips.length===2&&<p>Вопросы ИИ: {r.tips.join(" / ")}</p>}
      {r.preliminary&&<p>Предварительно: {r.preliminary.value} · {r.preliminary.file}. Требуется подтверждение завода.</p>}
      <small>{r.source||"Источник ответа не указан"}</small>
      <button disabled={disabled} onClick={()=>inspect(p,"Проверить перед КП",[r.key])}>К строке</button>
    </details>)}
   </details>}
   {error&&<p role="alert">{error} <button onClick={()=>bump(n=>n+1)}>Обновить статус</button></p>}
   <details className="tpMore" key={p.id}>
   <summary>Подробный отчёт и настройки</summary>
   {result&&<small>Карта v{p.revision} · Настройка сейчас: {modes[result.mode]}</small>}
   {result?.items&&<small>{participation(result)}</small>}
   {result?.items&&<button aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?"Свернуть":"Разобрать исключения · "+(modern?decisions.length:groups[0][2].length)}</button>}
   {modern&&<div className="tpSummary">{[["risk","Отклонения",diff],["risk","Противоречия",decisions.length-diff],["ask","Групп вопросов",packets.length],["spec","Значений в проекте",items.filter(x=>x.draft).length]].map(([code,label,n],i)=>
     <button key={label} data-lane={i===0&&n?"diff":""} onClick={()=>{tab(String(code));expand(true);find("");more(30)}}><strong>{n}</strong>{label}</button>)}</div>}
   {result?.choice&&<small>Исполнений АКБ: {result.choice.options.length}. Сравните массу и нагрузку в разделе «Решения» нового вида.</small>}
   {!!checks.length&&<details><summary>Сверка с заводом без явного противоречия · {checks.length}</summary>{checks.map(c=><p key={c.members[0]}>{c.reason} <button disabled={disabled} onClick={()=>inspect(p,"Уточнение",c.members)}>Проверить обе строки</button></p>)}</details>}
   {result?.items&&!modern&&<small>Сохранён прежний разбор. Для группировки откройте исключения и повторите анализ.</small>}
   {result?.items&&expanded&&<>
    {stats&&<small>Две оценки по словарю · совпали: {stats.accepted} · различаются: {stats.contested} · без результата: {stats.skipped}. Совпадение не заменяет подтверждение.</small>}
    {!!result.configurations?.length&&<div className="cbSteps">{result.configurations.map(c=><div key={c.battery}>
      <strong>АКБ {c.battery} кВт·ч</strong><span>Масса {c.mass.toLocaleString("ru")} кг · нагрузка {c.payload.toLocaleString("ru")} кг</span>
      <small>Полная масса по сумме: {c.total.toLocaleString("ru")} кг</small>
      <span data-lane={c.delta!==null&&c.delta<0?"diff":""}>{c.delta===null?"Сверить минимум ТЗ":c.delta<0?"Ниже минимума на "+(-c.delta).toLocaleString("ru")+" кг":"Не ниже минимума по нагрузке"}</span>
      <small>Сверить автономность и исполнение с заводом</small></div>)}</div>}
    <details><summary>Инженерная сверка · {result.notes?.length} · не подтверждения</summary>{result.notes?.map((n,i)=><p key={i}>{n}</p>)}</details>
    <details><summary>Контроль черновика · замечаний: {result.audit?.length} · без права выпуска</summary>{result.audit?.map((n,i)=><p key={i}>{n}</p>)}</details>
    {!!result.archive?.length&&<details><summary>Разбор архива · {result.archive.length-1} замечаний</summary>{result.archive.map((n,i)=><small key={i}>{n}</small>)}</details>}
    <div className="bhline">{groups.map(([code,label,list])=><button key={code} aria-pressed={filter===code} onClick={()=>{tab(code);find("");more(30)}}>{label} · {modern&&code==="risk"?decisions.length:modern&&code==="ask"?packets.length:list.length}</button>)}</div>
    <input aria-label="Поиск по источникам" placeholder="Параметр, требование, файл или ответ" value={search} onChange={e=>{find(e.target.value);more(30)}}/>
    {modern&&filter==="risk"?<div className="tpDecisions">
     {!visible.length&&<small>Нет исключений по этому фильтру.</small>}
     {visible.map(d=><details key={d.members[0]} className="factCard" data-lane={d.kind}>
      <summary>{d.title} · {d.kind==="diff"?"Отклонение":"Противоречие"} {d.delta} · строк: {d.members.length}{d.resolved?" · есть решение для КП":d.risk==="high"?" · повышенный приоритет":""}</summary>
      {members(d.members).map(x=><div key={x.key} className="cbSteps">
       <div>{x.name}<small>ТЗ: {x.requirement||"Нет условия"}</small></div>
       <div>Завод: {x.value||"Нет ответа"}<small>{x.confirmed?"Подтверждено":"Не подтверждено"} · {x.source}</small></div>
       <div>Предлагаем в КП: {x.draft||"Нет значения"}<small>{x.offer?"Есть решение БХ":"Предварительно"} · {x.semantic||x.check}</small></div>
      </div>)}
      <p>{d.impact} {index.get(d.members[0])?.commercial}</p>
      <small>{d.kind==="diff"?"Варианты: раскрыть отличие в КП, запросить альтернативу, рассмотреть доработку БХ или отказаться от исполнения.":"Сопоставьте все версии и запросите подтверждение верного значения."}</small>
      <button disabled={disabled} onClick={()=>inspect(p,d.title,d.members)}>{director?"К решению по группе":"Проверить связанные строки"}</button>
     </details>)}
    </div>:modern&&filter==="ask"?<>
      <small>Тематические вопросы не заменяют построчное подтверждение. Отдельно: заполнение · {result.streams?.fill||0}, сверка значений · {result.streams?.confirm||0}. В Excel входят только открытые строки штатного дозапроса, независимо от поиска.</small>
      <button disabled={disabled} onClick={()=>void download("factory")}>Скачать дозапрос RU / 中文 · Excel</button>
      <div className="factList">{questions.map((q,i)=><details key={q.keys[0]} className="factCard" data-lane={q.route}>
       <summary>{i+1}. {q.title} · строк: {q.keys.length}</summary>
       <p>{q.question}</p>{q.specifics.map(s=><p key={s}>{s}</p>)}
       {q.suggestions?.map(s=><small key={s}>Вариант ИИ: {s}</small>)}
       {members(q.keys).map(x=><small key={x.key}>{x.name} · {x.value||"Нет значения"}{x.offer?" · уже допущено в КП":""}</small>)}
       <button disabled={disabled} onClick={()=>inspect(p,q.title,q.keys)}>К строкам</button>
      </details>)}</div>
    </>:filter==="ask"?<><small>Внутренний черновик RU / 中文. Проверьте названия, перевод и состав перед отправкой.</small>
      <textarea readOnly aria-label="Единый дозапрос" rows={9} value={shown.map((x,i)=>(i+1)+". "+x.section+" · "+x.name+(x.zh?" / "+x.zh:"")+"\n"+x.question).join("\n\n")}/></>:
    <>
    {filter==="spec"&&<small>Внутренний черновик · без допуска к выпуску. С предложением: {items.filter(x=>x.draft).length}. Без допуска в КП: {items.filter(x=>!x.offer).length}. Проверить даже при заполненном предложении: {items.filter(x=>x.draft&&x.warning).length}.</small>}
    {modern&&filter==="spec"&&<button disabled={disabled} onClick={()=>void download("internal")}>Внутренний проект · КП, договор, изменения и контроль</button>}
    {!shown.length&&<small>Нет строк в этом списке.</small>}
    <div className="factList" key={filter+search}>{shown.slice(0,limit).map(x=><details className="factCard" key={x.key} data-lane={x.kind}>
      <summary>{x.section} · {x.name} · {filter==="spec"?(x.draft||"Не заполнено"):clarified.has(x.key)?"Уточнить у завода":x.label} {x.warning&&" · "+x.warning}</summary>
      <div className="cbSteps"><div>Требование<span>{x.requirement||"Не задано"}</span></div><div>Завод<span>{x.value||"Нет ответа"}</span><small>{x.confirmed?"Подтверждено":"Не подтверждено"} · {x.source}</small></div>
        <div>Предлагаем в КП<span>{x.draft||"Не заполнено"}</span><small>{x.offer?"По решению":"Только черновик"}</small></div></div>
      {x.related&&<p>Похожее поле, не переносить автоматически: {x.related.name} · {x.related.value} · {x.related.source}</p>}
      {x.leads?.map((l,i)=><p key={i}>Архив, проверьте исполнение и редакцию: {l.name} · {l.value} · {l.source}</p>)}
      {x.previous&&<p>Предыдущий ответ: {x.previous}. Проверьте зависимые параметры.</p>}
      {x.route==="apply"&&<small>Проверить применимость. Отсутствие ответа не равно отсутствию узла.</small>}
      <p>{x.detail} {x.technical}</p>
      <small>{x.confidence} {x.semantic}</small>
      <small>{origin(x)} · {x.check}. {x.commercial} Приоритет: {x.risk==="high"?"повышенный":x.risk==="medium"?"обычный":"требует оценки"}.</small>
      {x.kind==="diff"&&<p>Варианты: раскрыть отличие в КП без допуска в договор, запросить альтернативу или исключить исполнение.</p>}
      {x.question&&<p>{checks.find(c=>c.members.includes(x.key))?.reason||x.question}</p>}
      <button disabled={disabled} onClick={()=>inspect(p,x.name,[x.key])}>{director?"К решению в карте":"Проверить в карте"}</button>
    </details>)}</div>
    {shown.length>limit&&<button onClick={()=>more(limit+30)}>Ещё строки · {shown.length-limit}</button>}</>}
   </>}
   {gd&&result&&<details><summary>ЗГД · автоматизация и словарь CRM</summary>
    <p>Для всей CRM. Расширенный режим передаёт шлюзу только коды и понятия из закрытого словаря. Без исходных строк, файлов, чисел сделки и реквизитов. Смена режима не запускает старые карты.</p>
    <div className="bhline">{Object.entries(modes).map(([mode,title])=><button key={mode} disabled={disabled||mode===result.mode} aria-pressed={mode===result.mode} onClick={()=>void send({mode})}>{title}</button>)}</div>
    <small>Автоповторы: {result.recoveryEnabled?"включены":"отключены на сервере"}. Резерв применяется только на последней попытке. Смена режима отменяет разрешение.</small>
    {(result.reserveAvailable||result.reserveApproved)&&<button disabled={disabled||(!result.recoveryEnabled&&!result.reserveApproved)} onClick={()=>void send({reserve:!result.reserveApproved})}>{result.reserveApproved?"Отозвать резерв":"Разрешить резерв"} · YandexGPT Lite</button>}
    <p>Проверенных связей: {result.aliases}. Только технические термины без имён и реквизитов. Для удаления повторите термин и поле в том же профиле.</p>
    <div className="bhline"><input placeholder="Синоним" aria-label="Синоним" value={alias} onChange={e=>term(e.target.value)}/>
    <select value={key} aria-label="Поле словаря" onChange={e=>link(e.target.value)}><option value="">Поле профиля</option>
      {p.data?.rows.filter(r=>!r.internal&&!/^(custom|position|id|site)\./.test(r.key)).map(r=><option key={r.key} value={r.key}>{r.section} · {r.name}</option>)}</select>
    {[false,true].map(remove=><button key={String(remove)} disabled={disabled||!key||!alias.trim()} onClick={()=>void send({key,alias:alias.trim(),remove})}>{remove?"Отозвать":"Утвердить связь"}</button>)}</div>
   </details>}
 </details>
 </section>
}
