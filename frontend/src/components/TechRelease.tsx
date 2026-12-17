import { useState, useEffect } from "react";
import { api } from "../api";
import type { Position } from "./TechnicalFlow";

type State = {
  canTrace: boolean;
  variants: string[];
  label: string;
  token: string;
  blockers: string[];
  contract: string[];
  forms: Record<string, string>;
  director: boolean;
  preview: boolean;
  items: {
    deviations?:{key:string;name:string;requirement:string;value:string;level:string;assessed:boolean;impact:string;reason:string;method:string;offer:boolean;contract:boolean;confirmed:boolean;difference:string}[];
    linked: string[];
    id: string;
    model: string;
    revision: number;
    factory: string;
    pending: number;
    pendingKeys:string[];
    limitedKeys:string[];
    needsCalculation:boolean;
    limited: number;
    total: number;
    first: string;
  }[];
  missingZh:string[];
  history: { id: string; at: string; author: string; models: string[]; mode: string; label: string; changes:string[]; bilingual:boolean; orders:{pid:string;model:string}[] }[];
};
export default function TechRelease({
  base,
  list,
  pid,
  blocked,
  run,
  inspect,
  calculation,
}: {
  base: string;
  list: Position[];
  pid: string;
  blocked: boolean;
  run: (task: () => Promise<unknown>, message?: string) => void;
  inspect: (p: Position, name: string, keys?:string[]) => void;
  calculation?: (p:Position)=>void;
}) {
  const url = base + "/release/";
  const [data, set] = useState<State>();
  const [error, fail] = useState("");
  const [mode, toggle] = useState("offer");
  const [dual,language]=useState(false);
  const [report,show]=useState<{key:string;total:number;issues:string[]}>();
  const [delta,compare]=useState<{id:string;changes:string[]}>();
  const [confirm, ask] = useState(false);
  const status = url + "status?pid=" + pid;
  useEffect(() => {
    let live = true;
    api
      .get<State>(status)
      .then((v) => {
        if (live) set(v);
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
    };
  }, [status]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p role="status">Проверка техкарт и КП…</p>;
  const order = new Map(list.map((p, index) => [p.id, index]));
  const items = [...data.items].sort((a,b) =>
    (order.get(a.id) ?? list.length) - (order.get(b.id) ?? list.length));
  const full = mode === "full";
  const previewReason = blocked
    ? "Завершите несохранённый разбор."
    : !data.preview
      ? "Проверьте состав позиций и соберите актуальные карты для комплекта."
      : "";
  const issues = [
    ...data.blockers,
    ...(dual&&data.missingZh.length?["Добавьте китайские названия: "+data.missingZh.join(", ")]:[]),
    ...(full ? data.contract : []),
    ...(blocked ? ["Завершите разбор несохранённых данных"] : []),
  ];
  const download = (key: string) => api.download(url + "archive/" + key);
  const issue = () =>
    run(async () => {
      const v = await api.post<{ id: string }>(url + "create", { mode, pid, bilingual:dual, token: data.token });
      ask(false);
      set(await api.get<State>(status));
      await download(v.id);
    }, "Комплект сохранён в истории. Документы не отправлялись.");
  return (
    <section className="tw">
      <div className="bhline">
        <h3>Выпуск документов · {pid ? list[0].model : "вся сделка"}</h3>
        <p>Оценка: {data.preview?"есть карты":"нужны карты"} · КП: {data.blockers.length?"проверить":"готово"} · Договор: {data.blockers.length||data.contract.length?"проверить":"готово"} · Задание заводу: {data.blockers.length||data.contract.length?"не готово":"можно выпустить, затем сверить ответ"}</p>
        <label><input type="checkbox" checked={dual} onChange={e=>{language(e.target.checked);ask(false)}}/> Спецификация: названия на русском и китайском</label>
        <span>{data.label || "Нет связанного КП"}</span>
      </div>
      <div className="bhline">
        {["offer", "full"].map((k) => (
          <button
            key={k}
            aria-pressed={k === mode}
            onClick={() => {
              toggle(k);
              ask(false);
            }}
          >
            {k === "offer" ? "Для предложения · 3 формы" : "Полный комплект · 7 форм"}
          </button>
        ))}
      </div>
      <p>
        {Object.values(data.forms)
          .slice(0, full ? 7 : 3)
          .join(" · ")}
      </p>
      <div className="bhline">
        <b>
          {data.variants?.length
            ? "Общая версия КП · варианты: " + data.variants.join(", ")
            : "Нет единого подтверждённого варианта КП"}
        </b>
        {data.canTrace && (
          <button
            disabled={blocked || !data.preview}
            title={previewReason || undefined}
            onClick={() => run(() => api.download(url + "trace?pid=" + pid + "&token=" + data.token))}
          >
            Внутренняя сверка · Excel
          </button>
        )}
      </div>
      <small>
        ТЗ → ответ завода → версия КП → техспецификация → допуск в договор. Проверяются данные CRM, не текст
        стороннего договора.
      </small>
      <div className="twlist">
        {items.map((i) => (
          <article key={i.id}>
            <small>
              {i.factory} · v{i.revision}
            </small>
            <h3>{i.model}</h3>
            {!!i.deviations?.length&&<details><summary>Отклонения · {i.deviations.length}</summary>
              {i.deviations.map(row=><section key={row.key}>
                <button disabled={blocked} onClick={()=>inspect(list.find(p=>p.id===i.id)!,row.name,[row.key])}>{row.name}</button>
                <p>{row.requirement} → {row.value} {row.reason&&"· "+row.reason} {!row.confirmed&&"· завод не подтвердил"}</p>
                {row.difference&&<small>{row.difference} по ответу завода. Это разница с ТЗ, не оценка потери баллов.</small>}
                <p>{row.assessed?"Оценка":"Предварительно"}: {row.level}. {row.impact}.</p>
                <small>КП: {row.offer?"да":"нет"} · клиент: {row.method||"согласие не зафиксировано"} · договор: {row.contract?"допущено":"нет"}</small>
              </section>)}
            </details>}
            <small>
              {i.linked?.length ? "Варианты КП: " + i.linked.join(", ") : "Карта не найдена в текущем КП"}
            </small>
            <p>
              Готово к КП: {i.total - i.pending} из {i.total} · к договору: {i.total - i.pending - i.limited}
            </p>
            {i.needsCalculation&&calculation&&<button disabled={blocked} onClick={()=>calculation(list.find(p=>p.id===i.id)!)}>Сверить завод и модель с расчётом</button>}
            {!!i.pendingKeys?.length&&<button disabled={blocked} onClick={()=>inspect(list.find(p=>p.id===i.id)!,"До КП",i.pendingKeys)}>До КП · {i.pendingKeys.length}</button>}
            {!!i.limitedKeys?.length&&<button disabled={blocked} onClick={()=>inspect(list.find(p=>p.id===i.id)!,"Только КП",i.limitedKeys)}>Без допуска в договор · {i.limitedKeys.length}</button>}
            <button
              onClick={() =>
                inspect(
                  list.find((p) => p.id === i.id)!,
                  i.first,
                )
              }
            >
              {i.first ? "Разобрать: " + i.first : "Сверить карту"}
            </button>
          </article>
        ))}
      </div>
      {previewReason && <p>Для предварительной выгрузки: {previewReason}</p>}
      {issues.length ? (
        <div className="bhmsg">
          <b>До выпуска</b>
          <ul>
            {issues.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </div>
      ) : (
        <p>Комплект готов. {data.director ? "Выпуск сохранит неизменяемую копию." : "Выпускает КД или ЗГД."}</p>
      )}
      <div className="bhline">
        <button
          disabled={!data.preview || blocked || (dual&&!!data.missingZh.length)}
          title={previewReason || undefined}
          onClick={() => run(() => api.download(url + "draft?pid=" + pid + "&token=" + data.token+"&mode="+mode+"&bilingual="+dual))}
        >
          Предпросмотр комплекта · ZIP
        </button>
        {data.director && !confirm && (
          <button className="bhmain" disabled={!!issues.length} onClick={() => ask(true)}>
            Выпустить · Word и Excel
          </button>
        )}
        {confirm && (
          <>
            <button className="bhmain" disabled={!!issues.length} onClick={issue}>
              Сохранить и скачать без отправки
            </button>
            <button onClick={() => ask(false)}>Отмена</button>
          </>
        )}
      </div>
      {!!data.history.length && (
        <details open>
          <summary>История выпусков · {data.history.length}</summary>
          {data.history.map((h) => (
            <div className="bhline" key={h.id}>
              <button onClick={() => run(() => download(h.id))}>
                {h.mode === "offer" ? "Предложение" : "Полный комплект"} · {new Date(h.at).toLocaleString("ru")}
              </button>
              <span>
                {h.label} · {h.models.join(", ")} · {h.author}
                {h.bilingual?" · RU / 中文":""}
                {h.changes.length>0&&<small> Изменились: {h.changes.join("; ")}</small>}
              </span>
              <button onClick={()=>run(async()=>{
                const diff=await api.get<{changes:string[]}>(url+"compare/"+h.id+"?pid="+pid);
                compare({id:h.id,...diff});
              })}>Сравнить с картой</button>
              {delta?.id===h.id&&<div role="status">{delta.changes.length?delta.changes.map((line,n)=><p key={n}>{line}</p>):"В требованиях, ответах и решениях различий нет"}</div>}
              {h.orders.map(o=><details key={o.pid}><summary>Сверить задание · {o.model}</summary>
                <p>Загрузите Excel этой редакции. Для каждой строки завод указывает в E «Да» или «是», замечания в F. Сверка не меняет карту.</p>
                <input type="file" aria-label="Ответ по заданию" accept=".xlsx" onChange={e=>{
                  const file=e.target.files?.[0];e.target.value="";show(undefined);
                  if(file)run(async()=>{const result=await api.upload<{total:number;issues:string[]}>(url+"order/"+h.id+"/"+o.pid,file);
                    show({...result,key:h.id+o.pid})})
                }}/>
                {report?.key===h.id+o.pid&&<div role="status">Без замечаний: {report.total-report.issues.length} из {report.total}
                  {report.issues.map((v,n)=><p key={n}>{v}</p>)}</div>}
              </details>)}
            </div>
          ))}
        </details>
      )}
      <details>
        <summary>Карта предложения · четыре состояния</summary>
        <div className="twscroll">
          <table>
            <thead>
              <tr>
                <th>Параметр</th>
                <th>Требование клиента</th>
                <th>Подтверждено заводом</th>
                <th>Предложение БХ</th>
                <th>Договор</th>
              </tr>
            </thead>
            <tbody>
              {list.flatMap((p) =>
                p.stale
                  ? []
                  : p.data?.rows
                      .filter((r) => !r.internal)
                      .map((r) => {
                        const fact = r.answer?.confirmed ? r.answer.value : "";
                        const final = r.decision?.final || fact;
                        return (
                          <tr key={p.id + r.key}>
                            <th>
                              <button className="twlink" onClick={() => inspect(p, r.name)}>
                                {p.model} · {r.name} {r.unit}
                              </button>
                            </th>
                            <td>{r.requirement || "—"}</td>
                            <td data-state={r.state}>{fact || "—"}</td>
                            <td>{r.offer ? final : "—"}</td>
                            <td>{r.contract ? final : r.offer ? "Только КП" : "—"}</td>
                          </tr>
                        );
                      }) || [],
              )}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
