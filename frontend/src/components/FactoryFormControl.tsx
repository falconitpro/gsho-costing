import {useEffect, useState} from "react";
import {api} from "../api";
import {askConfirm} from "./Dialogs";

type State = {enabled:boolean; answered:boolean; expires:string|null; link?:string;
  events:{at:string;author:string;action:string}[]};
const actions:Record<string,string>={enable:"Включить",disable:"Выключить и закрыть доступ",issue:"Создать ссылку",revoke:"Отозвать ссылку",received:"Ответ получен"};
export default function FactoryFormControl({url,revision,gd,recipient}:{url:string;revision:number;gd:boolean;recipient:string}){
  const [state,set]=useState<State>();
  const [busy,wait]=useState(false);
  const [days,term]=useState(7);
  const [error,fail]=useState("");
  const path=url+"/factory-form";
  const status=path+"?revision="+revision;
  useEffect(()=>{
    let alive=true;
    api.get<State>(status).then(v=>{if(alive)set(v)}).catch(e=>{if(alive)fail(e.message)});
    return ()=>{alive=false};
  },[status]);
  async function act(action:string){
    if(action==="issue" && !await askConfirm("Открыть полный опросник для "+recipient+" на "+days+" дн.? Любой обладатель ссылки сможет увидеть требования и один раз передать ответ. Ссылка не отправляется автоматически.",{ok:"Создать ссылку"}))return;
    wait(true);fail("");
    try{
      if(action==="download")await api.download(status+"&download=true");
      else set(await api.post<State>(path,{action,revision,days}));
    }catch(e){fail(e instanceof Error?e.message:"Обновите карту")}
    finally{wait(false)}
  }
  if(!gd&&!state?.enabled&&!state?.answered&&!error)return null;
  return <details><summary>Форма завода · {state?.answered?"ответ получен":state?.enabled?"включена":"выключена"}</summary>
    {state&&<fieldset disabled={busy}>
      <p>{recipient} · редакция {revision}. После изменения карты ссылка перестаёт действовать.</p>
      {state.answered?<><button type="button" onClick={()=>act("download")}>Скачать ответ для проверки</button>
        <p>Загрузите файл в «Ответ завода» для сверки. Карта пока не изменена.</p></>:
      <div className="bhline">
        {gd&&<label><input type="checkbox" checked={state.enabled} onChange={()=>act(state.enabled?"disable":"enable")}/> Разрешить форму для этой редакции</label>}
        {state.enabled&&(state.expires?<><span>До {new Date(state.expires).toLocaleString("ru-RU")}</span>
          {state.link?<input readOnly aria-label="Ссылка для завода" value={location.origin+state.link} onFocus={e=>e.target.select()}/>:<small>Ссылка показывается один раз. Для замены отзовите её.</small>}
          <button type="button" onClick={()=>act("revoke")}>Отозвать ссылку</button></>:<>
          <select aria-label="Срок формы" value={days} onChange={e=>term(Number(e.target.value))}>{[1,3,7,14].map(d=><option key={d} value={d}>{d} дн.</option>)}</select>
          <button type="button" onClick={()=>act("issue")}>Создать ссылку</button></>)}
      </div>}
      {state.events.map((event,i)=><p key={i}>{new Date(event.at).toLocaleString("ru-RU")} · {event.author} · {actions[event.action]}</p>)}
    </fieldset>}
    {error&&<p role="alert">{error}</p>}
  </details>
}
