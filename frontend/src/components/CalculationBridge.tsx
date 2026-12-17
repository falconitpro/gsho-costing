import {useState} from "react";
import {api} from "../api";
import type {Position} from "./TechnicalFlow";
import "./calculationBridge.css";
import FactDesk,{type Fact} from "./FactDesk";

const states={draft:"Для оценки",working:"В подборке",fill:"Заполнить",conflict:"Различие",review:"Проверить",same:"Совпадает",empty:"Нет ответа"};
const aiTitles={tip:"Рекомендация",factory:"Запрос заводу",alternative:"Вариант исполнения",client:"Вопрос клиенту",clientReview:"Описание отличия",comment:"Для коллег"};
type Advice={texts:Record<string,string>;ai:string[];source:string};
type Field={reviewGroup?:string;analysis?:string;cellVerified?:boolean;key:string;title:string;before:string;after:string;state:keyof typeof states;reason:string;source:string;row?:string;fact?:Fact;proof?:{kind:"quote"|"archive";links?:number;text?:string}};
type Quote={id:string;model:string;amount:string;currency:string;basis:string;updated:string;sameTerms:boolean;samePrice:boolean};
type Preview={token:string;revision:number;count:number;conflicts:number;review:number;pending:number;candidate:boolean;quotes:Quote[];
  available:number;working:number;drafts:number;allowEdition:boolean;batch?:{id:string;positions:string[]}|null;
  undoWork:boolean;editions:{battery:string;mass:number[];payload:number[];sources:string[];mixed:boolean}[];
  recipient:string;fields:Field[];undo:boolean;missing:string[];impacts:string[];canTrial:boolean;currency:string;
  comparison:{name:string;model:string}[]};
type Trial={results:{name:string;cost:number;missing:number}[];warnings:string[];working:{title:string;value:string;source:string}[]};
type Props={p:Position;base:string;blocked:boolean;run:(work:()=>Promise<unknown>,notice?:string)=>void;
  reload:()=>Promise<void>;compare:()=>void;open:()=>void;inspect:(name:string)=>void};

const evidence=(x:Field)=>x.proof?.kind==="quote"?"Только цитата · оригинала в архиве нет: "+x.proof.text:x.proof?.kind==="archive"?"Проверено по XLSX"+((x.proof.links||0)>1?" · связанная строка":""):"Источник загрузки";
type Packet={p:Position;d:Preview};
function reviewGroups(fields:Field[]){
  const groups=new Map<string,Field[]>();
  for(const x of fields){
    const key=x.reviewGroup||x.fact?.id||x.key;
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key)?.push(x);
  }
  return [...groups.values()];
}
export function WorkingBatch({positions,base,blocked,run,reload}:Pick<Props,"base"|"blocked"|"run"|"reload">&{positions:Position[]}){
  const [packet,set]=useState<Packet[]>([]);
  const [selected,select]=useState<string[]>([]);
  const [filter,change]=useState("draft");
  const id=(p:Position,x:Field)=>p.id+":"+x.key;
  const read=()=>run(async()=>{
    set([]);select([]);change("draft");
    const next:Packet[]=[];
    for(const p of positions){
      const d=await api.get<Preview>(base+"/"+p.id+"/calculation");
      if(d.revision!==p.revision){await reload();throw new Error("Изменилась карта. Обновите общую сверку.")}
      next.push({p,d});
    }
    set(next);select(next.flatMap(({p,d})=>d.fields.filter(x=>x.state==="draft"&&x.proof?.kind!=="quote").map(x=>id(p,x))));
  });
  const parts=packet.map(({p,d})=>({pid:p.id,revision:d.revision,token:d.token,keys:d.fields.filter(x=>x.state==="draft"&&selected.includes(id(p,x))).map(x=>x.key)}));
  const active=parts.filter(x=>x.keys.length);
  const groups=packet.flatMap(({d})=>d.batch?[d.batch]:[]).filter((b,i,a)=>a.findIndex(v=>v.id===b.id)===i);
  const apply=(undo?:string[])=>run(async()=>{
    const list=undo?parts.filter(x=>undo.includes(x.pid)).map(x=>({...x,keys:[]})):active;
    if(!undo&&list.length===1){
      const [part]=list;
      await api.post(base+"/"+part.pid+"/calculation",{revision:part.revision,token:part.token,work_keys:part.keys});
    }else await api.post(base+"/batch/working",{parts:list,undo:!!undo});
    set([]);select([]);await reload();
  },undo?"Общая подборка отменена.":"Подборка сохранена для оценки. Подтверждения завода не изменены.");
  const category=(x:Field)=>x.state==="review"||x.state==="conflict"?"review":x.state;
  const total=packet.flatMap(({d})=>d.fields);
  return <section className="calcBridge cbBatch" aria-label="Общая сверка машин">
    <div className="bhline"><div className="cbTitle"><strong>Предварительная оценка · машин: {positions.length}</strong>
      <small>Сверка с исходниками без записи. Официальные поля и визы остаются без изменений.</small></div>
      <button className="bhmain" disabled={blocked} onClick={read}>{packet.length?"Обновить общую сверку":"Сверить все машины"}</button>
      {!!packet.length&&<button disabled={blocked} onClick={()=>set([])}>Свернуть</button>}</div>
    {!!packet.length&&<>
      <FactDesk key={packet.map(x=>x.d.token).join()} packet={packet} base={base} blocked={blocked} run={run} reload={reload}
        chosen={(pid,key)=>selected.includes(pid+":"+key)} toggle={(pid,keys,on)=>{
          const ids=keys.map(k=>pid+":"+k);select(on?[...new Set([...selected,...ids])]:selected.filter(k=>!ids.includes(k)));change("draft");
        }}/>
      <div className="bhline">{[["draft","Для оценки"],["working","В подборке"],["review","Проверить отдельно"],["empty","Нет ответа"]].map(([k,label])=>
        <button key={k} aria-pressed={filter===k} onClick={()=>change(k)}>{label} · {total.filter(x=>category(x)===k).length}</button>)}</div>
      {filter==="draft"&&<small>Снимите отметки с сомнительных значений. Строки без оригинала выбираются вручную. Поля официального переноса доступны в сверке отдельной машины.</small>}
      {filter==="review"&&<small>Групп для просмотра: {packet.reduce((n,x)=>n+reviewGroups(x.d.fields.filter(f=>category(f)==="review")).length,0)}. Совпадение с ячейкой не подтверждает соответствие ТЗ. Проверяйте каждую строку.</small>}
      {packet.map(({p,d},i)=>{
        const visible=d.fields.filter(x=>category(x)===filter);
        const eligible=visible.filter(x=>x.proof?.kind!=="quote").map(x=>id(p,x));
        return <details key={p.id} open={filter==="draft"}>
          <summary>{p.model||"Машина "+(i+1)} · v{d.revision} · строк: {visible.length}{filter==="draft"?" · выбрано "+parts[i].keys.length:""}</summary>
          {filter==="draft"&&visible.length>0&&<div className="bhline">
            <button onClick={()=>select([...new Set([...selected,...eligible])])}>Выбрать с источником</button>
            <button onClick={()=>select(selected.filter(k=>!k.startsWith(p.id+":")))}>Снять все по машине</button>
          </div>}
          {filter==="review"?<div className="factList">{reviewGroups(visible).map(([first,...rest])=>
            <details key={first.key} className="factCard" data-lane={first.fact?.lane}>
              <summary>{first.reviewGroup||first.fact?.name||first.title} · {rest.length+1} · {first.fact?.lane==="diff"?"Отклонение":first.fact?.lane==="conflict"?"Противоречие":"Проверить"}</summary>
              {[first,...rest].map(x=><div key={x.key} className="cbSteps">
                <strong>{x.title}<small>{x.before&&"В расчёте: "+x.before}</small></strong>
                <span>{x.after}<small>{x.source}</small></span>
                <small>{x.cellVerified?"Ячейка совпала · ":""}{x.analysis} · {x.reason}</small>
              </div>)}
            </details>)}</div>:<div className="cbList">{visible.map(x=><label key={x.key} className="cbRow">
            <strong>{filter==="draft"&&<input type="checkbox" checked={selected.includes(id(p,x))} disabled={blocked}
              onChange={e=>select(e.target.checked?[...selected,id(p,x)]:selected.filter(k=>k!==id(p,x)))}/>} {x.title}</strong>
            <span>{x.after||"Нет значения"}</span><small>{x.source||"Нет источника"}</small>
            <small>{filter==="draft"||filter==="working"?evidence(x):x.reason||states[x.state]}</small>
            {x.analysis&&<small>{x.cellVerified?"Ячейка совпала · ":""}{x.analysis}</small>}
          </label>)}</div>}
        </details>
      })}
      {filter==="draft"&&<div className="bhline"><button className="bhmain" disabled={blocked||!active.length} onClick={()=>apply()}>Добавить для оценки · {selected.length}</button>
        <small>Машин: {active.length}. {active.length===1?"Отмена в сверке выбранной машины. ":""}Следующая правка может сделать отмену недоступной.</small></div>}
      {groups.map(g=>g.positions.every(pid=>packet.some(x=>x.p.id===pid&&x.d.batch?.id===g.id))?
        <button key={g.id} disabled={blocked} onClick={()=>apply(g.positions)}>Отменить общую подборку · {packet.filter(x=>g.positions.includes(x.p.id)).map(x=>x.p.model).join(", ")}</button>:
        <small key={g.id}>Одна из карт изменилась. Частичная отмена недоступна.</small>)}
    </>}
  </section>;
}

export default function CalculationBridge({p,base,blocked,run,reload,compare,open,inspect}:Props){
  const [preview,set]=useState<Preview>();
  const [mode,filter]=useState("main");
  const [price,input]=useState("");
  const [quote,choose]=useState<Quote>();
  const [useModel,acceptModel]=useState(false);
  const [trial,show]=useState<Trial>();
  const [tip,advice]=useState<(Advice & {name:string})>();
  const [battery,pick]=useState("");
  const [gates,release]=useState<{blockers:string[];contract:string[];items:{revision:number}[]}>();
  const [skip,omit]=useState<string[]>([]);
  const path=base+"/"+p.id+"/calculation";
  const rows=p.data?.rows||[];
  const read=()=>run(async()=>{
    const d=await api.get<Preview>(path);
    if(d.revision!==p.revision){await reload();throw new Error("Карта изменилась. Повторите сверку.")}
    set(d);filter("main");show(undefined);advice(undefined);acceptModel(false);choose(undefined);input("");pick("");omit(d.fields.filter(x=>x.state==="draft"&&x.proof?.kind==="quote").map(x=>x.key));release(undefined);
  });
  const apply=(d:Preview,undo=false,identityOnly=false)=>run(async()=>{
    await api.post(path,{revision:d.revision,token:d.token,undo,use_model:!undo&&useModel,identity_only:identityOnly});
    set(undefined);await reload();
  },undo?d.undoWork?"Отменено последнее изменение подборки.":"Перенос отменён. Предыдущие данные восстановлены.":"Позиция обновлена. Подтверждения и решения не изменились.");
  const number=Number(price.replace(",",".").replace(/\s/g,""));
  const d=preview;
  const identity=d?.fields.filter(x=>["factory_id","model","trademark"].includes(x.key)&&
    (x.state==="fill"||(x.key==="model"&&useModel)))||[];
  const selected=d?.fields.filter(x=>x.state==="draft"&&!skip.includes(x.key)).map(x=>x.key)||[];
  const external=rows.filter(r=>!r.internal);
  const deviations=external.filter(r=>r.preliminary?.result==="mismatch"&&!r.offer);
  const ask=(key:string,name:string)=>run(async()=>{
    if(!d)return;
    advice(undefined);
    const a=await api.post<Advice>(base+"/"+p.id+"/ai-row",{key,revision:d.revision});
    advice({...a,name});
  });
  return <section className="calcBridge" aria-label={"Сверка с расчётом: "+p.model}>
    <div className="bhline">
      <div className="cbTitle"><strong>{p.model} × {p.qty}</strong>
        <small>{p.data?.recipient_name} · карта v{p.revision}{!p.factory?" · завод в расчёте не выбран":""}</small></div>
      <button type="button" disabled={blocked} onClick={read}>{d?"Обновить сверку":"Сверить с расчётом"}</button>
      {d&&<button type="button" onClick={()=>set(undefined)}>Свернуть</button>}
    </div>
    {d&&<>
      <FactDesk key={d.token} packet={[{p,d}]} base={base} blocked={blocked} run={run} reload={async()=>{set(undefined);await reload()}} inspect={inspect}
        chosen={(_,key)=>!skip.includes(key)} toggle={(_,keys,on)=>{omit(on?skip.filter(k=>!keys.includes(k)):[...new Set([...skip,...keys])]);filter("draft")}}/>
      <div className="cbSteps">
        <div><b>Предварительная оценка</b><span>В подборке: {d.working} · можно добавить: {d.drafts}</span>
          <small>Из {d.pending} пустых технических полей для {d.available} есть данные в карте, включая спорные.</small></div>
        <div><b>Официальный расчёт</b><span>{d.missing.length?"Заполнить: "+d.missing.join(", "):"Основные поля заполнены"}</span>
          <small>Обязательных технических полей без записи: {d.pending}</small></div>
        <div><b>Документы · всего строк: {external.length}</b><span>КП: {external.filter(r=>r.offer).length} · договор: {external.filter(r=>r.contract).length}</span>
          <small>Заказ заводу: {external.filter(r=>!r.answer?.confirmed).length} без подтверждения.</small>
          <button disabled={blocked} onClick={()=>run(async()=>{
            release(undefined);
            const status=await api.get<NonNullable<typeof gates>>(base+"/release/status?pid="+encodeURIComponent(p.id));
            if(status.items[0]?.revision!==d.revision)throw new Error("Карта изменилась. Обновите сверку.");
            release(status);
          })}>Проверить выпуск по машине</button></div>
      </div>
      {gates&&<div className="cbOptions" role="status"><b>Условия выпуска по машине</b>
        <p>Для КП: {gates.blockers.join(" · ")||"блокировок по машине нет"}</p>
        <p>Для договора и заказа: {gates.blockers.length?"сначала устранить причины по КП. ":""}{gates.contract.join(" · ")||"Дополнительных ограничений по строкам нет."}</p>
        <small>Проверка не выпускает документ и не заменяет проверку всей сделки.</small></div>}
      <div className="bhline cbFocus">
        {d.drafts>0&&<button className="bhmain" onClick={()=>filter("draft")}>Проверить пакетом · {d.drafts}</button>}
        <button aria-pressed={mode==="exceptions"} onClick={()=>filter("exceptions")}>Исключения · {d.review+d.conflicts}</button>
        <button aria-pressed={mode==="empty"} onClick={()=>filter("empty")}>Без ответа · {d.fields.filter(x=>x.state==="empty").length}</button>
        {d.working>0&&<button onClick={()=>filter("working")}>В подборке · {d.working}</button>}
      </div>
      {deviations.length>0&&<details className="cbAlerts"><summary>Возможные отклонения · {deviations.length}</summary>
        {deviations.map(r=><div className="bhline" key={r.key}><b>{r.name}</b>
          <span>ТЗ: {r.requirement} · ответ: {r.answer?.value} · {r.preliminary?.reason}</span>
          {r.insight&&<small>{r.insight.text} {r.insight.question}</small>}
          <button disabled={blocked} onClick={()=>inspect(r.name)}>К строке</button>
          {!r.blocked&&!r.key.startsWith("id.")&&<button disabled={blocked} onClick={()=>ask(r.key,r.name)}>Варианты ответа ИИ</button>}
        </div>)}</details>}
      {d.editions.length>0&&<details open className="cbOptions"><summary>Исполнения АКБ · по материалам завода</summary>
        {d.editions.map(e=><div key={e.battery}>
          <b>{e.battery} кВт·ч</b> · снаряжённая масса: {e.mass.length?e.mass.join(" / ")+" кг":"нет данных"} · нагрузка: {e.payload.length?e.payload.join(" / ")+" кг":"нет данных"}
          <small>{e.sources.join(" · ")}</small>
          {e.mixed||e.mass.length>1||e.payload.length>1?<b>Разные источники или значения. Запросите уточнение.</b>:null}
        </div>)}
        <small>Сверьте батарею, нагрузку и цену. Для пробы можно выбрать массу ниже, если она не задана в логистике. Это не выбор модели для заказа.</small>
      </details>}
      {tip&&<aside className="cbOptions" role="status"><div className="bhline"><b>{tip.name} · черновики</b><button onClick={()=>advice(undefined)}>Закрыть</button></div>
        {Object.entries(aiTitles).map(([k,title])=>tip.texts[k]&&<p key={k}><b>{title} · {tip.ai.includes(k)?"ИИ":"по правилам CRM"}</b><br/>{tip.texts[k]}</p>)}
        <small>{tip.source} · Ничего не отправлено</small></aside>}
      <div className="bhline">
        <button disabled={blocked} onClick={compare}>Сравнить заводы{d.comparison.length?" · альтернатив: "+d.comparison.length:""}</button>
        <button disabled={blocked} onClick={open}>Состав и цена</button>
        <label>Показать <select value={mode} onChange={e=>filter(e.target.value)}>
          <option value="main">Основные поля и перенос</option>
          <option value="exceptions">Исключения</option>
          {Object.entries(states).map(([key,title])=><option key={key} value={key}>{title} ({d.fields.filter(x=>x.state===key).length})</option>)}
          <option value="all">Все поля</option>
        </select></label>
      </div>
      {mode==="draft"&&<div className="cbOptions">
        <b>Рабочая подборка · {selected.length} из {d.drafts}</b>
        <small>Проверьте источники и снимите отметки с сомнительных строк. Сохранится новая ревизия только для оценки, без заполнения официальных полей и без подтверждения завода.</small>
        <div className="bhline"><button onClick={()=>omit(d.fields.filter(x=>x.state==="draft"&&x.proof?.kind==="quote").map(x=>x.key))}>Выбрать с источником</button>
        <button onClick={()=>omit(d.fields.filter(x=>x.state==="draft").map(x=>x.key))}>Снять все</button>
        <button className="bhmain" disabled={blocked||!selected.length} onClick={()=>run(async()=>{
          await api.post(path,{revision:d.revision,token:d.token,work_keys:selected});
          set(undefined);await reload();
        },"Подборка сохранена для оценки. Решения и подтверждения не изменены.")}>Добавить для оценки · {selected.length}</button></div>
      </div>}
      <div className="cbList" key={mode}>
        <div className="cbHead"><b>Поле</b><b>В расчёте</b><b>Из карты</b><b>Действие</b></div>
        {d.fields.filter((x,i)=>mode==="all"||(mode==="main"?i<3||x.state==="fill"||x.state==="conflict":mode==="exceptions"?["conflict","review"].includes(x.state):x.state===mode)).map(x=>{
          const key=x.row||(x.key==="model"?"common.model":x.key==="trademark"?"id.brand":"");
          const row=rows.find(r=>r.key===key);
          return <div className="cbRow" key={x.key}>
            <strong>{mode==="draft"&&<input type="checkbox" aria-label={"Для оценки: "+x.title} checked={!skip.includes(x.key)} onChange={e=>omit(e.target.checked?skip.filter(k=>k!==x.key):[...skip,x.key])}/>} {x.title}</strong><span><small>В расчёте: </small>{x.before||"Не заполнено"}</span>
            <span><small>Из карты: </small>{x.after||"Нет значения"}{x.source&&<em>{x.source}</em>}{x.proof&&<em>{evidence(x)}</em>}</span>
            <div><b data-state={x.state}>{states[x.state]}</b>{x.reason&&x.state!=="same"&&<small>{x.reason}</small>}
              {x.analysis&&<small>{x.cellVerified?"Ячейка совпала · ":""}{x.analysis}</small>}
              {row&&["conflict","review","empty"].includes(x.state)&&<div className="bhline">
                <button disabled={blocked} onClick={()=>inspect(row.name)}>К строке</button>
                {!row.blocked&&!key.startsWith("id.")&&<button disabled={blocked} onClick={()=>ask(key,row.name)}>Совет ИИ</button>}
              </div>}
            </div>
          </div>
        })}
      </div>
      <small>Совет ИИ запрашивается отдельно через шлюз CRM по описанию поля, без вложений и цен. Только черновик.</small>
      {d.impacts.length>0&&<details><summary>Проверить перед расчётом · {d.impacts.length}</summary>
        <ul>{d.impacts.map((x,i)=><li key={i}>{x}</li>)}</ul></details>}
      {d.canTrial&&<details><summary>Пробный расчёт без записи</summary>
        {d.allowEdition&&d.editions.some(e=>!e.mixed&&e.mass.length===1&&e.payload.length<=1)&&<label>Масса для распределения затрат по весу
          <select value={battery} onChange={e=>{pick(e.target.value);show(undefined);choose(undefined);input("")}}>
            <option value="">Без подстановки</option>
            {d.editions.filter(e=>!e.mixed&&e.mass.length===1&&e.payload.length<=1).map(e=><option key={e.battery} value={e.battery}>{e.battery} кВт·ч · {e.mass[0]} кг/шт.</option>)}
          </select></label>}
        <p>Только для оценки. Используются текущие затраты и условия позиции. Неучтённые логистика, сервис и цены других машин могут изменить результат.</p>
        {d.quotes.map(q=><div className="bhline" key={q.id}>
          <span>{q.model} · {new Date(q.updated).toLocaleDateString("ru-RU")} · {q.amount} {q.currency} · {q.basis} · {q.sameTerms?q.samePrice?"Цена совпадает":"Сверить цену и комплектацию":"Другая валюта или базис"}</span>
          {q.sameTerms&&<button disabled={blocked} aria-pressed={q.id===quote?.id} onClick={()=>{choose(q);input(q.amount);show(undefined)}}>Взять цену для пробы</button>}
        </div>)}
        <div className="bhline"><label>Цена за единицу, {d.currency} <input inputMode="decimal" value={price} onChange={e=>{input(e.target.value);show(undefined);choose(undefined)}} disabled={blocked}/></label>
          <button disabled={blocked||!Number.isFinite(number)||number<=0} onClick={()=>run(async()=>{
            show(await api.post<Trial>(path+"/trial",{revision:d.revision,token:d.token,price:number,offer:quote?.id,updated:quote?.updated,battery}));
          })}>Рассчитать без записи</button></div>
        {trial?.results.map((r,i)=><p key={i}>{r.name} · предварительная себестоимость позиции за {p.qty} шт.: <b>{r.cost.toLocaleString("ru-RU")} ₽</b>. Без цены в варианте: {r.missing}.</p>)}
        {trial?.warnings.map((w,i)=><small key={i}>{w}</small>)}
        {!!trial?.working.length&&<details><summary>Основания оценки · {trial.working.length}</summary>
          <small>Справочно, не изменяют формулу стоимости. Масса подставляется только при выборе исполнения.</small>
          {trial.working.map((x,i)=><p key={i}>{x.title}: {x.value}<small>{x.source}</small></p>)}</details>}
      </details>}
      {d.candidate&&<label><input type="checkbox" checked={useModel} disabled={blocked} onChange={e=>acceptModel(e.target.checked)}/> Взять {d.fields[1].after} из черновика для расчёта. Не подтверждает модель от имени завода.</label>}
      <div className="bhline">
        {mode==="main"&&!!identity.length&&identity.length<d.count+Number(useModel)&&
          <button disabled={blocked} onClick={()=>apply(d,false,true)}>Заполнить только реквизиты: {identity.map(x=>x.title).join(", ")}</button>}
        {mode!=="draft"&&(d.count>0||useModel?<button className="bhmain" disabled={blocked} onClick={()=>apply(d)}>Заполнить пустые поля · {d.count+Number(useModel)}</button>:<b>Нет однозначных полей для переноса</b>)}
        {d.batch?<small>Для отмены перейдите в общую сверку всех машин.</small>:d.undo&&<button disabled={blocked} onClick={()=>apply(d,true)}>{d.undoWork?"Отменить изменение подборки":"Отменить последний перенос"}</button>}
        <span>Различий: {d.conflicts} · на проверку: {d.review}</span>
      </div>
      <small>Переносится весь набор «Заполнить», независимо от фильтра. Существующие значения и цена не заменяются. Отмена доступна до следующих изменений.</small>
    </>}
  </section>;
}
