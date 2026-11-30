import { useEffect, useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import { ErrorState, Loading } from "./States";
import { notifySaved } from "../toast";

/** D-228: Настройки → «ИИ» (ЗГД, администратор): модели по задачам, лимиты, аварийная остановка, расходы, проверка подключения.
 *  Ключи провайдеров здесь не вводятся и не показываются — только на сервере (вводит владелец). */
type Task = { key: string; title: string; class: number; class_title: string; where: string; live: boolean; model: string; custom: boolean; price: number | null };
type Prov = { key: string; title: string; configured: boolean; enabled?: boolean; note: string };
type D = { stopped: boolean; user_daily_limit: number; month_budget_rub: number; month_spent_rub: number; tasks: Task[]; class_models: Record<string, string>;
  prices: { model: string; price: number | null }[]; providers: Prov[] };
type Agg = { key: string; calls: number; tokens: number; cost_rub: number; errors: number; unpriced: number; title?: string; name?: string };
type U = { days: number; month_spent_rub: number; by_task: Agg[]; by_model: Agg[]; by_user: Agg[]; by_day: Agg[] };

const rub = (v: number) => v.toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + " ₽";
const num = (v: number) => v.toLocaleString("ru-RU");

export default function AiSettings() {
  const [d, setD] = useState<D | null>(null);
  const [u, setU] = useState<U | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [route, setRoute] = useState<Record<string, string>>({});
  const [price, setPrice] = useState<Record<string, string>>({});
  const [lim, setLim] = useState({ daily: "", budget: "" });
  const [test, setTest] = useState("");
  const load = () => {
    setErr("");
    api.get<D>("/api/ai/settings").then((r) => {
      setD(r);
      setRoute(Object.fromEntries(r.tasks.filter((t) => t.custom).map((t) => [t.key, t.model])));
      setPrice(Object.fromEntries(r.prices.map((p) => [p.model, p.price == null ? "" : String(p.price)])));
      setLim({ daily: String(r.user_daily_limit), budget: String(r.month_budget_rub) });
    }).catch((e) => setErr((e as Error).message));
    api.get<U>("/api/ai/usage?days=30").then(setU).catch(() => setU(null));
  };
  useEffect(load, []);
  if (!d) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading card />;
  const put = async (body: Record<string, unknown>, done = "Сохранено") => {
    try { const r = await api.put<D>("/api/ai/settings", body); setD(r); notifySaved(setMsg, done); }
    catch (e) { setMsg((e as Error).message); }
  };
  const stop = async () => {
    if (d.stopped) return put({ stopped: false }, "ИИ запущен");
    if (await askConfirm("Остановить ИИ? Ни один запрос не уйдёт к внешней модели; Канцелярия, юридический блок и помощник продолжат работать без ИИ.", { ok: "Остановить" })) put({ stopped: true }, "ИИ остановлен");
  };
  const runTest = async () => {
    setTest("Проверяю…");
    try { const r = await api.post<{ ok: boolean; message?: string; model?: string; ms?: number }>("/api/ai/test", {});
      setTest(r.ok ? `Работает: модель ${r.model}, ответ за ${r.ms} мс` : r.message || "Не работает"); load(); }
    catch (e) { setTest((e as Error).message); }
  };
  const budgetPct = d.month_budget_rub > 0 ? Math.min(100, Math.round(d.month_spent_rub / d.month_budget_rub * 100)) : 0;
  return (
    <div className="ai-set">
      <div className="card">
        <div className="ai-head">
          <h2>ИИ в CRM</h2>
          <span className={`badge ${d.stopped ? "bad" : "ok"}`}>{d.stopped ? "остановлен" : "работает"}</span>
          <button className={`btn ${d.stopped ? "" : "ghost"}`} onClick={stop}>{d.stopped ? "Запустить ИИ" : "Остановить ИИ"}</button>
        </div>
        <p className="muted">Модель предлагает — решает человек. Кадровые и личные данные во внешние модели не уходят. Ключи провайдеров вводит владелец на сервере, здесь они не показываются.</p>
        {msg && <div className="alert info" role="status">{msg}</div>}
        <div className="ai-prov">{d.providers.map((p) => (
          <div key={p.key} className={`ai-prov-i${p.configured ? " ok" : ""}`}>
            <b>{p.title}</b><span>{p.configured ? (p.enabled === false ? "ключ есть, выключено" : "подключено") : "не подключено"}</span><small className="muted">{p.note}</small>
          </div>))}</div>
        <div className="row ai-test"><button className="btn ghost" onClick={runTest}>Проверить подключение</button>{test && <span role="status">{test}</span>}</div>
      </div>

      <div className="card">
        <h2>Расходы и лимиты</h2>
        <div className="ai-budget">
          <div><small className="muted">Потрачено в этом месяце</small><b>{rub(d.month_spent_rub)}</b>
            {d.month_budget_rub > 0 && <><svg className="ai-bar" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true"><rect className="track" width="100" height="6" rx="3" /><rect className={budgetPct >= 90 ? "bad" : "bar"} width={budgetPct} height="6" rx="3" /></svg>
              <small className="muted">{budgetPct}% бюджета; при 100% ИИ останавливается до 1-го числа</small></>}</div>
          <label className="f">Бюджет на месяц, ₽<input type="number" min={0} value={lim.budget} onChange={(e) => setLim({ ...lim, budget: e.target.value })} /></label>
          <label className="f">Обращений на сотрудника в сутки<input type="number" min={0} value={lim.daily} onChange={(e) => setLim({ ...lim, daily: e.target.value })} /></label>
          <button className="btn" disabled={String(d.month_budget_rub) === lim.budget && String(d.user_daily_limit) === lim.daily}
            onClick={() => put({ month_budget_rub: Number(lim.budget) || 0, user_daily_limit: Number(lim.daily) || 0 })}>Сохранить лимиты</button>
        </div>
        {u && (u.by_task.length === 0 ? <p className="muted">За 30 дней обращений к ИИ не было.</p> : <div className="ai-usage">
          <div><h3>По задачам, 30 дней</h3><table><thead><tr><th>Задача</th><th className="num">Обращений</th><th className="num">Токенов</th><th className="num">Стоимость</th></tr></thead>
            <tbody>{u.by_task.map((x) => <tr key={x.key}><td>{x.title}{x.errors > 0 && <span className="muted"> · ошибок {x.errors}</span>}</td><td className="num">{num(x.calls)}</td><td className="num">{num(x.tokens)}</td>
              <td className="num">{rub(x.cost_rub)}{x.unpriced > 0 && <span className="muted" title="для модели не задана цена"> *</span>}</td></tr>)}</tbody></table></div>
          <div><h3>По сотрудникам</h3><table><thead><tr><th>Сотрудник</th><th className="num">Обращений</th><th className="num">Стоимость</th></tr></thead>
            <tbody>{u.by_user.map((x) => <tr key={x.key}><td>{x.name}</td><td className="num">{num(x.calls)}</td><td className="num">{rub(x.cost_rub)}</td></tr>)}</tbody></table></div>
        </div>)}
        {u && u.by_task.some((x) => x.unpriced) && <p className="muted">* у части моделей не задана цена — стоимость занижена; задайте цену ниже.</p>}
      </div>

      <div className="card">
        <h2>Какая модель для какой задачи</h2>
        <p className="muted">Класс задачи определяет модель по умолчанию: 1 — {d.class_models["1"]}, 2 — {d.class_models["2"]}, 3 — {d.class_models["3"]}. Можно задать свою модель задачи (имя — как в каталоге Yandex AI Studio). Класс 4 во внешние модели не отправляется.</p>
        <table className="ai-tasks"><thead><tr><th>Задача</th><th>Раздел</th><th>Класс</th><th>Модель</th><th className="num">₽ / 1000 токенов</th></tr></thead>
          <tbody>{d.tasks.filter((t) => t.key !== "check").map((t) => (
            <tr key={t.key} className={t.class === 4 ? "ai-c4" : undefined}>
              <td>{t.title}{!t.live && <span className="badge">готовится</span>}</td><td>{t.where}</td><td title={t.class_title}>{t.class}</td>
              <td>{t.class === 4 ? <span className="muted">без внешней модели</span>
                : <input aria-label={`Модель: ${t.title}`} placeholder={t.custom ? "" : `${t.model} (по классу)`} value={route[t.key] || ""} onChange={(e) => setRoute({ ...route, [t.key]: e.target.value })} />}</td>
              <td className="num">{t.price == null ? (t.class === 4 ? "" : "—") : t.price}</td>
            </tr>))}</tbody></table>
        <button className="btn" onClick={() => put({ routing: route })}>Сохранить модели</button>
      </div>

      <div className="card">
        <h2>Цены моделей</h2>
        <p className="muted">₽ за 1000 токенов (вход и выход) по тарифу провайдера. Пусто — цена не задана: обращения учитываются, стоимость — нет.</p>
        <div className="ai-prices">{Object.keys(price).sort().map((m) => (
          <label key={m} className="f">{m}<input type="number" min={0} step="0.01" value={price[m]} onChange={(e) => setPrice({ ...price, [m]: e.target.value })} /></label>))}</div>
        <button className="btn" onClick={() => put({ prices: Object.fromEntries(Object.entries(price).map(([k, v]) => [k, v === "" ? null : Number(v)])) })}>Сохранить цены</button>
      </div>
    </div>);
}
