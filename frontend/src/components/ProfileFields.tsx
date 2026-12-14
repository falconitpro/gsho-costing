import { useState } from "react";
import { api } from "../api";

const empty={name:"",zh:"",en:"",unit:"",section:"",critical:false,profiles:[] as string[]};
type Field=typeof empty & {code:string;archived:boolean;author:string;at:string};
type Settings={version:string;fields:Field[]};
type Preview={before:Field|null;after:Field;token:string};

export default function ProfileFields({base,profiles,refresh}:{base:string;profiles:Record<string,string>;refresh:()=>void}) {
  const [settings,load]=useState<Settings>();
  const [draft,edit]=useState(empty);
  const [busy,wait]=useState(false);
  const [note,tell]=useState("");
  const [plan,preview]=useState<Preview>();
  const url=base+"/profile-fields";
  async function run(action="load",code="",token=""){
    wait(true);tell("");
    try{
      if(action!=="load"){
        const data=await api.post<Preview>(url,{...draft,version:settings?.version,action,code,token});
        if(!token){preview(data);return;}
        preview(undefined);edit(empty);refresh();tell("Сохранено. Действующие карты не изменены.");
      }
      load(await api.get<Settings>(url));
    }catch(e){tell((e as Error).message);}
    finally{wait(false);}
  }
  return <details className="bhdeltas" onToggle={e=>{if(e.currentTarget.open && !settings) void run()}}>
    <summary>Настройка профилей · ЗГД</summary>
    <p>Общий справочник компании. Дополнения действуют при новой сборке карты. Не включайте сведения клиентов, цены или внутренние условия.</p>
    {note && <p role="status">{note}</p>}
    <fieldset disabled={busy}>
      <button onClick={()=>{preview(undefined);void run()}}>Обновить список</button>
      {settings && !plan && <>
        {settings.fields.map(f=><p key={f.code}><b>{f.name}</b> · {f.unit} · {f.profiles.map(p=>profiles[p]).join(", ")} · {f.author} · {f.at.slice(0,10)}
          <button onClick={()=>void run(f.archived?"restore":"archive",f.code)}>{f.archived?"Восстановить":"В архив"}</button></p>)}
        <h4>Новая характеристика</h4>
        <div className="bhline">
          {(["section","name","zh","en","unit"] as const).map((k,i)=><label key={k}>
            {["Раздел","Название RU","名称 中文","Name EN","Единица"][i]} <input value={draft[k]} onChange={e=>edit({...draft,[k]:e.target.value})}/>
          </label>)}
          <label><input type="checkbox" checked={draft.critical} onChange={e=>edit({...draft,critical:e.target.checked})}/>Критическая</label>
        </div>
        <div className="bhline">{Object.entries(profiles).map(([code,name])=><label key={code}>
          <input type="checkbox" checked={draft.profiles.includes(code)} onChange={e=>edit({...draft,profiles:e.target.checked?[...draft.profiles,code]:draft.profiles.filter(p=>p!==code)})}/>{name}
        </label>)}</div>
        <button onClick={()=>void run("add")}>Предпросмотр изменения</button>
      </>}
      {plan && <div className="bhdeltas">
        <b>Было: {!plan.before?"нет поля":plan.before.archived?"архив":"активно"} → Стало: {plan.after.archived?"архив":"активно"}</b>
        <p>{plan.after.section} · {plan.after.name} · {plan.after.zh} · {plan.after.en} · {plan.after.unit} · {plan.after.critical?"Критическая":"Стандартная"}</p>
        <p>{plan.after.profiles.map(p=>profiles[p]).join(", ")}</p>
        <button onClick={()=>preview(undefined)}>Назад</button>
        <button className="bhmain" onClick={()=>void run(!plan.before?"add":plan.after.archived?"archive":"restore",plan.before?.code,plan.token)}>Утвердить для всей компании</button>
      </div>}
    </fieldset>
  </details>;
}
