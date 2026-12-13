import type { Position } from "./TechnicalFlow";

export type Analysis = {
  site: {
    label: string;
    source: string;
    limit: string;
    sourceUnit: string;
    question: string;
    actual: string;
    state: string;
    margin: string | null;
    unit: string;
    risk: boolean;
    keys: string[];
  }[];
  groups: { title: string; advice: string; keys: string[] }[];
  total: number;
  confirmed: number;
  offer: number;
  contract: number;
};

export default function EngineeringReview({
  list,
  open,
  extend,
}: {
  list: Position[];
  open: (p: Position, title: string, keys: string[]) => void;
  extend?: (p: Position) => void;
}) {
  if (!list.length) return null;
  const all = list.flatMap((p) => p.data!.engineering!.site);
  const risks = all.filter((x) => x.risk).length;
  const unresolved = all.filter((x) => x.margin === null).length;
  return (
    <details className="bhengineering">
      <summary>
        Заключение для КД и ЗГД · {list.length} поз.{" "}
        {all.length > 0 && (
          <>
            {" "}
            · условий объекта: {all.length} · без проверки: {unresolved}
          </>
        )}
        {risks > 0 && <span className="bhdiff"> · превышений: {risks}</span>}
      </summary>
      <p>
        Предварительная оценка по техкарте. Условия объекта сопоставлены только с подтверждёнными ответами завода.
        Выпуск проверяется отдельно.
      </p>
      {list.map((p, index) => {
        const a = p.data!.engineering!;
        return (
          <section key={p.id}>
            <h3>
              {list.length > 1 && "№ " + (index + 1) + " · "}
              {p.model} × {p.qty} · {p.data!.recipient_name}
            </h3>
            <p>
              Подтверждено заводом: {a.confirmed} из {a.total} · допущено в КП: {a.offer} · в договор: {a.contract}
            </p>
            {!a.site.length && <small>Нет распознанных ограничений объекта. Совместимость не установлена.</small>}
            {a.site.map((x, i) => (
              <div key={i} className="bhengrow">
                <span>
                  <small>{x.source}</small>
                  <b>{x.label}</b> · {x.limit} {!/\d$/.test(x.limit.trim()) ? "" : x.sourceUnit}
                </span>
                <span>
                  <small>
                    {x.question} · {x.unit}
                  </small>
                  {x.actual || "Нет ответа"}
                </span>
                <span className={x.risk ? "bhdiff" : ""}>
                  {x.state}
                  {x.margin !== null && (
                    <small>
                      {x.risk ? "Превышение" : "Запас"}:{" "}
                      {Math.abs(Number(x.margin)).toLocaleString("ru", { maximumFractionDigits: 6 })} {x.unit}
                    </small>
                  )}
                </span>
                <button onClick={() => open(p, x.label, x.keys)}>Сверить</button>
              </div>
            ))}
            {extend && a.site.some((x) => x.keys.length === 1) && (
              <details>
                <summary>Дополнить запрос по условиям объекта</summary>
                <p>
                  В новую редакцию войдут недостающие вопросы. Полученные ответы сохранятся. Старый файл ответа не
                  подойдёт к новой редакции. Проверьте привязку КП перед выпуском.
                </p>
                <button onClick={() => extend(p)}>Добавить вопросы в новую редакцию</button>
              </details>
            )}
            {a.groups.map((g) => (
              <div className="bhline" key={g.title}>
                <button onClick={() => open(p, g.title, g.keys)}>
                  {g.title} · строк: {g.keys.length}
                </button>
                <span>{g.advice}</span>
              </div>
            ))}
            {!a.groups.length && <p>По проверенным правилам замечаний нет. Сверьте редакцию КП и спецификацию.</p>}
          </section>
        );
      })}
    </details>
  );
}
