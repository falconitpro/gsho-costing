import { useState } from "react";
import type { Position } from "./TechnicalFlow";

export default function QuestionDrafts({positions,download}:{positions:Position[];download:(path:string)=>void}) {
  const [lang, language] = useState("ru");
  const [due, deadline] = useState("");
  const groups = positions.flatMap(p => p.stale || !p.data ? [] : ["client","factory"].map(to => {
    const rows = p.data!.rows.filter(r => !r.blocked && !r.internal && !r.offer && !!r.question &&
      (to === "client" ? r.clientCheck || r.quality?.some(n=>n.field === "requirement") : r.question[0] === "factory"));
    return {p,to,rows};
  }).filter(g=>g.rows.length));
  if (!groups.length) return null;
  return <details className="dqEffect"><summary>Дозапросы · {groups.length} черновиков</summary>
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
      </details>;
    })}
    <small>Без отправки. Для автоматической загрузки ответа используйте опросник из «Запроса заводу».</small>
  </details>;
}
