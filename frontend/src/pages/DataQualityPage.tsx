import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Crumbs } from "../components/Levels";
import { ErrorState, Loading } from "../components/States";

/** D-249: «Качество данных» — что не заполнено в справочниках и учёте, кто отвечает и где это исправить.
 *  Экран только считает и ведёт на существующие страницы; каждый видит проверки своего участка (ЗГД и администратор — все). */
type Check = { key: string; title: string; hint: string; owner: string; url: string; severity: "bad" | "warn"; count: number | null; sample: string[]; more: number; error: boolean };
type Data = { generated_at: string; issues: number; bad: number; checked: number; errors: number; areas: { key: string; title: string; checks: Check[] }[] };

export default function DataQualityPage() {
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState("");
  const [all, setAll] = useState(false);
  const load = () => { setErr(""); api.get<Data>("/api/data-quality").then(setD).catch((e) => setErr((e as Error).message)); };
  useEffect(() => { load(); }, []);
  if (!d) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading text="Проверяем справочники…" />;
  const errors = d.errors ?? 0;
  const ok = d.checked - d.issues - errors;
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Качество данных" }]} />
      <div className="page-head"><h1>Качество данных</h1>
        <button type="button" className="btn ghost" onClick={load}>Проверить заново</button></div>
      <div className={"dq-sum" + (d.bad || errors ? " bad" : d.issues ? " warn" : " ok")} role="status">
        {d.issues === 0 && !errors ? <b>Всё заполнено: {d.checked} проверок без замечаний.</b>
          : <><b>Требуют внимания: {d.issues} из {d.checked}</b>{d.bad > 0 && <> · мешают работе: {d.bad}</>} · в порядке: {ok}{errors > 0 && <> · не выполнено проверок: {errors}</>}</>}
        <span className="muted"> Пробелы в справочниках искажают сводки и останавливают процессы — закройте сначала красные.</span>
      </div>
      <label className="dq-all"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> показать и пройденные проверки</label>
      {d.areas.map((a) => {
        const list = a.checks.filter((c) => all || c.count || c.error);
        return (
          <section key={a.key} className="dq-area">
            <h2>{a.title} <span className="dq-n">{a.checks.filter((c) => c.count).length} из {a.checks.length}</span></h2>
            {list.length === 0 && <div className="dq-done">✓ Замечаний нет</div>}
            {list.map((c) => (
              <article key={c.key} className={"dq-item " + (c.error ? "err" : c.count ? c.severity : "ok")}>
                <div className="dq-count">{c.error ? "?" : c.count ? c.count : "✓"}</div>
                <div className="dq-body">
                  <div className="dq-title">{c.title}</div>
                  <div className="dq-hint">{c.error ? "Проверка не выполнилась — сообщите в поддержку." : c.count ? c.hint : "Замечаний нет."}</div>
                  {c.count ? c.sample.length > 0 && <div className="dq-sample">{c.sample.join(" · ")}{c.more > 0 ? ` и ещё ${c.more}` : ""}</div> : null}
                  <div className="dq-owner">Отвечает: {c.owner}</div>
                </div>
                {c.count ? <Link className="btn ghost dq-go" to={c.url}>Исправить</Link> : null}
              </article>))}
          </section>);
      })}
    </>
  );
}
