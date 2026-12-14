import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { causes, dayLabel } from "../components/DispatchLog";

type Contract = {
  id: string;
  number: string;
  client: string;
  manager: string;
  status: string;
  total: number;
  done: number;
  late: number;
  undated: number;
  due: string | null;
  title: string;
};
const metrics = {
  sent: "Отправки",
  received: "Ответы",
  cancel: "Отмены ожидания",
  revisions: "Редакции карт",
  release: "Выпуски документов",
  completed: "Закрытые этапы",
};
type Week = Record<keyof typeof metrics, number> & {
  start: string;
  end: string;
};
type Report = {
  efficiency?: {
    preparation: number|null; prepared: number; response:number|null; replies:number;
    late:number; waiting:number; repeat:number; edits:Record<string,number>; reasons:Record<string,number>;
    factories:{name:string;count:number;median:number}[];
  };
  at: string;
  contracts: Contract[];
  weeks: Week[];
  scope: number;
};
function Efficiency({v}:{v:NonNullable<Report["efficiency"]>}) {
  const days=(n:number|null)=>n===null?"Нет данных":n.toLocaleString("ru-RU")+" дн.";
  const edits:Record<string,string>={requirements:"Требования",decision:"Решения",draft:"Черновики",confirm:"Сверка",split:"Разделение",passport:"Подсказки",undo_decision:"Отмена решения"};
  return <section>
    <h3>От карты до ответа · 28 дней</h3>
    <div className="tcSummary">
      <div><small>До первой отправки · {v.prepared}</small><b>{days(v.preparation)}</b></div>
      <div><small>До ответа · {v.replies}</small><b>{days(v.response)}</b></div>
      <div><small>Повторных отправок</small><b>{v.repeat}</b></div>
      <div><small>Ручных операций</small><b>{Object.values(v.edits).reduce((n,i)=>n+i,0)}</b></div>
    </div>
    <p>Ответили позже срока: {v.late} · ещё ждём после срока: {v.waiting}</p>
    <details><summary>По заводам, причинам и операциям</summary>
      {v.factories.map((f,i)=><p key={i}>{f.name} · ответов: {f.count} · медиана: {days(f.median)}</p>)}
      <p>Задержки и отмены: {Object.entries(v.reasons).map(([k,n])=>(causes[k]||"Без причины")+": "+n).join(" · ")||"нет отметок"}</p>
      <p>{Object.entries(v.edits).map(([k,n])=>edits[k]+": "+n).join(" · ")||"Нет ручных операций в журнале"}</p>
      <small>Медианы в календарных днях, не трудозатраты. От создания карты до первой отправки нужны обе отметки в периоде. Ответы учтены по дате получения. Повтор — та же позиция и адресат внутри периода. Ожидания — по отправкам периода. Операция — сохранение по одной позиции, не число кликов или строк.</small>
    </details>
  </section>
}
export default function TechnicalFollowup({
  trends,
  version,
}: {
  trends: boolean;
  version: number;
}) {
  const [data, set] = useState<Report>(),
    [error, fail] = useState(""),
    [q, search] = useState(""),
    [late, only] = useState(false);
  useEffect(() => {
    let live = true;
    set(undefined);
    fail("");
    api
      .get<Report>("/api/technical-control/followup")
      .then((v) => {
        if (live) set(v);
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
    };
  }, [version]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p role="status">Сверяем этапы и журнал событий…</p>;
  const rows = data.contracts.filter(
    (r) =>
      (!late || r.late > 0) &&
      [r.number, r.client, r.manager, r.status, r.title]
        .join(" ")
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );
  const stamp = (
    <small>
      На{" "}
      {new Date(data.at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow" })}{" "}
      МСК
    </small>
  );
  if (trends)
    return (
      <section className="tcList">
        <header>
          <h2>Четыре периода по 7 дней</h2>
          {stamp}
        </header>
        <p>
          Доступные активные сделки и контракты: {data.scope}. Первая колонка
          включает сегодня. Считаем события, а не уникальные сделки. Ноль в
          журнале не доказывает отсутствие писем.
        </p>
        {data.efficiency && <Efficiency v={data.efficiency}/>}
        {(Object.keys(metrics) as (keyof typeof metrics)[]).map((k) => {
          const delta = data.weeks[0][k] - data.weeks[1][k];
          return (
            <section key={k}>
              <b>{metrics[k]}</b> · к предыдущим 7 дням: {delta > 0 ? "+" : ""}
              {delta}
              <div className="tcSummary">
                {data.weeks.map((w) => (
                  <div key={w.start}>
                    <small>
                      {dayLabel(w.start).slice(0, 5)} –{" "}
                      {dayLabel(w.end).slice(0, 5)}
                    </small>
                    <b>{w[k]}</b>
                    <progress
                      aria-label={metrics[k] + " " + w.start}
                      value={w[k]}
                      max={Math.max(1, ...data.weeks.map((v) => v[k]))}
                    />
                  </div>
                ))}
              </div>
            </section>
          );
        })}
        <small>
          Отправки и ответы учитываются по дате события, версии и выпуски по
          дате регистрации, этапы по факту исполнения. Архив и закрытые сделки
          исключены.
        </small>
      </section>
    );
  return (
    <section className="tcList">
      <header>
        <h2>От выигрыша до передачи клиенту</h2>
        {stamp}
      </header>
      <div className="tcFilters">
        <input
          type="search"
          aria-label="Поиск по контрактам"
          placeholder="Клиент, сделка, этап"
          value={q}
          onChange={(e) => search(e.target.value)}
        />
        <button aria-pressed={late} onClick={() => only(!late)}>
          Только просроченные
        </button>
        <button
          onClick={() => {
            search("");
            only(false);
          }}
        >
          Сбросить
        </button>
      </div>
      <div className="tcSummary">
        <div>
          <b>{rows.length}</b>
          <small>Сделок после выигрыша</small>
        </div>
        <div>
          <b>{rows.filter((r) => r.late).length}</b>
          <small>С нарушением срока</small>
        </div>
        <div>
          <b>{rows.reduce((n, r) => n + r.late, 0)}</b>
          <small>Просроченных этапов</small>
        </div>
        <div>
          <b>{rows.filter((r) => !r.total || r.undated).length}</b>
          <small>Без плана или с пропусками дат</small>
        </div>
      </div>
      {!rows.length && <p>Нет контрактов по выбранным условиям.</p>}
      {rows.map((r) => (
        <article key={r.id}>
          <div>
            <Link to={"/deals/" + r.id + "?tab=execution"}>
              {r.number} · {r.client}
            </Link>
            <small>
              {r.manager} · {r.status}
            </small>
          </div>
          <div>
            <b>
              {r.title ||
                (!r.total
                  ? "План не задан"
                  : r.undated
                    ? "Уточнить сроки"
                    : "Все этапы выполнены")}
            </b>
            {r.due && <span>{dayLabel(r.due)}</span>}
          </div>
          <div>
            Выполнено {r.done} / {r.total}
            <small>
              Просрочено: {r.late} · без даты: {r.undated}
            </small>
          </div>
          <div>
            <Link to={"/deals/" + r.id + "?tab=technique"}>Техника →</Link>
            <Link to={"/deals/" + r.id + "?tab=execution"}>
              План исполнения →
            </Link>
          </div>
        </article>
      ))}
    </section>
  );
}
