import { useEffect, useState } from "react";
import { api } from "../api";
import "./factory-request.css";

type Field = { key: string; section: string; name: string; unit: string; zh: string;
  requirement: string; hint: string; question: string; follow: boolean };
type Preview = { title: string; model: string; recipient: string; qty: number;
  edition: number; round: number; internal: number; fields: Field[] };
type Props = { url: string; revision: number; pending: boolean;
  run: (task: () => Promise<unknown>, message?: string) => void };

export default function FactoryRequestPreview({url, revision, pending, run}: Props) {
  const [data, setData] = useState<Preview>();
  const [error, fail] = useState("");
  const [mode, select] = useState(0);
  const [query, search] = useState("");
  useEffect(() => {
    let active = true;
    api.get<Preview>(url + "/rfq-preview?revision=" + revision)
      .then(result => { if (active) setData(result); })
      .catch(e => { if (active) fail((e as Error).message); });
    return () => { active = false; };
  }, [url, revision]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Проверяем состав запроса…</p>;
  const all = data.fields;
  const questions = all.filter(f => f.follow);
  const groups = [all, all.filter(f => f.requirement), all.filter(f => f.hint), questions, all.filter(f => !f.zh)];
  const rows = groups[mode].filter(f => [f.name, f.section, f.zh, f.requirement, f.hint, f.question]
    .join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const sections = new Map<string, Field[]>();
  for (const field of rows) {
    if (!sections.has(field.section)) sections.set(field.section, []);
    sections.get(field.section)!.push(field);
  }
  const download = (follow: boolean) => run(() => api.download(url + "/rfq?revision=" + revision + "&follow=" + follow));
  return <section className="bhrfq">
    <div className="bhrfqtitle">
      <div><small>Адресат запроса</small><h3>{data.recipient}</h3></div>
      <div><small>{data.title} · {data.qty} шт.</small><h3>{data.model}</h3></div>
      <div><small>Редакция ТЗ</small><h3>R{data.edition} · раунд {data.round}</h3></div>
    </div>
    {pending && <p role="alert">Есть незавершённый разбор требований или ответа. Завершите его перед выгрузкой этой позиции.</p>}
    <div className="bhline">
      <button disabled={pending} className="bhmain" onClick={() => download(false)}>Скачать запрос RU/CN · {all.length}</button>
      <button disabled={pending || !questions.length} onClick={() => download(true)}>Только открытые вопросы · {questions.length}</button>
    </div>
    <p>Завод подтверждает каждую строку, включая предварительные значения. Внутренних строк исключено: {data.internal}.</p>
    <details>
      <summary>Проверить состав · {sections.size} разд. · без китайского названия: {groups[4].length}</summary>
      <div className="bhline">{["Все", "Из ТЗ", "Предзаполнено", "К уточнению", "Без перевода"].map((name, i) =>
        <button key={name} aria-pressed={mode===i} onClick={() => select(i)}>{name} · {groups[i].length}</button>)}</div>
      <input type="search" className="bhfull" value={query} onChange={e => search(e.target.value)} aria-label="Найти параметр или значение" placeholder="Найти параметр или значение" />
      <p>Фильтры меняют только просмотр. В Excel попадёт весь запрос либо все открытые вопросы.</p>
      {!rows.length && <p>По этому фильтру строк нет.</p>}
      {[...sections].map(([section, fields]) => <details key={section} open={!!query || sections.size === 1}>
        <summary>{section || "Прочие параметры"} · {fields.length}</summary>
        {fields.map(f => <div className="bhrfqrow" key={f.key}>
          <div><b>{f.name}{f.unit && " · " + f.unit}</b><small>{f.zh || "Без перевода"}</small></div>
          <div><small>Требование заказчика</small>{f.requirement || "Запрос фактического значения"}</div>
          <div><small>Предварительно</small>{f.hint || "Заполняет завод"}{f.question && <p>Уточнить: {f.question}</p>}</div>
        </div>)}
      </details>)}
    </details>
  </section>;
}
