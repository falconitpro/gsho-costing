import { useState } from "react";

const director = "Волохов Сергей";
const role = "Коммерческий директор";
const defaults = { contact: director, contact_title: role, contacts: "", signer: director, signer_title: role };
export type KpPeople = typeof defaults;

export function useKpPeople(scope: string) {
  const [state, set] = useState({scope, value: defaults});
  const people = state.scope === scope ? state.value : defaults;
  const update = (change: Partial<KpPeople>) => set({scope, value: {...people, ...change}});
  const valid = !!people.contact.trim() && !!people.signer.trim();
  const field = (key: keyof KpPeople, label: string, placeholder = "") =>
    <label className="f" style={{minWidth:0, display:"grid", gap:4}}>{label}
      <input value={people[key]} maxLength={key === "contacts" ? 220 : 100} placeholder={placeholder}
        style={{minWidth:0, width:"100%", boxSizing:"border-box"}}
        onChange={e => {
          const value = e.target.value;
          if (key === "contact") update({contact:value, contacts:"", contact_title:value.trim() === director ? role : people.contact === director ? "" : people.contact_title});
          else if (key === "signer") update({signer:value, signer_title:value.trim() === director ? role : people.signer === director ? "" : people.signer_title});
          else update({[key]:value});
        }} />
    </label>;
  const fields = <details key={scope} style={{flexBasis:"100%", width:"100%", minWidth:0, margin:"6px 0", color:"#203b53", overflowWrap:"anywhere"}}>
    <summary style={{cursor:"pointer", fontSize:14, padding:"7px 0"}}>Контактное лицо и подписант КП · {people.contact || "укажите контакт"}{people.signer !== people.contact ? " / " + (people.signer || "укажите подписанта") : ""}</summary>
    <div style={{padding:14, background:"#f0f4f8", borderRadius:10}}>
      <div style={{display:"grid", gap:14, gridTemplateColumns:"repeat(auto-fit,minmax(min(240px,100%),1fr))"}}>
        <div>{field("contact","Контактное лицо")}{field("contact_title","Должность контактного лица")}{field("contacts","Телефон и почта",people.contact.trim() === director ? "Из карточки КД" : "Например, телефон и рабочий email")}</div>
        <div>{field("signer","Подписант")}{field("signer_title","Должность подписанта")}
          <button type="button" className="btn secondary" style={{marginTop:8}} onClick={() => update({signer:people.contact,signer_title:people.contact_title})}>Как контактное лицо</button>
        </div>
      </div>
      {!valid && <p role="alert">Укажите оба имени.</p>}
      <div className="row" style={{marginTop:10,flexWrap:"wrap"}}><button type="button" className="btn secondary" onClick={() => update(defaults)}>Вернуть КД</button>
      <span className="muted">Только для документа. Права и согласования не меняются.</span></div>
    </div>
  </details>;
  return {people, fields, valid};
}
