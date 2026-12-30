import {useEffect, useState} from "react";
import {api} from "../api";
const root="/api/inquiries";
type Run=(task:()=>Promise<unknown>)=>Promise<void>;
type Common={run:Run;boss:boolean};
type Feed={channel:string;buyer:string;url:string;terms:string[];enabled:boolean;running:boolean;errors:string[];last:string|null;at:string;new:number;duplicate:number;updated:number};
const blank={id:"",revision:0,buyer:"",inn:"",group:"",site:"",url:"",channel:"",active:true};
type Target=typeof blank;
type Monitor={feeds:Feed[];targets:Target[]};
const initial={model:"",site:"",proof:"",confirmed:false,client:"",follow:""};
type RecordData=typeof initial;
type Report={
  today:string;
  groups:Record<string,{total:number;linked:number;rejected:number}>;
  reasons:Record<string,number>;
  fleet:(RecordData & {id:string;number:string;buyer:string;matches:number|null})[];
  recurring:{buyer:string;model:string;leads:{id:string;number:string}[]}[];
  outcomes:{number:string;result:string;reason:string;winner:string;price:number|null;currency:string;vat:boolean|null}[];
  offers:{number:string;name:string;equipment:string;amount:number;currency:string;vat:boolean;on:string}[];
};
const fmt=(v:number|null,c:string,vat:boolean|null)=>v==null?"Цена не указана":Number(v).toLocaleString("ru-RU")+" "+c+(vat==null?" · НДС не уточнён":vat?" с НДС":" без НДС");
const when=(s:string)=>s?s.split("-").reverse().join("."):"нет";
function FeedRow({f,boss,run}:Common & {f:Feed}){
  const [terms,setTerms]=useState(f.terms.join("\n"));
  const [enabled,toggle]=useState(f.enabled);
  const save=(now:boolean)=>run(()=>api.post(root+"/source",{channel:f.channel,terms:terms.split("\n").map(t=>t.trim()).filter(Boolean),enabled,run:now}));
  return <details><summary>{f.channel} · {f.buyer} · {f.running?"Проверка…":f.enabled?"Ежедневно":"Выключено"} · {f.errors.length?"Ошибка сбора":f.last?"Успешно "+when(f.last):"Нет успешных проверок"}</summary>
    <div className="ti-line"><a href={f.url} target="_blank" rel="noreferrer">Открыть источник</a>
      {f.at&&<span>Новых {f.new} · обновлений {f.updated} · повторов {f.duplicate}</span>}</div>
    {f.errors.map((x,i)=><p role="alert" className="alert error" key={i}>{x}</p>)}
    {boss&&<><textarea aria-label={"Фразы "+f.channel} rows={4} value={terms} onChange={e=>setTerms(e.target.value)}/>
      <div className="ti-line"><label><input type="checkbox" checked={enabled} onChange={e=>toggle(e.target.checked)}/> Ежедневно с 05:00 МСК</label>
      <button className="btn secondary" onClick={()=>save(false)} disabled={f.running&&enabled}>Сохранить</button>
      <button className="btn" onClick={()=>save(true)} disabled={f.running}>Сохранить и проверить</button></div></>}
  </details>;
}
export function Intelligence({boss,run,open,seq,busy}:Common & {open:(id:string)=>void;seq:number;busy:boolean}){
  const [tab,set]=useState("");
  const [m,monitor]=useState<Monitor>();
  const [r,report]=useState<Report>();
  const [form,edit]=useState(blank);
  const [err,error]=useState("");
  const [filter,search]=useState("");
  const [refresh,reload]=useState(0);
  const polling=!!m?.feeds.some(x=>x.running);
  useEffect(()=>{
    if(!tab||tab==="Металл-ИТ")return;
    let live=true;
    const load=async()=>{try{
      const v=await api.get<Monitor>(root+"/monitor");
      if(live)monitor(v);
      if(tab==="Аналитика"||tab==="Парк и повторы"){
        const data=await api.get<Report>(root+"/insights");
        if(live)report(data);
      }
      if(live)error("");
    }catch(e){if(live)error((e as Error).message);}};
    void load();return ()=>{live=false;};
  },[tab,seq,refresh]);
  useEffect(()=>{if(tab!=="Источники"||!polling)return;
    const t=setInterval(()=>reload(n=>n+1),15000);return ()=>clearInterval(t);
  },[tab,polling]);
  return <fieldset className="ti-box" disabled={busy}>
    <div className="ti-line">{["Металл-ИТ","Источники","Реестр","Парк и повторы","Аналитика"].map(x=><button key={x} className={"btn "+(tab===x?"":"secondary")} aria-expanded={x===tab} onClick={()=>set(x===tab?"":x)}>{x}</button>)}</div>
    {tab&&<div className="card ti-stack">{err&&<p role="alert">{err}</p>}
      {tab==="Металл-ИТ"&&<form className="ti-full" onSubmit={e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.currentTarget));void run(async()=>{const v=await api.post<{id:string}>(root+"/metal",data);open(v.id);});}}>
        <b>Загрузить из <a href="https://etp.metal-it.ru/trades" target="_blank" rel="noreferrer">открытой карточки Металл-ИТ</a></b>
        <p>Скопируйте ссылку и текст страницы целиком, включая часовой пояс. Сверьте срок и позиции перед переводом в сделку. Пароль не нужен.</p>
        <input className="ti-full" type="url" required name="url" placeholder="https://etp.metal-it.ru/trades/…"/>
        <textarea required name="text" rows={5} maxLength={300000} placeholder="Текст извещения с ЭТП"/>
        <button className="btn">Разобрать извещение</button></form>}
      {tab==="Источники"&&<><span>Поиск по видимым карточкам. По одной фразе на строку, до 30. Витрины без проверенного срока требуют сверки на ЭТП.</span>
        {m?.feeds.map(f=><FeedRow key={f.channel+f.enabled+f.terms.join(";")} f={f} run={run} boss={boss}/>)}</>}
      {tab==="Реестр"&&<>
        <p>Связи для проверки в лидах. Добавление ссылки не включает автоматический сбор.</p>
        {boss&&<form className="ti-line" onSubmit={e=>{e.preventDefault();void run(async()=>{await api.post(root+"/targets",form);edit(blank);});}}>
          {([["group","Группа"],["buyer","Организатор"],["inn","ИНН"],["site","Предприятие или рудник"],["channel","Площадка"],["url","https://…"]] as const).map(([k,title])=><input key={k} placeholder={title} aria-label={title} required={["buyer","channel","url"].includes(k)} value={form[k]} onChange={e=>edit({...form,[k]:e.target.value})}/>)}
          <label><input type="checkbox" checked={form.active} onChange={e=>edit({...form,active:e.target.checked})}/> Отслеживать</label>
          <button className="btn">{form.id?"Сохранить":"Добавить"}</button>{form.id&&<button type="button" className="btn secondary" onClick={()=>edit(blank)}>Отмена</button>}</form>}
        <input placeholder="Поиск по реестру" value={filter} onChange={e=>search(e.target.value)}/>
        {m?.targets.filter(x=>Object.values(x).join(" ").toLowerCase().includes(filter.toLowerCase())).map(x=><div className="ti-line" key={x.id}><b>{x.buyer}</b>{[x.inn,x.group,x.site].filter(Boolean).join(" · ")} <a href={x.url} target="_blank" rel="noreferrer">{x.channel}</a> {!x.active&&"Приостановлено"} {boss&&<button className="btn secondary" onClick={()=>edit(x)}>Изменить</button>}</div>)}
        {!m?.targets.length&&<span>Реестр пока пуст.</span>}</>}
      {tab==="Парк и повторы"&&r&&<>
        <b>Проверки парка · {r.fleet.length}</b>
        {[...r.fleet].sort((a,b)=>(a.follow||"9999").localeCompare(b.follow||"9999")).map(x=><div key={x.id}>
          <button className="ti-link" onClick={()=>open(x.id)}>{x.site} · {x.model}</button> · {x.buyer} · {x.confirmed?"Подтверждено":"Гипотеза"}
          {x.matches!=null&&" · совпадений в парке: "+x.matches}
          {x.follow&&<b className={x.follow<=r.today?"ti-late":""}> · Проверить {when(x.follow)}</b>}<div>{x.proof}</div></div>)}
        <b>Повторы по организатору и обозначению · {r.recurring.length}</b>
        <span>Повтор может оказаться дублем. Сравните номера и спецификации до вывода о новой потребности.</span>
        {r.recurring.map((x,i)=><div className="ti-line" key={i}>{x.buyer} · {x.model} {x.leads.map(l=><button key={l.id} className="ti-link" onClick={()=>open(l.id)}>№ {l.number}</button>)}</div>)}</>}
      {tab==="Аналитика"&&r&&<>
        <b>Доступные лиды за всё время</b>
        {Object.entries(r.groups).map(([k,g])=><div key={k}>{k} · поступило {g.total} · связано со сделками {g.linked} ({Math.round(g.linked*100/g.total)}%) · отказов {g.rejected}</div>)}
        {!Object.keys(r.groups).length&&"Нет данных"}
        <b>Причины отказа</b><span>{Object.entries(r.reasons).map(([k,v])=>k+": "+v).join(" · ")||"Нет отказов"}</span>
        <b>Итоги связанных сделок ГШО и проигранных позиций</b>
        {r.outcomes.map((x,i)=><div key={i}>{x.number} · {x.result} · {x.winner||"Победитель не указан"} {x.reason} {boss&&x.price!=null&&fmt(x.price,x.currency,x.vat)}</div>)}
        {!r.outcomes.length&&"Нет связанных сделок ГШО"}
        {boss&&<><b>Предложения конкурентов · {r.offers.length}</b>{r.offers.map((x,i)=><div key={i}>{x.number} · {when(x.on)} · {x.name||"Не указан"} · {x.equipment} · {fmt(x.amount,x.currency,x.vat)}</div>)}</>}</>}
    </div>}
  </fieldset>;
}
export function Research({d,boss,run,clients}:Common & {clients:{id:string;name:string}[];d:{id:string;revision:number;observation:Partial<RecordData>;source:string;notice:{preview?:boolean};similar:{id:string;label:string}[];targets:Target[];links:unknown[];state:string}}){
  const [rec,edit]=useState({...initial,...d.observation});
  const path=root+"/"+d.id;
  return <>
    {d.targets.map((x,i)=><div key={i}>Возможная связь: {x.group} · {x.buyer} · {x.site} · <a href={x.url} target="_blank" rel="noreferrer">{x.channel}</a></div>)}
    {d.similar.map(x=><a key={x.id} href={"?inbox=tenders&lead="+x.id}>Возможный дубль: {x.label}</a>)}
    {(d.notice.preview||d.source==="Металл-ИТ")&&!d.links.length&&d.state!=="rejected"&&
      <form className="ti-line" onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void run(()=>api.post(path+"/deadline",{revision:d.revision,due:f.get("due")+":00+03:00",proof:f.get("proof"),cancelled:f.has("cancelled")}));}}>
      <label>Срок по ЭТП, МСК <input type="datetime-local" name="due" required/></label>
      <input name="proof" required minLength={5} placeholder="Карточка, версия или пункт"/>
      <label><input type="checkbox" name="cancelled"/> Отмена</label><button className="btn secondary">Подтвердить срок и статус</button></form>}
    <details><summary>Парк и следующая проверка{rec.model?" · "+rec.model:""}</summary>
      <p>Упоминание модели не подтверждает владение. Наблюдение не создаёт машину в сервисном парке.</p>
      <form className="ti-line" onSubmit={e=>{e.preventDefault();void run(()=>api.post(path+"/observe",{...rec,revision:d.revision,follow:rec.follow||null}));}}>
        <input required placeholder="Модель" value={rec.model} onChange={e=>edit({...rec,model:e.target.value})}/>
        <input required placeholder="Объект" value={rec.site} onChange={e=>edit({...rec,site:e.target.value})}/>
        <input required minLength={5} placeholder="Основание и источник" value={rec.proof} onChange={e=>edit({...rec,proof:e.target.value})}/>
        <label>Проверить <input type="date" value={rec.follow||""} onChange={e=>edit({...rec,follow:e.target.value})}/></label>
        {boss&&<><label><input type="checkbox" checked={rec.confirmed} onChange={e=>edit({...rec,confirmed:e.target.checked})}/> Парк подтверждён</label>
        <select value={rec.client} required={rec.confirmed} onChange={e=>edit({...rec,client:e.target.value})}><option value="">Конечный клиент</option>{clients.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></>}
        {(boss||!rec.confirmed)&&<button className="btn">Сохранить наблюдение</button>}</form></details>
  </>;
}
