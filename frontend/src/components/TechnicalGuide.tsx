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

export default function TechnicalGuide({list,blocked,open,source,editable}:{
  source:(p:Position,no:number)=>void;editable:boolean;
  list:Position[];blocked:boolean;open:(p:Position,title:string,keys:string[])=>void;
}) {
  const [active,expand]=useState(false);
  const [topic,choose]=useState(0);
  const [query,find]=useState("");
  const t=topics[topic];
  const [limit,more]=useState(5);
  const clean=(s:string)=>s.toLowerCase().replace(/ё/g,"е");
  const words=clean(query).replace(/№/g," ").split(/[^а-яa-z0-9]+/).filter(w=>w && !["где","какой","какая","найди","покажи","строка","по","у","что","про"].includes(w));
  const matches=(name:string,section:string,no?:number|string)=>words.length>0 && words.every(w=>
    /^\d+$/.test(w) ? String(no)===w : clean(name+" "+section).includes(w.replace(/(ами|ого|ой|ая|ом|а|у|ы|и)$/,"") || w));
  return <details className="bhdeltas" onToggle={e=>expand(e.currentTarget.open)}>
    <summary>Помощник · найти причины и исходные строки</summary>
    {active && <>
      <div className="bhline">
        <input type="search" placeholder="Например: что изменилось?" aria-label="Вопрос помощнику"
          value={query} onChange={e=>{
            const value=e.target.value;
            find(value);more(5);
            choose(value ? [4,5,3,1,0,2].find(i=>topics[i][1].test(value.toLowerCase())) ?? -1 : 0);
          }}/>
        <select aria-label="Вопросы по карте" value={topic} onChange={e=>{choose(Number(e.target.value));find("");more(5)}}>
          <option disabled value={-1}>Выберите тему</option>
          {topics.map(([label],i)=><option key={label} value={i}>{label}</option>)}
        </select>
      </div>
      <small>Проверка по данным сделки без отправки. Прежняя таблица не заменяет ответ завода. Итоговый допуск проверяется в «Документах».</small>
      {/письм|отправ/.test(clean(query)) && <p>Скачивание не означает отправку. Проверьте адресата и приложите файл к письму вручную.</p>}
      {/паспорт|аналог/.test(clean(query)) && <p>Сверьте модель, исполнение и страницу паспорта. Данные аналога требуют подтверждения заводом.</p>}
      {/заключен/.test(clean(query)) && <p>Для заключения проверьте отклонения, условия допуска в КП и договор и решения КД или ЗГД.</p>}
      {list.map(p=>{
        if(!p.data || p.stale) {
          const rows=(p.preliminary||[]).filter(r=>r.state!=="internal" && (
            !t ? matches(r.name,r.section,r.no) : topic===0 ? !!r.requirement || !!r.value : topic===2 ? !!r.requirement :
            topic===3 ? r.state==="diff" || r.state==="review" : false
          )).sort((a,b)=>Number(b.state==="diff")-Number(a.state==="diff"));
          return <section key={p.id}>
            <p><b>{p.model} · прежняя таблица</b> · {![0,2,3,-1].includes(topic)?"нужна актуальная карта":"строк: "+rows.length}</p>
            {rows.slice(0,limit).map((r,i)=><details key={r.no+":"+i}>
              <summary>№ {r.no} · {r.name} · {r.state==="diff"?"Отклонение":r.state==="review"?"Проверить":"Нет подтверждения"}</summary>
              <p>ТЗ: {r.requirement || "не задано"} · В таблице: {r.value || "нет значения"} · {r.unit}</p>
              <small>{r.question?.[1] || r.reason || "Запросите подтверждение завода"} · {r.source || r.section}</small>
              <button disabled={blocked} onClick={()=>source(p,r.no)}>{editable?"К строке конструктора":"К исходной строке"}</button>
            </details>)}
            {rows.length>limit && <button onClick={()=>more(limit+10)}>Показать ещё</button>}
          </section>;
        }
        const found=p.data.rows.filter(r=>!r.internal && (t?t[2](r):matches(r.name,r.section,r.source?.position)));
        return <section key={p.id}>
          <p><b>{p.model} · v{p.revision}</b> · строк: {found.length}</p>
          {found.slice(0,4).map(r=><div className="bhline" key={r.key}>
            <button disabled={blocked} onClick={()=>open(p,r.name,[r.key])}>{r.name}</button>
            <span>{topic===1 && (r.previous?.value || "Нет значения")+" → "}{r.answer?.value || "Нет ответа"} · {r.label}</span>
            <small>{[r.source?.file,r.source?.sheet,r.source?.page,r.answer?.file,r.answer?.evidence].filter(Boolean).join(" · ") || "Источник не указан"}</small>
          </div>)}
          {found.length>4 && <button disabled={blocked} onClick={()=>open(p,t?.[0] || query,found.map(r=>r.key))}>Все строки · {found.length}</button>}
        </section>;
      })}
    </>}
  </details>;
}
