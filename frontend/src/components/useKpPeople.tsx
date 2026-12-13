import "./KpPeople.css";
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
    <label className="f">{label}
      <input value={people[key]} maxLength={key === "contacts" ? 220 : 100} placeholder={placeholder}
        onChange={e => {
          const value = e.target.value;
          if (key === "contact") update({contact:value, contacts:"", contact_title:value.trim() === director ? role : people.contact === director ? "" : people.contact_title});
          else if (key === "signer") update({signer:value, signer_title:value.trim() === director ? role : people.signer === director ? "" : people.signer_title});
          else update({[key]:value});
        }} />
    </label>;
  const fields = <details key={scope} className="kp-people">
    <summary>Контактное лицо и подписант КП · {people.contact || "укажите контакт"}{people.signer !== people.contact ? " / " + (people.signer || "укажите подписанта") : ""}</summary>
    <div className="kp-people-body">
      <div className="kp-people-grid">
        <div>{field("contact","Контактное лицо")}{field("contact_title","Должность контактного лица")}{field("contacts","Телефон и почта",people.contact.trim() === director ? "Из карточки КД" : "Например, телефон и рабочий email")}</div>
        <div>{field("signer","Подписант")}{field("signer_title","Должность подписанта")}
          <button type="button" className="btn secondary" onClick={() => update({signer:people.contact,signer_title:people.contact_title})}>Как контактное лицо</button>
        </div>
      </div>
      {!valid && <p role="alert">Укажите оба имени.</p>}
      <div className="row"><button type="button" className="btn secondary" onClick={() => update(defaults)}>Вернуть КД</button>
      <span className="muted">Только для документа. Права и согласования не меняются.</span></div>
    </div>
  </details>;
  return {people, fields, valid};
}
