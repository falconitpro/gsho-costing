import "./letterhead.css";
import { useEffect, useState } from "react";
import { api } from "../api";

const url = "/api/office/letterhead";
const choices = [
  ["main", "Основной", "Название в Georgia. Адрес и контакты находятся в шапке."],
  ["backup", "Резервный", "Короткая шапка. Адрес и контакты внизу первой страницы."],
] as const;
type Choice = { variant: typeof choices[number][0] };

export default function Letterhead() {
  const [current, setCurrent] = useState<Choice["variant"]>();
  const [choice, setChoice] = useState<Choice["variant"]>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    api.get<Choice>(url).then(({ variant }) => { setCurrent(variant); setChoice(variant); })
      .catch(() => setMessage("Не удалось загрузить бланки. Обновите страницу."));
  }, []);
  async function save() {
    setBusy(true);
    try {
      const result = await api.put<Choice>(url, { variant: choice });
      setCurrent(result.variant);
      setMessage("Бланк сохранён для всей компании.");
    } catch { setMessage("Не удалось сохранить выбор. Повторите попытку."); }
    finally { setBusy(false); }
  }
  return <section className="card">
    <p>Выбор действует для всей компании: письма из канцелярии, встроенная форма претензии и оформление деловой почты. Сохранённые файлы не изменятся.</p>
    {choices.map(([id, title, hint]) => <div key={id} className="letter-option">
      <label className="row">
        <input type="radio" name="letterhead" checked={choice === id} disabled={!current || busy}
          onChange={() => { setChoice(id); setMessage(""); }} />
        <strong>{title}</strong>{id === current && <span className="badge">Используется</span>}
      </label>
      <p>{hint}</p>
      <a href={url + ".docx?variant=" + id}>Скачать {title.toLowerCase()} бланк Word</a>
    </div>)}
    <button className="btn ghost" disabled={!choice || choice === current || busy} onClick={save}>{busy ? "Сохраняем…" : "Сохранить выбор"}</button>
    <p role="status">{message}</p>
  </section>;
}
