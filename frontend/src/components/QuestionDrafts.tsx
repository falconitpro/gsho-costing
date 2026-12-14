import { useState } from "react";
import type { Position } from "./TechnicalFlow";
import {api} from "../api";

type Entry={id:number;pid:string;revision:number;target:string;lang:string;due?:string;count:number;author:string;at:string};
export default function QuestionDrafts({base,positions,download}:{base:string;positions:Position[];download:(path:string)=>void}) {
  const [entries,log]=useState<Entry[]>([]);
  const [busy,wait]=useState(false);
  const [notice,tell]=useState("");
  async function reload(p?:Position, recipient?:string) {
    wait(true);tell("");
    try {
      if (p) await api.post(base+"/"+p.id+"/question-log",{revision:p.revision,recipient,lang,due:due||null});
      log(await api.get<Entry[]>(base+"/question-log"));
      if(p) tell("Подготовка зафиксирована. Письмо не отправлялось.");
    } catch(e){tell((e as Error).message);} finally{wait(false);}
  }
  const [lang, language] = useState("ru");
  const [due, deadline] = useState("");
  const groups = positions.flatMap(p => p.stale || !p.data ? [] : ["client","factory"].map(to => {
    const rows = p.data!.rows.filter(r => !r.blocked && !r.internal && !r.offer && !!r.question &&
      (to === "client" ? r.clientCheck || r.quality?.some(n=>n.field === "requirement") : r.question[0] === "factory"));
    return {p,to,rows};
  }).filter(g=>g.rows.length));
  return <details className="dqEffect" onToggle={e=>{if(e.currentTarget.open) void reload()}}><summary>Дозапросы · черновиков: {groups.length} · история</summary>
    {notice && <p role="status">{notice}</p>}
    {groups.length>0 && <>
    <div className="bhline">
      <label>Язык письма <select value={lang} onChange={e=>language(e.target.value)}>
        <option value="ru">Русский</option><option value="zh">中文</option><option value="en">English</option>
      </select></label>
      <label>Ответ до <input type="date" value={due} onChange={e=>deadline(e.target.value)}/></label>
    </div>
    {groups.map(({p,to,rows})=>{
      const title=to==="client"?"Клиент":p.data!.recipient_name;
      const message=lang==="zh"?"您好！请逐项核对附件中的技术问题，并提供确认依据。":
        lang==="en"?"Please review each technical question in the attachment and provide supporting details.":
        to==="client"?"Просим уточнить требования и допустимые пределы по пунктам приложения.":"Просим подтвердить или исправить каждый параметр в приложении и указать основание ответа.";
      return <details key={p.id+to+p.revision}><summary>{title} · {p.model} · v{p.revision} · {rows.length} вопросов</summary>
        <textarea aria-label="Текст письма" rows={4} readOnly value={p.model+" · v"+p.revision+"\n"+message+(due?"\n"+({ru:"Ответ до ",zh:"请于以下日期前回复：",en:"Reply by "} as Record<string,string>)[lang]+due:"")}/>
        <ul>{rows.map(r=><li key={r.key}>{r.name} · {r.requirement || "Уточнить значение"}</li>)}</ul>
        <button onClick={()=>download("/"+p.id+"/questions/"+to+"?revision="+p.revision)}>Скачать вопросы Excel</button>
        <button disabled={busy} onClick={()=>void reload(p,to)}>Записать подготовку без отправки</button>
      </details>;
    })}
    <small>Без отправки. Для автоматической загрузки ответа используйте опросник из «Запроса заводу».</small>
    </>}
    <h4>Журнал подготовки · последние 100 записей сделки</h4>
    {entries.filter(x=>positions.some(p=>p.id===x.pid)).map(x=><p key={x.id}>
      {new Date(x.at).toLocaleString("ru-RU")} · {x.author} · {positions.find(p=>p.id===x.pid)?.model} · v{x.revision} · {x.target} · {x.lang} · вопросов: {x.count} {x.due && " · срок "+x.due}
    </p>)}
  </details>;
}
