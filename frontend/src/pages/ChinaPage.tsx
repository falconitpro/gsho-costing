import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate } from "../api";
import { Crumbs } from "../components/Levels";
import { ErrorState, Loading } from "../components/States";

/** D-251: «Китай» — сделки, заводы, договоры, сроки и деньги китайского направления на одной странице.
 *  Только чтение; каждая строка ведёт туда, где с ней работают. Видно то же, что пользователь видит в разделах. */
type DealRow = { id: string; number: string; client: string; status: string; manager: string; kp_due: string | null;
  task: { title: string; due: string; who: string; overdue: number } | null };
type Obl = { id: string; direction: "in" | "out"; title: string; counterparty: { name: string }; remaining: string; currency: string;
  legal_due_on: string | null; forecast_on: string | null; status: string; status_title: string; days_overdue: number; deal: { number: string; url: string } | null };
type CItem = { id: string; number: string; title: string; url: string; status?: string; valid_to?: string };
type Data = { today: string; deals_total: number; entities: string[];
  phases: { key: string; title: string; deals: DealRow[] }[];
  factories_waiting: { deal_id: string; deal_number: string; factory: string; model: string; sent_on: string | null; days: number | null }[];
  stages: { deal_id: string; deal_number: string; title: string; on: string; overdue: number }[]; stages_overdue: number;
  contracts: { signing: CItem[]; no_scan: CItem[]; expiring: CItem[] };
  money: { items: Obl[]; total: number; overdue: number; url: string; totals: Record<string, Record<string, string>> } | null };

const num = (s: string) => Number(s).toLocaleString("ru-RU", { maximumFractionDigits: 2 });

export default function ChinaPage() {
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState("");
  const [phase, setPhase] = useState("");
  const load = () => { setErr(""); api.get<Data>("/api/china/overview").then(setD).catch((e) => setErr((e as Error).message)); };
  useEffect(() => { load(); }, []);
  if (!d) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading text="Собираем китайское направление…" />;
  const late = d.phases.reduce((n, p) => n + p.deals.filter((x) => (x.task?.overdue || 0) > 0).length, 0);
  const shown = d.phases.filter((p) => !phase || p.key === phase);
  const c = d.contracts;
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Китай" }]} />
      <div className="page-head"><h1>Китай</h1>{d.entities.length > 0 && <span className="muted">{d.entities.join(", ")}</span>}</div>

      <div className="cn-kpis">
        <button type="button" className={"cn-kpi" + (!phase ? " on" : "")} onClick={() => setPhase("")}><b>{d.deals_total}</b><span>сделок в работе</span></button>
        {d.phases.map((p) => <button key={p.key} type="button" className={"cn-kpi" + (phase === p.key ? " on" : "")} onClick={() => setPhase(phase === p.key ? "" : p.key)}>
          <b>{p.deals.length}</b><span>{p.title.toLowerCase()}</span></button>)}
        {late > 0 && <div className="cn-kpi bad"><b>{late}</b><span>с просроченной задачей</span></div>}
      </div>

      <section className="cn-sec">
        <h2>Сделки</h2>
        {d.deals_total === 0 && <div className="cn-empty">Сделок с заводами из КНР в работе нет.</div>}
        {shown.filter((p) => p.deals.length).map((p) => (
          <div key={p.key} className="cn-phase">
            <h3>{p.title} <span className="cn-n">{p.deals.length}</span></h3>
            <div className="cn-rows">
              {p.deals.map((x) => (
                <Link key={x.id} to={`/deals/${x.id}`} className={"cn-row" + ((x.task?.overdue || 0) > 0 ? " late" : "")}>
                  <span className="cn-num">{x.number}</span>
                  <span className="cn-main"><b>{x.client}</b><span className="muted"> · {x.status}{x.manager && ` · ${x.manager}`}</span>
                    {x.task && <span className="cn-task">Сейчас: {x.task.title}{x.task.who && ` · ${x.task.who}`} · до {fmtDate(x.task.due)}{x.task.overdue > 0 && <b className="bad"> · просрочено {x.task.overdue} дн.</b>}</span>}</span>
                  {x.kp_due && <span className="cn-side">КП до {fmtDate(x.kp_due)}</span>}
                </Link>))}
            </div>
          </div>))}
      </section>

      <div className="cn-grid">
        <section className="cn-sec">
          <h2>Ждём ответа завода <span className="cn-n">{d.factories_waiting.length}</span></h2>
          {d.factories_waiting.length === 0 ? <div className="cn-empty">Запросов без ответа нет.</div> : (
            <div className="cn-rows">{d.factories_waiting.map((x, i) => (
              <Link key={i} to={`/deals/${x.deal_id}?tab=offers`} className={"cn-row" + ((x.days || 0) > 5 ? " late" : "")}>
                <span className="cn-num">{x.deal_number}</span>
                <span className="cn-main"><b>{x.factory}</b>{x.model && <span className="muted"> · {x.model}</span>}</span>
                <span className="cn-side">{x.sent_on ? `запрос ${fmtDate(x.sent_on)} · ${x.days} дн.` : "запрос не отправлен"}</span>
              </Link>))}</div>)}
        </section>

        <section className="cn-sec">
          <h2>Сроки исполнения на 2 недели <span className="cn-n">{d.stages.length}</span>{d.stages_overdue > 0 && <span className="cn-bad"> просрочено {d.stages_overdue}</span>}</h2>
          {d.stages.length === 0 ? <div className="cn-empty">Ближайших этапов нет.</div> : (
            <div className="cn-rows">{d.stages.map((x, i) => (
              <Link key={i} to={`/deals/${x.deal_id}?tab=execution`} className={"cn-row" + (x.overdue ? " late" : "")}>
                <span className="cn-num">{x.deal_number}</span>
                <span className="cn-main">{x.title}</span>
                <span className="cn-side">{fmtDate(x.on)}{x.overdue > 0 && ` · просрочен ${x.overdue} дн.`}</span>
              </Link>))}</div>)}
        </section>
      </div>

      {d.money && (
        <section className="cn-sec">
          <h2>Платежи: просрочено и на 30 дней <span className="cn-n">{d.money.total}</span>{d.money.overdue > 0 && <span className="cn-bad"> просрочено {d.money.overdue}</span>}
            <Link to={d.money.url} className="cn-more">все в «Финансах» →</Link></h2>
          {Object.keys(d.money.totals).length > 0 && <div className="cn-totals">{Object.entries(d.money.totals).map(([cur, t]) => (
            <span key={cur}>{cur}: получить <b>{num(t.in_remaining)}</b> · заплатить <b>{num(t.out_remaining)}</b></span>))}</div>}
          {d.money.items.length === 0 ? <div className="cn-empty">Открытых платежей на ближайший месяц нет.</div> : (
            <div className="cn-rows">{d.money.items.map((o) => (
              <Link key={o.id} to={o.deal?.url || d.money!.url} className={"cn-row" + (o.status === "overdue" ? " late" : "")}>
                <span className={"cn-dir " + o.direction}>{o.direction === "in" ? "↓ получить" : "↑ заплатить"}</span>
                <span className="cn-main"><b>{o.counterparty.name || o.title}</b><span className="muted"> · {o.title}{o.deal && ` · ${o.deal.number}`}</span></span>
                <span className="cn-side"><b>{num(o.remaining)} {o.currency}</b> · {fmtDate(o.legal_due_on || o.forecast_on || "")}{o.days_overdue > 0 ? ` · просрочено ${o.days_overdue} дн.` : ` · ${o.status_title}`}</span>
              </Link>))}</div>)}
        </section>)}

      <section className="cn-sec">
        <h2>Договоры</h2>
        <div className="cn-grid3">
          {([["signing", "В работе и на подписании"], ["no_scan", "Подписаны, нет скана"], ["expiring", "Истекают за 60 дней"]] as const).map(([k, t]) => (
            <div key={k} className="cn-box">
              <h3>{t} <span className="cn-n">{c[k].length}</span></h3>
              {c[k].length === 0 ? <div className="cn-empty">Нет</div> : c[k].slice(0, 8).map((x) => (
                <Link key={x.id} to={x.url} className="cn-line"><b>{x.number}</b> {x.title}{x.status && <span className="muted"> · {x.status}</span>}{x.valid_to && <span className="muted"> · до {fmtDate(x.valid_to)}</span>}</Link>))}
              {c[k].length > 8 && <Link to="/legal?tab=contracts" className="cn-line muted">ещё {c[k].length - 8} в реестре →</Link>}
            </div>))}
        </div>
      </section>
    </>
  );
}
