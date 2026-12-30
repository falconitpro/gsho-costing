import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import type { Me } from "../types";
import { Crumbs } from "./Levels";
import MachineTypeSelect, { matchType, type MType } from "./MachineTypeSelect";
import "./tender.css";
import {Intelligence,Research} from "./TenderIntelligence";
import type {ComponentProps} from "react";

const root = "/api/inquiries";
const states: Record<string,string> = {new:"Новые",review:"На рассмотрении",watch:"Наблюдение",converted:"В сделках",rejected:"Не участвуем"};
type Props = {me:Me; clients:{id:string;name:string}[]; managers:{id:string;display_name:string}[]; types:MType[]; boss:boolean};
type Row = {source:string;channel:string;id:string; revision:number; owner:string|null; title:string; number:string; buyer:string; due:string; cancelled:boolean; kind:string; state:string; ai:boolean;points:number;weight:number};
type List = {rows:Row[]; terms:string[]; reasons:string[]; enabled:boolean; last_ok:string; report:{at?:string; errors?:string[]; running?:boolean; new:number; updated:number; duplicate:number; pending:number}};
type Lead = Row & Omit<ComponentProps<typeof Research>["d"],"links"|"notice"> & {
  notice:{preview?:boolean;url:string; fields:Record<string,string>; selective:boolean; complete:boolean; total:number; published:string; manual?:string; rows:{no:string; name:string; qty:number|null; unit:string}[]};
  analysis:{traces?:{value:string;source:string;quote:string}[];clients:string[]; matches:string[]; findings:{source:string;quote:string;note:string}[];coverage:string;factors:Record<string,number[]>};
  candidates:{number:string;label:string;client:string;exact:boolean}[];
  documents:{id:string;name:string;status:string;category:string}[];
  links:{id:string;number:string;parts:boolean;items:string[]}[];
  history:{at:string;by:string;action:string;reason?:string;comment?:string;before?:Record<string,unknown>}[];
};
const date = (v:string) => v ? new Date(v).toLocaleString("ru-RU",{timeZone:"Europe/Moscow",dateStyle:"short",timeStyle:"short"}) : "Не указан";
const urgent = (r:Row) => !r.cancelled && Date.parse(r.due)>Date.now() && Date.parse(r.due)-Date.now()<259200000;
const closed = (r:Row) => r.cancelled || Date.parse(r.due)<=Date.now();
const categories:Record<string,string> = {client_spec:"Техническое задание",tender:"Тендерная документация",contract_form:"Форма договора"};

export default function TenderInbox(props:Props) {
  const [sp,setSp] = useSearchParams();
  const id = sp.get("lead") || "";
  const [list,setList] = useState<List>();
  const [lead,setLead] = useState<Lead>();
  const [error,setError] = useState("");
  const [msg,setMsg] = useState("");
  const [busy,setBusy] = useState(false);
  const [seq,reload] = useState(0);
  const [url,setUrl] = useState("");
  const [tab,setTab] = useState("open");
  const [query,setQuery] = useState("");
  const [kind,setKind] = useState("");
  const [mine,setMine] = useState("");
  const [setup,setSetup] = useState(false);
  const [terms,setTerms] = useState("");
  const [enabled,setEnabled] = useState(false);
  useEffect(()=>{
    let active=true;
    const load = async () => {
      try {
        const [l,d] = await Promise.all([api.get<List>(root), id ? api.get<Lead>(root+"/"+id) : undefined]);
        if(active){setList(l);setLead(d);}
      } catch(e){if(active)setError((e as Error).message);}
    };
    void load();
    return ()=>{active=false;};
  },[seq,id]);
  useEffect(()=>{
    if (!list?.report.running || id) return;
    const t=window.setInterval(()=>reload(x=>x+1),30000);
    return ()=>window.clearInterval(t);
  },[list?.report.running,id]);
  function open(key:string){setError("");setMsg("");setLead(undefined);setSp(key?{inbox:"tenders",lead:key}:{inbox:"tenders"});}
  async function run(task:()=>Promise<unknown>){
    if(busy)return;
    setBusy(true);setError("");setMsg("");
    try{await task();reload(x=>x+1);}catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  const owner=(key:string|null)=>!key?"Не назначен":key===props.me.id?props.me.display_name:props.managers.find(x=>x.id===key)?.display_name||"Назначен";
  const filtered = (list?.rows||[]).filter(r=>(!kind||kind===r.kind)&&(!mine||(mine==="free"?!r.owner:r.owner===props.me.id))&&
    [r.title,r.buyer,r.number,r.source,r.channel].join(" ").toLowerCase().includes(query.toLowerCase()));
  function matches(r:Row,t:string){
    const active=["new","review","watch"].includes(r.state);
    return t==="open"?active:t==="urgent"?active&&urgent(r):t===r.state;
  }
  const rows=filtered.filter(r=>matches(r,tab)).sort((a,b)=>Number(closed(a))-Number(closed(b))||Number(urgent(b))-Number(urgent(a))||b.points-a.points||a.due.localeCompare(b.due));
  const report=list?.report;
  const save=(runNow:boolean)=>run(async()=>{
    await api.post(root+"/source",{enabled,terms:terms.split("\n").map(t=>t.trim()).filter(Boolean),run:runNow});
    setSetup(false);setMsg(runNow?"Сбор поставлен в очередь фоновых заданий":"Настройки сохранены");
  });
  return <section className="ti">
    <Crumbs items={[{label:"Сделки",to:"/deals"},{label:"Торговые площадки"}]}/>
    <div className="page-head"><h1>Торговые площадки</h1>
      {id?<button className="btn secondary" onClick={()=>open("")}>К списку лидов</button>:<Link className="btn secondary" to="/deals">К сделкам</Link>}
      <button className="btn secondary" onClick={()=>{setError("");reload(x=>x+1);}}>Обновить</button>
    </div>
    {error&&<div role="alert" className="alert error">{error}</div>}{msg&&<p role="status">{msg}</p>}
    {!list||id&&!lead ? !error&&"Загрузка…" : id&&lead ? <Card {...props} key={lead.id+":"+lead.revision} d={lead} owner={owner(lead.owner)} reasons={list.reasons} busy={busy} run={run} setMsg={setMsg}/> :
    <>
      <div className="card">
        <div className="ti-line"><b>B2B-Center</b><span>{list.enabled?"Ежедневно с 05:00 МСК":"Автосбор выключен"}</span>
          {report?.running?<b>Идёт сбор · осталось {report.pending}</b>:report?.at&&<span>Проверка {date(report.at)} · новых {report.new} · обновлено {report.updated} · повторов {report.duplicate}</span>}
          {props.boss&&<button className="btn secondary" onClick={()=>{setSetup(!setup);setTerms(list.terms.join("\n"));setEnabled(list.enabled);}}>Настроить сбор</button>}
        </div>
        {!!report?.errors?.length&&<details className="alert error"><summary>Сбор неполный · ошибок: {report.errors.length}</summary>{report.errors.join(" · ")}</details>}
        {setup&&<div className="ti-stack"><label>Поисковые запросы, по одному на строку (до 30)
          <textarea rows={6} value={terms} onChange={e=>setTerms(e.target.value)}/></label>
          <span>Проверяется первая страница открытой выдачи каждого запроса. Для закрытой документации добавьте файлы в карточке.</span>
          <div className="ti-line"><label><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/> Ежедневный сбор</label>
          <button disabled={busy} className="btn" onClick={()=>save(false)}>Сохранить</button>
          <button disabled={busy||report?.running} className="btn secondary" onClick={()=>save(true)}>Сохранить и проверить сейчас</button></div></div>}
        <form className="ti-line" onSubmit={e=>{e.preventDefault();void run(async()=>{
          const r=await api.post<{id:string;result:string}>(root+"/import",{url});open(r.id);setUrl("");setMsg(r.result==="duplicate"?"Закупка уже есть, открыт существующий лид":"Извещение получено");
        });}}><input type="url" className="ti-grow" required value={url} onChange={e=>setUrl(e.target.value)} placeholder="Ссылка на извещение B2B-Center"/>
        <button className="btn" disabled={busy}>{busy?"Обработка…":"Загрузить по ссылке"}</button></form>
      </div>
      <Intelligence boss={props.boss} run={run} open={open} seq={seq} busy={busy}/>
      <div className="tabs">{Object.entries({open:"Активные",urgent:"До 3 дней",...states}).map(([k,t])=><button key={k} className={tab===k?"active":""} onClick={()=>setTab(k)}>{t} · {filtered.filter(x=>matches(x,k)).length}</button>)}</div>
      <div className="ti-line"><input className="ti-grow" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Организатор, предмет или номер"/>
        <select value={kind} onChange={e=>setKind(e.target.value)}><option value="">Все направления</option>{[...new Set(list.rows.map(r=>r.kind))].map(k=><option key={k}>{k}</option>)}</select>
        <select value={mine} onChange={e=>setMine(e.target.value)}><option value="">Все доступные</option><option value="mine">Мои</option><option value="free">Без ответственного</option></select></div>
      <div className="card ti-table"><table><thead><tr><th>Организатор</th><th>Закупка</th><th>Направление</th><th>Срок, МСК</th><th>Ответственный</th><th>Статус</th></tr></thead>
        <tbody>{rows.map(r=><tr key={r.id} onClick={()=>open(r.id)}><td>{r.buyer}</td><td><button className="ti-link">{r.title}</button><div className="muted">{r.channel} · № {r.number}</div></td>
          <td>{r.kind} · {r.ai?"ИИ":"правила"}<div className="muted">{r.weight?r.points+" из "+r.weight:"Нет оценки"}</div></td><td className={urgent(r)||closed(r)?"ti-late":""}>{r.cancelled?"Отменена":date(r.due)}{closed(r)&&!r.cancelled&&" · истёк"}</td>
          <td>{owner(r.owner)}</td><td>{states[r.state]}</td></tr>)}</tbody></table>
        {!rows.length&&<p className="muted">Нет лидов по выбранным условиям. Загрузите извещение по ссылке или проверьте настройки сбора.</p>}</div>
    </>}
  </section>;
}

function Card({d,owner,reasons,busy,run,setMsg,clients,types,managers,boss}:Props & {d:Lead;owner:string;reasons:string[];busy:boolean;run:(task:()=>Promise<unknown>)=>Promise<void>;setMsg:(s:string)=>void}){
  const [tab,setTab]=useState("Обзор");
  const [manager,setManager]=useState("");
  const [reason,setReason]=useState("");
  const [comment,setComment]=useState("");
  const [category,setCategory]=useState("client_spec");
  const [mode,setMode]=useState(d.kind==="ЗИП"?"parts":"gsho");
  const [client,setClient]=useState(d.analysis.clients.length===1?d.analysis.clients[0]:"");
  const [number,setNumber]=useState("");
  const [site,setSite]=useState((d.notice.fields["Адрес поставки / оказания услуг"]||"").slice(0,255));
  const [contact,setContact]=useState("");
  const [separate,setSeparate]=useState(false);
  const [reference,setReference]=useState("");
  const [raw,setRaw]=useState(d.source==="Металл-ИТ"?d.notice.rows.map(x=>[x.name,x.qty,x.unit].join("\t")).join("\n"):"");
  const used=d.links.flatMap(l=>l.items);
  const [lines,setLines]=useState(d.notice.rows.filter(x=>!used.includes(x.no)).map(x=>({...x,checked:true,machine:""})));
  const n=d.notice, path=root+"/"+d.id, active=!["converted","rejected"].includes(d.state);
  const decision=(action:string)=>run(()=>api.post(path+"/decision",{revision:d.revision,action,manager,reason:action==="reject"?reason:"",comment:action==="reject"?comment:""}));
  const chosen=lines.filter(x=>x.checked);
  return <fieldset disabled={busy} className="ti-box">
    <div className="card"><div className="ti-line"><a href={n.url} target="_blank" rel="noreferrer">{d.source} № {d.number}</a><b>{d.buyer}</b><span>{states[d.state]} · {owner}</span></div>
      <h2>{d.title}</h2><div className="ti-line"><b className={closed(d)||urgent(d)?"ti-late":""}>{d.cancelled?"Отменена":"Подача до "+date(d.due)+" МСК"}</b><span>{d.kind}</span><span>{n.selective?"Выборочная подача разрешена":"Только целиком или нет подтверждения выборочной подачи"}</span></div>
      {d.links.map((l,i)=><p key={i}><Link to={"/deals/"+(l.parts?"parts/":"")+l.id}>{l.number}</Link> · позиции {l.items.join(", ")}</p>)}
      {active?<div className="ti-line"><button className="btn" onClick={()=>setTab("Позиции")}>Перевести в сделку</button>
        <button className="btn secondary" onClick={()=>decision("take")}>Взять в работу</button><button className="btn secondary" onClick={()=>decision("watch")}>Наблюдать</button>
        <button className="btn secondary" onClick={()=>setTab("Решение")}>Не участвуем</button>
        {boss&&<><select value={manager} onChange={e=>setManager(e.target.value)}><option value="">Менеджер</option>{managers.map(m=><option key={m.id} value={m.id}>{m.display_name}</option>)}</select>
        <button className="btn secondary" disabled={!manager} onClick={()=>decision("assign")}>Назначить</button></>}</div>:
        d.state==="rejected"&&<button className="btn" onClick={()=>decision("reopen")}>Вернуть на рассмотрение</button>}
    </div>
    <div className="tabs">{["Обзор","Позиции","Анализ ИИ","Документы","История",...(active?["Решение"]:[])].map(t=><button key={t} className={t===tab?"active":""} onClick={()=>setTab(t)}>{t}</button>)}</div>
    <div className="card ti-stack">
      {tab==="Обзор"&&<><div>Опубликовано: {date(n.published)} МСК · позиций: {n.total||"не установлено"}</div>
        <Research d={d} boss={boss} clients={clients} run={run}/>
        {Object.entries(n.fields).map(([k,v])=><div key={k}><b>{k}: </b>{v}</div>)}
        <div>Совпадений по названию клиента: {d.analysis.clients.length}. Организатор не всегда является покупателем.</div>
        {d.analysis.findings[0]&&<div><b>ИИ: </b>{d.analysis.findings[0].note} · {d.analysis.findings[0].source}</div>}
        {!d.documents.length&&<b>ТЗ не проверено. Добавьте полученные у организатора файлы.</b>}</>}
      {tab==="Анализ ИИ"&&<><b>{d.ai?"Предварительное заключение ИИ":"Сработали только правила: нет подтверждённого ответа модели"} · {d.kind}</b>
        {d.analysis.findings.map((x,i)=><div key={i}>{x.note}<div className="muted">{x.source}: «{x.quote}»</div></div>)}
        <div>{d.analysis.coverage}. Приоритет по известным критериям: {d.points} из {d.weight}. Это не вероятность победы.</div>
        <div>{Object.entries(d.analysis.factors||{}).map(([k,v])=>k+": "+v.join("/")).join(" · ")}</div>
        <b>Совпадения с каталогом, не подтверждение соответствия</b>
        {!!d.analysis.traces?.length&&<details><summary>Возможные модели и артикулы · {d.analysis.traces.length}</summary>{d.analysis.traces.map((x,i)=><p key={i}><b>{x.value}</b> · {x.source}: «{x.quote}»</p>)}</details>}
        {d.analysis.matches.length?d.analysis.matches.map((x,i)=><span key={i}>{x}</span>):"Точных совпадений нет"}
        {active&&<button className="btn secondary" onClick={()=>decision("analyze")}>Повторить анализ</button>}</>}
      {tab==="Документы"&&<>{d.documents.map(f=><div key={f.id}><button className="ti-link" onClick={()=>run(()=>api.download(path+"/files/"+f.id,f.name))}>{f.name}</button> · {categories[f.category]} · {f.status}</div>)}
        <p>Документы с закрытой части площадки добавляются вручную. В новую сделку ГШО передаются оригиналы. При привязке и для ЗИП файлы остаются в лиде.</p>
        {active&&<div className="ti-line"><select value={category} onChange={e=>setCategory(e.target.value)}>{Object.entries(categories).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
          <input type="file" accept=".pdf,.docx,.xlsx,.txt" onChange={e=>{const file=e.target.files?.[0];if(file)void run(()=>api.upload(path+"/files",file,{category,revision:String(d.revision)}));}}/></div>}</>}
      {tab==="История"&&[...d.history].reverse().map((x,i)=><div key={i}><b>{date(x.at)} · {x.by}</b> · {x.action} {x.reason} {x.comment}
        {x.before&&Object.keys(x.before).length>0&&<details><summary>Предыдущие значения</summary><pre>{JSON.stringify(x.before,null,2)}</pre></details>}</div>)}
      {tab==="Решение"&&<><label>Причина отказа по оставшимся позициям <select value={reason} onChange={e=>setReason(e.target.value)}><option value="">Выберите причину</option>{reasons.map(r=><option key={r}>{r}</option>)}</select></label>
        <textarea maxLength={1000} placeholder="Комментарий" value={comment} onChange={e=>setComment(e.target.value)}/>
        <button className="btn" disabled={!reason||reason==="Другое"&&!comment.trim()} onClick={()=>decision("reject")}>Подтвердить отказ</button></>}
      {tab==="Позиции"&&<>
        {!n.complete&&<div className="alert error">Состав не подтверждён. Прочитано {n.rows.length} из {n.total||"неизвестного числа"} позиций. Обновите по ссылке или сверьте вручную.</div>}
        {n.manual&&<b>Перечень подтверждён сотрудником: {n.manual}</b>}
        {active&&(!n.complete||n.manual)&&!d.links.length&&<details><summary>Сверить полный перечень по выгрузке</summary>
          <p>Вставьте из Excel все строки без заголовка: наименование, количество, единица измерения. После сверки доступна подача только целиком.</p>
          <textarea rows={6} value={raw} onChange={e=>setRaw(e.target.value)} placeholder="Три столбца, разделённые табуляцией"/>
          <div className="ti-line"><input className="ti-grow" placeholder="Название файла и лист или пункт документа" value={reference} onChange={e=>setReference(e.target.value)}/>
          <button className="btn secondary" disabled={!raw.trim()||reference.trim().length<3} onClick={()=>run(async()=>{
            const rows=raw.trim().split(/\r?\n/).map((line,i)=>{
              const fields=line.split("\t").map(s=>s.trim());
              const qty=Number(fields[1]?.replace(",","."));
              if(fields.length!==3||!fields[0]||!fields[2]||!Number.isFinite(qty)||qty<=0)throw new Error("Проверьте строку "+(i+1)+": нужны наименование, количество и единица");
              return {name:fields[0],qty,unit:fields[2]};
            });
            await api.post(path+"/verify",{revision:d.revision,rows,reference});
          })}>Подтверждаю полный состав</button></div></details>}
        {n.rows.filter(x=>used.includes(x.no)||!active).map(x=><div key={x.no}>{x.no}. {x.name} · {x.qty} {x.unit}</div>)}
        {active&&<>
          <div className="ti-line"><select value={mode} onChange={e=>setMode(e.target.value)}><option value="gsho">Новая сделка ГШО</option><option value="parts">Новая заявка на запчасти</option><option value="link">Связать с существующей</option></select>
            <select className="ti-grow" value={client} onChange={e=>setClient(e.target.value)}><option value="">Подтвердите клиента</option>{clients.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
          {d.candidates.map(c=><div key={c.number}>{c.exact?"Совпадает номер закупки":"Другой запрос клиента"}: <button className="ti-link" onClick={()=>{setMode("link");setClient(c.client);setNumber(c.number);}}>{c.number} {c.label}</button></div>)}
          {mode==="link"?<input placeholder="Номер сделки или заявки ЗИП" value={number} onChange={e=>setNumber(e.target.value.trim())}/>:<div className="ti-line"><input placeholder="Контакт" maxLength={255} value={contact} onChange={e=>setContact(e.target.value)}/>{mode==="gsho"&&<input className="ti-grow" placeholder="Объект" maxLength={255} value={site} onChange={e=>setSite(e.target.value)}/>}</div>}
          {lines.map((x,i)=>{
            const change=(patch:Partial<typeof x>)=>setLines(lines.map((v,j)=>i===j?{...v,...patch}:v));
            return <div className="ti-item" key={x.no}><label><input type="checkbox" disabled={!n.selective} checked={x.checked} onChange={e=>change({checked:e.target.checked})}/> {x.no}. {x.name}</label>
              <label><input type="number" min={0} disabled={!x.checked} value={x.qty??""} onChange={e=>change({qty:Number(e.target.value)})}/> {x.unit}</label>
              {mode==="gsho"&&x.checked&&<MachineTypeSelect types={types} value={x.machine} onChange={machine=>change({machine})}/>}</div>;
          })}
          {mode==="gsho"&&(d.links.length>0||d.candidates.some(c=>c.exact))&&<label><input type="checkbox" checked={separate} onChange={e=>setSeparate(e.target.checked)}/> Подтверждаю отдельную поставку по тому же номеру</label>}
          <span>Выбрано {chosen.length} из {lines.length}. Неотмеченные останутся на рассмотрении. Заявка на площадку не отправляется.</span>
          <button className="btn" disabled={!client||!n.complete||!chosen.length||chosen.some(x=>!x.qty||mode==="gsho"&&!x.machine)||(mode==="link"?!number:closed(d)||!d.due)} onClick={()=>run(async()=>{
            const result=await api.post<{number:string;warning?:string}>(path+"/convert",{revision:d.revision,kind:mode,client,site,contact,number,separate,
              items:chosen.map(x=>({no:x.no,qty:x.qty,machine:matchType(types,x.machine)?.id||""}))});
            setMsg("Связано: "+result.number+". "+(result.warning||""));
          })}>{mode==="link"?"Подтвердить привязку":mode==="parts"?"Создать заявку на запчасти":"Создать сделку ГШО"}</button>
        </>}</>}
    </div>{busy&&<p role="status">Обработка…</p>}
  </fieldset>;
}
