import type { Position } from "./TechnicalFlow";
import { machineStats, readyForOffer } from "./techTasks";

const columns = [
  ["unanswered", "Без ответа"],
  ["unconfirmed", "Без подтверждения"],
  ["confirmed", "Подтверждено"],
  ["deviations", "Отклонения"],
  ["offer", "В КП"],
  ["contract", "В договоре"],
] as const;

// Все машины сделки на одном экране. Число в ячейке открывает именно эти строки.
export default function DealBoard({
  positions,
  current,
  locked,
  open,
}: {
  positions: Position[];
  current: string;
  locked: boolean;
  open: (p: Position, name?: string, keys?: string[]) => void;
}) {
  const list = positions.map((p) => ({
    p,
    ready: !!p.data && !p.stale,
    stats: machineStats(p.data?.rows || [], !!p.stale),
  }));
  const total = (k: (typeof columns)[number][0]) =>
    list.reduce((n, x) => n + x.stats[k].length, 0);
  if (!positions.length)
    return (
      <p>В сделке нет машин. Добавьте позиции в разделе «Состав и цены».</p>
    );
  return (
    <div className="wxBoardWrap">
      <table className="wxBoard">
        <thead>
          <tr>
            <th>Машина</th>
            <th>Строк</th>
            {columns.map(([k, label]) => (
              <th key={k}>{label}</th>
            ))}
            <th>Следующий шаг</th>
          </tr>
        </thead>
        <tbody>
          {list.map(({ p, ready, stats }, i) => (
            <tr key={p.id} aria-current={p.id === current || undefined}>
              <th>
                <button disabled={locked} onClick={() => open(p)}>
                  {i + 1}. {p.model}
                </button>
                <small>
                  {p.qty} шт.
                  {p.data?.recipient_name ? " · " + p.data.recipient_name : ""}
                </small>
              </th>
              <td>{ready ? stats.rows : "—"}</td>
              {columns.map(([k, label]) => (
                <td
                  key={k}
                  data-tone={
                    k === "deviations" && stats[k].length ? 1 : undefined
                  }
                >
                  {stats[k].length ? (
                    <button
                      disabled={locked}
                      title={label + ": открыть строки"}
                      onClick={() => open(p, label, stats[k])}
                    >
                      {stats[k].length}
                    </button>
                  ) : ready ? (
                    "0"
                  ) : (
                    "—"
                  )}
                </td>
              ))}
              <td>
                {ready ? (
                  stats.rows>stats.offer.length
                    ? <button disabled={locked} onClick={()=>open(p,"До КП",p.data!.rows.filter(r=>!r.internal&&!readyForOffer(r)).map(r=>r.key))}>
                      До КП · {stats.rows-stats.offer.length}
                    </button>
                    : "Проверить комплект и расчёт"
                ) : (
                  <button disabled={locked} onClick={() => open(p, "request")}>
                    {p.stale
                      ? "Требования изменились · обновить запрос"
                      : "Подготовить запрос заводу"}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
        {list.length > 1 && (
          <tfoot>
            <tr>
              <th>Итого · {list.length}</th>
              <td>{list.reduce((n, x) => n + x.stats.rows, 0)}</td>
              {columns.map(([k]) => (
                <td key={k}>{total(k)}</td>
              ))}
              <td />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
