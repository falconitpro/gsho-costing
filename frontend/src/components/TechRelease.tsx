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
    deviations?:{key:string;name:string;requirement:string;value:string;level:string;assessed:boolean;impact:string;reason:string;method:string;offer:boolean;contract:boolean}[];
    linked: string[];
    id: string;
    model: string;
    revision: number;
    factory: string;
    pending: number;
    limited: number;
    total: number;
    first: string;
  }[];
  history: { id: string; at: string; author: string; models: string[]; mode: string; label: string }[];
};
export default function TechRelease({
  base,
  list,
  pid,
  blocked,
  run,
  inspect,
}: {
  base: string;
  list: Position[];
  pid: string;
  blocked: boolean;
  run: (task: () => Promise<unknown>, message?: string) => void;
  inspect: (p: Position, name: string) => void;
}) {
  const url = base + "/release/";
  const [data, set] = useState<State>();
  const [error, fail] = useState("");
  const [mode, toggle] = useState("offer");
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
  const full = mode === "full";
  const previewReason = blocked
    ? "Завершите несохранённый разбор."
    : !data.preview
      ? "Проверьте состав позиций и соберите актуальные карты для комплекта."
      : "";
  const issues = [
    ...data.blockers,
    ...(full ? data.contract : []),
    ...(blocked ? ["Завершите разбор несохранённых данных"] : []),
  ];
  const download = (key: string) => api.download(url + "archive/" + key);
  const issue = () =>
    run(async () => {
      const v = await api.post<{ id: string }>(url + "create", { mode, pid, token: data.token });
      ask(false);
      set(await api.get<State>(status));
      await download(v.id);
    }, "Комплект сохранён в истории. Документы не отправлялись.");
  return (
    <section className="tw">
      <div className="bhline">
        <h3>Выпуск документов · {pid ? list[0].model : "вся сделка"}</h3>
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
        {data.items.map((i) => (
          <article key={i.id}>
            <small>
              {i.factory} · v{i.revision}
            </small>
            <h3>{i.model}</h3>
            {!!i.deviations?.length&&<details><summary>Отклонения · {i.deviations.length}</summary>
              {i.deviations.map(row=><section key={row.key}>
                <button onClick={()=>inspect(list.find(p=>p.id===i.id)!,row.name)}>{row.name}</button>
                <p>{row.requirement} → {row.value} · {row.reason}</p>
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
          disabled={!data.preview || blocked}
          title={previewReason || undefined}
          onClick={() => run(() => api.download(url + "draft?pid=" + pid + "&token=" + data.token))}
        >
          Рабочая спецификация и черновики · ZIP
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
              </span>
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
