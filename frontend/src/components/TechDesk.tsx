import { useEffect, useState } from "react";
import { api } from "../api";
import TechnicalFlow from "./TechnicalFlow";

const labels = {
  diff: "Отклонения",
  missing: "Нет значения",
  review: "Проверить",
  verify: "Совпало по значению",
  internal: "Внутри БХ",
};
type Stage = keyof typeof labels;
type Row = { id: string; name: string; unit: string; requirement: string; value: string; state: Stage };
type Machine = { id: string; name: string; qty: number; rows: Row[] };

export default function TechDesk({
  id,
  go,
  open,
}: {
  id: string;
  go: (tab: "request" | "positions" | "offers") => void;
  open: (id: string) => void;
}) {
  const [data, setData] = useState<Machine[]>();
  const [error, fail] = useState("");
  const [stage, select] = useState<Stage | "all">("all");
  const [machine, choose] = useState("");
  const [query, search] = useState("");
  const [classic, switchMode] = useState(false);
  const [requested, request] = useState(false);
  useEffect(() => {
    if (!requested) return;
    let active = true;
    api
      .get<Machine[]>("/api/deals/" + id + "/tech-desk")
      .then((x) => {
        if (active) setData(x);
      })
      .catch((e) => {
        if (active) fail(e.message || "Не удалось получить сводку");
      });
    return () => {
      active = false;
    };
  }, [id, requested]);
  const legacy = data || [];
  const rows = legacy
    .filter((p) => !machine || machine === p.id)
    .flatMap((p) => p.rows.map((r) => ({ p, r })))
    .filter(({ r }) => [r.name, r.requirement, r.value].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const shown = rows.filter(({ r }) => stage === "all" || stage === r.state);
  const bar = { display: "flex", gap: 8, flexWrap: "wrap" as const, alignItems: "center", marginBottom: 14 };
  const jump = (pos: string) => {
    go("positions");
    open(pos);
  };
  return (
    <section className="card bhdesk">
      <div style={bar}>
        <h2 className="bhheading">Техника</h2>
        <button className="btn ghost" aria-pressed={classic} onClick={()=>{
          request(true);
          switchMode(!classic);
        }}>{classic ? "Вернуться в рабочее место" : "Прежняя таблица"}</button>
        <button className="btn ghost" onClick={() => go("request")}>
          Запрос клиента
        </button>
        <button className="btn ghost" onClick={() => go("offers")}>
          Коммерческие условия заводов
        </button>
      </div>
      <div hidden={classic}><TechnicalFlow id={id} /></div>
      {error && <p role="alert">Прежняя таблица: {error}</p>}
        <details key={String(classic)} open={classic} onToggle={e=>{if(e.currentTarget.open) request(true)}}>
          <summary>Сравнить с действующей таблицей характеристик</summary>
          {!data && !error && <p role="status">Загрузка таблицы…</p>}
          {data && <>
          <p>Совпадение значений не заменяет подтверждение завода. Сводка не меняет данные сделки.</p>
          <div style={bar}>
            <select
              aria-label="Позиция"
              value={machine}
              onChange={(e) => {
                choose(e.target.value);
                select("all");
              }}
            >
              <option value="">Все позиции</option>
              {data.map((p, i) => (
                <option key={p.id} value={p.id}>
                  {i + 1}. {p.name} × {p.qty}
                </option>
              ))}
            </select>
            <input
              type="search"
              placeholder="Параметр или значение"
              aria-label="Поиск"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
            {machine && (
              <button className="btn ghost" onClick={() => jump(machine)}>
                Открыть характеристики
              </button>
            )}
          </div>
          <div style={bar}>
            {(["all", ...Object.keys(labels)] as (Stage | "all")[]).map((k) => (
              <button key={k} className="btn ghost" aria-pressed={stage === k} data-stage={k} onClick={() => select(k)}>
                {k === "all" ? "Все" : labels[k]} ·{" "}
                {k === "all" ? rows.length : rows.filter((x) => x.r.state === k).length}
              </button>
            ))}
          </div>
          {!data.length ? (
            <p>Начните с запроса клиента и подтвердите состав машин.</p>
          ) : !shown.length ? (
            <p>По выбранным условиям строк нет. Проверьте фильтр или откройте характеристики позиции.</p>
          ) : (
            <div className="bhscroll">
              <table className="table">
                <thead>
                  <tr>
                    <th>Позиция</th>
                    <th>Характеристика</th>
                    <th>Требование</th>
                    <th>Значение в CRM</th>
                    <th>Сверка</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map(({ p, r }) => (
                    <tr key={r.id}>
                      <td>
                        <button className="btn ghost" onClick={() => jump(p.id)}>
                          {p.name} × {p.qty}
                        </button>
                      </td>
                      <td>
                        {r.name} {r.unit}
                      </td>
                      <td>{r.requirement || "Не задано"}</td>
                      <td>{r.value || "Нет данных"}</td>
                      <td data-stage={r.state}>{labels[r.state]}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          </>}
        </details>
    </section>
  );
}
