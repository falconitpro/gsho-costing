import {useState} from "react";
import {api} from "../api";
import type {Position} from "./TechnicalFlow";
import "./calculationBridge.css";

const states={fill:"Заполнить",conflict:"Различие",review:"Проверить",same:"Совпадает",empty:"Нет ответа"};
type Field={key:string;title:string;before:string;after:string;state:keyof typeof states;reason:string;source:string;row?:string};
type Quote={id:string;model:string;amount:string;currency:string;basis:string;updated:string;sameTerms:boolean;samePrice:boolean};
type Preview={token:string;revision:number;count:number;conflicts:number;review:number;pending:number;candidate:boolean;quotes:Quote[];
  recipient:string;fields:Field[];undo:boolean;missing:string[];impacts:string[];canTrial:boolean;currency:string;
  comparison:{name:string;model:string}[]};
type Trial={results:{name:string;cost:number;missing:number}[];warnings:string[]};
type Props={p:Position;base:string;blocked:boolean;run:(work:()=>Promise<unknown>,notice?:string)=>void;
  reload:()=>Promise<void>;compare:()=>void;open:()=>void;inspect:(name:string)=>void};

export default function CalculationBridge({p,base,blocked,run,reload,compare,open,inspect}:Props){
  const [preview,set]=useState<Preview>();
  const [mode,filter]=useState("main");
  const [price,input]=useState("");
  const [quote,choose]=useState<Quote>();
  const [useModel,acceptModel]=useState(false);
  const [trial,show]=useState<Trial>();
  const [tip,advice]=useState("");
  const path=base+"/"+p.id+"/calculation";
  const rows=p.data?.rows||[];
  const read=()=>run(async()=>{
    const d=await api.get<Preview>(path);
    if(d.revision!==p.revision){await reload();throw new Error("Карта изменилась. Повторите сверку.")}
    set(d);filter("main");show(undefined);advice("");acceptModel(false);choose(undefined);input("");
  });
  const apply=(d:Preview,undo=false)=>run(async()=>{
    await api.post(path,{revision:d.revision,token:d.token,undo,use_model:!undo&&useModel});
    set(undefined);await reload();
  },undo?"Перенос отменён. Предыдущие данные восстановлены.":"Позиция обновлена. Подтверждения и решения не изменились.");
  const number=Number(price.replace(",",".").replace(/\s/g,""));
  const d=preview;
  return <section className="calcBridge" aria-label={"Сверка с расчётом: "+p.model}>
    <div className="bhline">
      <div className="cbTitle"><strong>{p.model} × {p.qty}</strong>
        <small>{p.data?.recipient_name} · карта v{p.revision}{!p.factory?" · завод в расчёте не выбран":""}</small></div>
      <button type="button" disabled={blocked} onClick={read}>{d?"Обновить сверку":"Сверить с расчётом"}</button>
      {d&&<button type="button" onClick={()=>set(undefined)}>Свернуть</button>}
    </div>
    {d&&<>
      <div className="cbSteps">
        <div><b>Исходные данные расчёта</b><span>{d.missing.length?"Заполнить: "+d.missing.join(", "):"Основные поля заполнены"}</span></div>
        <div><b>Технические поля позиции</b><span>Пустых обязательных: {d.pending}. Перенос не выдаёт виз.</span></div>
        <div><b>Документы</b><span>Строк для КП: {rows.filter(r=>r.offer).length} · для договора: {rows.filter(r=>r.contract).length}</span></div>
      </div>
      <div className="bhline">
        <button disabled={blocked} onClick={compare}>Сравнить заводы{d.comparison.length?" · альтернатив: "+d.comparison.length:""}</button>
        <button disabled={blocked} onClick={open}>Состав и цена</button>
        <label>Показать <select value={mode} onChange={e=>filter(e.target.value)}>
          <option value="main">Основные поля и перенос</option>
          {Object.entries(states).map(([key,title])=><option key={key} value={key}>{title} ({d.fields.filter(x=>x.state===key).length})</option>)}
          <option value="all">Все поля</option>
        </select></label>
      </div>
      <div className="cbList">
        <div className="cbHead"><b>Поле</b><b>В расчёте</b><b>Из карты</b><b>Действие</b></div>
        {d.fields.filter((x,i)=>mode==="all"||(mode==="main"?i<3||x.state==="fill"||x.state==="conflict":x.state===mode)).map(x=>{
          const key=x.row||(x.key==="model"?"common.model":x.key==="trademark"?"id.brand":"");
          const row=rows.find(r=>r.key===key);
          return <div className="cbRow" key={x.key}>
            <strong>{x.title}</strong><span><small>В расчёте: </small>{x.before||"Не заполнено"}</span>
            <span><small>Из карты: </small>{x.after||"Нет значения"}{x.source&&<em>{x.source}</em>}</span>
            <div><b data-state={x.state}>{states[x.state]}</b>{x.reason&&x.state!=="same"&&<small>{x.reason}</small>}
              {row&&["conflict","review","empty"].includes(x.state)&&<div className="bhline">
                <button disabled={blocked} onClick={()=>inspect(row.name)}>К строке</button>
                {!key.startsWith("id.")&&<button disabled={blocked} onClick={()=>run(async()=>{
                  const a=await api.post<{texts:Record<string,string>}>(base+"/"+p.id+"/ai-row",{key,revision:d.revision});
                  advice(row.name+": "+[a.texts.tip,a.texts.factory].filter(Boolean).join(" "));
                })}>Совет ИИ</button>}
              </div>}
            </div>
          </div>
        })}
      </div>
      {tip&&<p role="status">{tip}</p>}
      <small>Совет ИИ запрашивается отдельно через шлюз CRM по описанию поля, без вложений и цен. Только черновик.</small>
      {d.impacts.length>0&&<details><summary>Проверить перед расчётом · {d.impacts.length}</summary>
        <ul>{d.impacts.map((x,i)=><li key={i}>{x}</li>)}</ul></details>}
      {d.canTrial&&<details><summary>Пробный расчёт без записи</summary>
        <p>Только для оценки. Используются текущие затраты и условия позиции. Неучтённые логистика, сервис и цены других машин могут изменить результат.</p>
        {d.quotes.map(q=><div className="bhline" key={q.id}>
          <span>{q.model} · {new Date(q.updated).toLocaleDateString("ru-RU")} · {q.amount} {q.currency} · {q.basis} · {q.sameTerms?q.samePrice?"Цена совпадает":"Сверить цену и комплектацию":"Другая валюта или базис"}</span>
          {q.sameTerms&&<button disabled={blocked} aria-pressed={q.id===quote?.id} onClick={()=>{choose(q);input(q.amount);show(undefined)}}>Взять цену для пробы</button>}
        </div>)}
        <div className="bhline"><label>Цена за единицу, {d.currency} <input inputMode="decimal" value={price} onChange={e=>{input(e.target.value);show(undefined);choose(undefined)}} disabled={blocked}/></label>
          <button disabled={blocked||!Number.isFinite(number)||number<=0} onClick={()=>run(async()=>{
            show(await api.post<Trial>(path+"/trial",{revision:d.revision,token:d.token,price:number,offer:quote?.id,updated:quote?.updated}));
          })}>Рассчитать без записи</button></div>
        {trial?.results.map((r,i)=><p key={i}>{r.name} · предварительная себестоимость позиции за {p.qty} шт.: <b>{r.cost.toLocaleString("ru-RU")} ₽</b>. Без цены в варианте: {r.missing}.</p>)}
        {trial?.warnings.map((w,i)=><small key={i}>{w}</small>)}
      </details>}
      {d.candidate&&<label><input type="checkbox" checked={useModel} disabled={blocked} onChange={e=>acceptModel(e.target.checked)}/> Взять {d.fields[1].after} из черновика для расчёта. Не подтверждает модель от имени завода.</label>}
      <div className="bhline">
        {d.count>0||useModel?<button className="bhmain" disabled={blocked} onClick={()=>apply(d)}>Заполнить пустые поля · {d.count+Number(useModel)}</button>:<b>Нет однозначных полей для переноса</b>}
        {d.undo&&<button disabled={blocked} onClick={()=>apply(d,true)}>Отменить последний перенос</button>}
        <span>Различий: {d.conflicts} · на проверку: {d.review}</span>
      </div>
      <small>Переносится весь набор «Заполнить», независимо от фильтра. Существующие значения и цена не заменяются. Отмена доступна до следующих изменений.</small>
    </>}
  </section>;
}
