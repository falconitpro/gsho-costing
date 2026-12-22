import { useEffect, useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import { ErrorState, Loading } from "./States";
import { notifySaved } from "../toast";
import "./ContractReviewSettings.css";

/** D-228: Настройки → «ИИ» (ЗГД, администратор): модели по задачам, лимиты, аварийная остановка, расходы, проверка подключения.
 *  Ключи провайдеров здесь не вводятся и не показываются — только на сервере (вводит владелец). */
type Price = { in: number; out: number } | null;
type Task = { key: string; title: string; class: number; class_title: string; where: string; live: boolean; provider: string; model: string; default_model: string;
  custom: boolean; price: Price; masked: boolean; provider_ready: boolean };
type Prov = { key: string; title: string; configured: boolean; enabled?: boolean; ru: boolean; note: string; model?: string };
type ReviewLimits = { max_file_mb: number; max_pages: number; max_chars: number; max_ocr_pages: number };
const reviewFields: { key: keyof ReviewLimits; label: string; max: number; suggested: number }[] = [
  { key: "max_file_mb", label: "Размер одного файла, МБ", max: 100, suggested: 100 },
  { key: "max_pages", label: "Страниц в одном документе", max: 10000, suggested: 500 },
  { key: "max_chars", label: "Символов в одном документе", max: 20000000, suggested: 1000000 },
  { key: "max_ocr_pages", label: "Страниц OCR в документе", max: 10000, suggested: 500 },
];
type D = { contract_review_limits: ReviewLimits; stopped: boolean; user_daily_limit: number; month_budget_rub: number; month_spent_rub: number; tasks: Task[]; class_models: Record<string, string>;
  prices: { model: string; in: number | null; out: number | null }[]; providers: Prov[]; provider_titles: Record<string, string>; provider_models?: Record<string, string>;
  mask: "foreign" | "always"; assistant_on: boolean; assistant_ready: boolean; ocr_engine?: "auto" | "vision" | "llm"; ocr_active?: "vision" | "llm" };
type Agg = { key: string; calls: number; tokens: number; cost_rub: number; errors: number; unpriced: number; title?: string; name?: string };
type U = { days: number; month_spent_rub: number; by_task: Agg[]; by_model: Agg[]; by_user: Agg[]; by_day: Agg[] };

const rub = (v: number) => v.toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + " ₽";
const num = (v: number) => v.toLocaleString("ru-RU");

export default function AiSettings() {
  const [d, setD] = useState<D | null>(null);
  const [u, setU] = useState<U | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [route, setRoute] = useState<Record<string, { provider: string; model: string }>>({});
  const [price, setPrice] = useState<Record<string, { in: string; out: string }>>({});
  const [lim, setLim] = useState({ daily: "", budget: "" });
  const [reviewLimits, setReviewLimits] = useState<Record<string, string>>({});
  const [test, setTest] = useState("");
  const load = () => {
    setErr("");
    api.get<D>("/api/ai/settings").then((r) => {
      setD(r);
      setRoute(Object.fromEntries(r.tasks.filter((t) => t.custom).map((t) => [t.key, { provider: t.provider, model: t.model }])));
      setPrice(Object.fromEntries(r.prices.map((p) => [p.model, { in: p.in == null ? "" : String(p.in), out: p.out == null ? "" : String(p.out) }])));
      setLim({ daily: String(r.user_daily_limit), budget: String(r.month_budget_rub) });
      setReviewLimits(Object.fromEntries(reviewFields.map((f) => [f.key, String(r.contract_review_limits[f.key])])));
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
  const runTest = async (task = "check", provider = "") => {
    setTest("Проверяю…");
    try { const r = await api.post<{ ok: boolean; message?: string; model?: string; ms?: number }>(`/api/ai/test?task=${task}${provider ? `&provider=${provider}` : ""}`, {});
      setTest(r.ok ? `Работает: модель ${r.model}, ответ за ${r.ms} мс` : r.message || "Не работает"); load(); }
    catch (e) { setTest((e as Error).message); }
  };
  const reviewLimitsValid = reviewFields.every((f) => reviewLimits[f.key] !== "" && Number.isInteger(Number(reviewLimits[f.key])) && Number(reviewLimits[f.key]) >= 0 && Number(reviewLimits[f.key]) <= f.max);
  const reviewLimitsChanged = reviewFields.some((f) => Number(reviewLimits[f.key]) !== d.contract_review_limits[f.key]);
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
            <b>{p.title}{!p.ru && <span className="badge warn ai-foreign">зарубежный</span>}</b><span>{p.configured ? (p.enabled === false ? "ключ есть, выключено" : "подключено") : "не подключено"}</span><small className="muted">{p.note}</small>
            {p.configured && p.key !== "yandex" && p.key !== "office" && <button className="btn ghost ai-mini" onClick={() => runTest("check", p.key)}>Проверить{p.model ? ` ${p.model}` : ""}</button>}
          </div>))}</div>
        <div className="row ai-test"><button className="btn ghost" onClick={() => runTest()}>Проверить подключение</button>{test && <span role="status">{test}</span>}</div>
      </div>

      <div className="card">
        <h2>Помощник и личные данные</h2>
        <div className="ai-toggles">
          <label className="ai-tg"><input type="checkbox" checked={d.assistant_on} onChange={(e) => put({ assistant_on: e.target.checked }, e.target.checked ? "ИИ в помощнике включён" : "ИИ в помощнике выключен")} />
            <span><b>ИИ в помощнике CRM</b><small className="muted">помощник переформулирует ответы из данных CRM (модели уходит только готовый текст ответа) и отвечает на общие вопросы{d.assistant_on && !d.assistant_ready ? " — провайдер задачи не подключён" : ""}</small></span></label>
          <label className="ai-tg"><input type="checkbox" checked={d.mask === "always"} onChange={(e) => put({ mask: e.target.checked ? "always" : "foreign" })} />
            <span><b>Заменять личные данные метками и для российских моделей</b><small className="muted">ФИО, телефоны, почта, паспорт, СНИЛС, ИНН физлица → метки до отправки, в ответе — обратно. Для зарубежных провайдеров — всегда</small></span></label>
          <label className="ai-tg"><input type="checkbox" checked={d.ocr_engine !== "llm"} onChange={(e) => put({ ocr_engine: e.target.checked ? "auto" : "llm" }, e.target.checked ? "Сканы — Vision OCR" : "Сканы — модель задачи")} />
            <span><b>Сканы и фото распознавать Yandex Vision OCR</b><small className="muted">специализированный сервис: дешевле (≈0,11 ₽ за страницу) и не «додумывает» текст; страницу, которую он не прочитал, распознаёт модель задачи.{" "}
              {d.ocr_active === "vision" ? "Сейчас: Vision OCR" : d.ocr_engine !== "llm" ? "Vision OCR не подключён — сейчас модель задачи" : "Сейчас: модель задачи"}</small></span></label>
        </div>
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
        <h2>Комплексная проверка договоров</h2>
        <p className="muted">0 — без ограничения анализа. Лимиты применяются к каждому выбранному документу. Максимальный размер новой загрузки — 100 МБ. Дневной лимит и бюджет ИИ действуют отдельно.</p>
        <div className="ai-review-limits">
          {reviewFields.map((f) => <div className="ai-review-limit" key={f.key}>
            <label className="f">{f.label}
              <input type="number" min={0} max={f.max} step={1} value={reviewLimits[f.key] ?? ""} onChange={(e) => setReviewLimits((old) => ({ ...old, [f.key]: e.target.value }))} />
            </label>
            <label className="ai-tg"><input type="checkbox" checked={reviewLimits[f.key] === "0"} onChange={(e) => setReviewLimits((old) => ({ ...old, [f.key]: e.target.checked ? "0" : String(f.suggested) }))} />Без лимита анализа</label>
          </div>)}
        </div>
        <div className="row">
          <button className="btn" disabled={!reviewLimitsValid || !reviewLimitsChanged} onClick={() => put({ contract_review_limits: Object.fromEntries(reviewFields.map((f) => [f.key, Number(reviewLimits[f.key])])) }, "Лимиты проверки договоров сохранены")}>Сохранить лимиты проверки</button>
          <button className="btn ghost" onClick={() => setReviewLimits({ max_file_mb: "100", max_pages: "0", max_chars: "0", max_ocr_pages: "0" })}>Рекомендуемые значения</button>
        </div>
        <small className="muted">Изменения применяются к новым проверкам. Уже запущенные сохраняют исходные параметры.</small>
      </div>

      <div className="card">
        <h2>Какая модель для какой задачи</h2>
        <p className="muted">Здесь — единственное место, где выбирается модель: Канцелярия, юридический блок и помощник берут её отсюда. Пустая модель — по умолчанию (класс 1 — {d.class_models["1"]}, 2 — {d.class_models["2"]}, 3 — {d.class_models["3"]}). Имя — как в каталоге провайдера. Класс 4 во внешние модели не отправляется.</p>
        <table className="ai-tasks"><thead><tr><th>Задача</th><th>Класс</th><th>Провайдер</th><th>Модель</th><th className="num" title="вход / выход">₽ / 1000</th><th></th></tr></thead>
          <tbody>{d.tasks.filter((t) => t.key !== "check").map((t) => (
            <tr key={t.key} className={t.class === 4 ? "ai-c4" : undefined}>
              <td>{t.title}{!t.live && <span className="badge">готовится</span>}<small className="muted ai-where">{t.where}</small></td><td title={t.class_title}>{t.class}</td>
              {t.class === 4 ? <td colSpan={4}><span className="muted">без внешней модели — никогда</span></td> : <>
              <td><select aria-label={`Провайдер: ${t.title}`} value={route[t.key]?.provider || "yandex"} onChange={(e) => setRoute({ ...route, [t.key]: { provider: e.target.value, model: route[t.key]?.model || "" } })}>
                {Object.entries(d.provider_titles).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
                {t.masked && <small className="muted ai-mask-note">личные данные — метками</small>}{!t.provider_ready && <small className="ai-warn-note">не подключён</small>}</td>
              <td><input aria-label={`Модель: ${t.title}`} placeholder={`${(route[t.key]?.provider && route[t.key]?.provider !== "yandex" && d.provider_models?.[route[t.key]!.provider]) || t.default_model} (по умолчанию)`} value={route[t.key]?.model || ""} onChange={(e) => setRoute({ ...route, [t.key]: { provider: route[t.key]?.provider || "yandex", model: e.target.value } })} /></td>
              <td className="num">{t.price == null ? "—" : t.price.in === t.price.out ? t.price.in : `${t.price.in} / ${t.price.out}`}</td>
              <td>{t.live && <button className="btn ghost ai-mini" onClick={() => runTest(t.key)}>Проверить</button>}</td></>}
            </tr>))}</tbody></table>
        <div className="row ai-test"><button className="btn" onClick={() => put({ routing: route })}>Сохранить модели</button>{test && <span role="status">{test}</span>}</div>
      </div>

      <div className="card">
        <h2>Цены моделей</h2>
        <p className="muted">₽ за 1000 токенов по тарифу провайдера — вход и выход отдельно. Заполнено по тарифу Yandex AI Studio на ноябрь 2026; DeepSeek — уточните в консоли. Пусто — цена не задана: обращения учитываются, стоимость — нет.</p>
        <div className="ai-prices">{Object.keys(price).sort().map((m) => (
          <fieldset key={m} className="ai-price"><legend>{m}</legend>
            <label className="f">вход<input type="number" min={0} step="0.01" value={price[m].in} onChange={(e) => setPrice({ ...price, [m]: { ...price[m], in: e.target.value } })} /></label>
            <label className="f">выход<input type="number" min={0} step="0.01" value={price[m].out} onChange={(e) => setPrice({ ...price, [m]: { ...price[m], out: e.target.value } })} /></label>
          </fieldset>))}</div>
        <button className="btn" onClick={() => put({ prices: Object.fromEntries(Object.entries(price).map(([k, v]) => [k, v.in === "" && v.out === "" ? null : { in: v.in === "" ? Number(v.out) : Number(v.in), out: v.out === "" ? Number(v.in) : Number(v.out) }])) })}>Сохранить цены</button>
      </div>
    </div>);
}
