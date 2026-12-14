import { useState } from "react";
import type { Position } from "./TechnicalFlow";

type Line = NonNullable<Position["data"]>["rows"][number];
const topics: [string, RegExp, (r:Line)=>boolean][] = [
  ["Что мешает договорной спецификации?", /договор|спецификац|блокир|мешае/, r=>!r.contract],
  ["Что изменилось в ответах?", /измен|предыдущ|редакц|было/, r=>!!r.previous],
  ["Какие требования не подтверждены заводом?", /подтвер|завод|требован/, r=>!!r.requirement && !r.answer?.confirmed],
  ["Что требует оценки КД или ЗГД?", /отклон|соглас|згд|решени/, r=>!r.offer && (r.state==="review" || r.state==="diff")],
  ["Какие решения связаны с затратами?", /себестоим|затрат|опци|монтаж|дооснащ/, r=>r.decision?.kind==="local"],
  ["Что допущено только в КП?", /предложен|кп/, r=>r.offer && !r.contract],
];

export default function TechnicalGuide({list,blocked,open}:{
  list:Position[];blocked:boolean;open:(p:Position,title:string,keys:string[])=>void;
}) {
  const [active,expand]=useState(false);
  const [topic,choose]=useState(0);
  const [query,find]=useState("");
  const t=topics[topic];
  return <details className="bhdeltas" onToggle={e=>expand(e.currentTarget.open)}>
    <summary>Помощник · найти причины и исходные строки</summary>
    {active && <>
      <div className="bhline">
        <input type="search" placeholder="Например: что изменилось?" aria-label="Вопрос помощнику"
          value={query} onChange={e=>{
            const value=e.target.value;
            find(value);choose(value ? topics.findIndex(x=>x[1].test(value.toLowerCase())) : 0);
          }}/>
        <select aria-label="Вопросы по карте" value={topic} onChange={e=>{choose(Number(e.target.value));find("")}}>
          <option disabled value={-1}>Выберите тему</option>
          {topics.map(([label],i)=><option key={label} value={i}>{label}</option>)}
        </select>
      </div>
      <small>Локальная проверка по темам, только актуальные карты. Допуск строк не заменяет проверку всего комплекта в «Документах».</small>
      {!t && <p>Не удалось определить тему. Выберите вопрос из списка.</p>}
      {t && list.map(p=>{
        if(!p.data || p.stale) return <p key={p.id}>{p.model}: нужна актуальная карта.</p>;
        const found=p.data.rows.filter(r=>!r.internal && t[2](r));
        return <section key={p.id}>
          <p><b>{p.model} · v{p.revision}</b> · строк: {found.length}</p>
          {found.slice(0,4).map(r=><div className="bhline" key={r.key}>
            <button disabled={blocked} onClick={()=>open(p,r.name,[r.key])}>{r.name}</button>
            <span>{topic===1 && (r.previous?.value || "Нет значения")+" → "}{r.answer?.value || "Нет ответа"} · {r.label}</span>
            <small>{[r.source?.file,r.source?.sheet,r.source?.page,r.answer?.file,r.answer?.evidence].filter(Boolean).join(" · ") || "Источник не указан"}</small>
          </div>)}
          {found.length>4 && <button disabled={blocked} onClick={()=>open(p,t[0],found.map(r=>r.key))}>Все строки · {found.length}</button>}
        </section>;
      })}
    </>}
  </details>;
}
