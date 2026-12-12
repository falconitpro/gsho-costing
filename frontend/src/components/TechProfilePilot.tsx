import { useState } from "react";
import { api } from "../api";

type Field = { key: string; section: string; name: string; requirement: string; unit: string; required: boolean; reason?: string; blocking?: boolean; origin?: string };
type Preview = { title: string; profile: string; version: string; fields: Field[]; excluded: Field[]; blocking: string[] };
type Answer = { key: string; section: string; name: string; unit: string; requirement: string; required: boolean; value: string; confirmed: boolean; confirmation: string; evidence: string };
type Review = { confirmed: number; answered: number; missing_required: string[]; rows: Answer[]; file?: string };

export default function TechProfilePilot({ base, dirty }: { base: string; dirty: boolean }) {
  const [profile, select] = useState("");
  const [view, setView] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const url = base + "/tech-profile/pilot-1/" + profile;
  const [review, setReviewState] = useState<Review | null>(null);
  const [onlyFilled, setOnlyFilled] = useState(false);
  // Результат проверки не пропадает при сворачивании блока и смене вкладки (до закрытия браузера).
  const stored = (u: string) => { try { return JSON.parse(sessionStorage.getItem("pilot-review:" + u) || "null") as Review | null; } catch { return null; } };
  function setReview(r: Review | null, u = url) {
    setReviewState(r);
    try { if (r) sessionStorage.setItem("pilot-review:" + u, JSON.stringify(r)); else sessionStorage.removeItem("pilot-review:" + u); } catch { /* приватный режим */ }
  }
  async function run(download = false) {
    setBusy(true); setError("");
    try {
      if (download) await api.download(url + "?xlsx=true", profile + "-pilot-1.xlsx");
      else setView(await api.get<Preview>(url));
    } catch (e) { if (!download) setView(null); setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function check(file?: File) {
    if (!file) return;
    setBusy(true); setError(""); setReview(null);
    try { setReview({ ...(await api.upload<Review>(url + "/review", file)), file: file.name }); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <details className="card">
    <summary>Запрос заводу · ПДМ и ШАС · АКБ / дизель (пилот)</summary>
    <p>Пробный технический опросник, не полный RFQ. Используются сохранённые требования позиции. Действующий шаблон и сделка не меняются, файл не отправляется заводу.</p>
    <div className="row"><label>Исполнение <select disabled={busy} value={profile} onChange={(e) => { const p = e.target.value; select(p); setView(null); setError(""); setReviewState(p ? stored(base + "/tech-profile/pilot-1/" + p) : null); }}>
      <option value="">Выберите исполнение</option><option value="lhd-bev">ПДМ на АКБ</option><option value="truck-bev">Шахтный самосвал на АКБ</option><option value="lhd-diesel">Дизельная ПДМ</option><option value="truck-diesel">Дизельный ШАС</option>
    </select></label>
    <button className="btn ghost" disabled={busy || !profile || dirty} onClick={() => run()}>Показать состав</button>
    {view && <button className="btn ghost" disabled={dirty || busy || view.blocking.length > 0} onClick={() => run(true)}>Скачать пилотный XLSX</button>}</div>
    {dirty && <p>Дождитесь сохранения изменений в таблице.</p>}
    {error && <p role="alert">{error}</p>}
    {view && !dirty && <div><p>{view.title} · версия {view.version} · строк в файле: {view.fields.length}. Ответы заводов и внутренние комментарии не включены.</p>
      {Array.from(new Set(view.fields.map(f => f.section))).map(s => <details key={s}><summary>{s}</summary><ul>
        {view.fields.filter(f => f.section === s).map(f => <li key={f.key}>{f.name}{f.unit && " (" + f.unit + ")"}{f.required && " · обязательное"}{f.requirement && ": " + f.requirement}</li>)}
      </ul></details>)}
      {view.blocking.length > 0 && <div className="alert error" role="alert"><b>Скачать нельзя: обязательные требования клиента не подходят к профилю «{view.title}».</b>
        <ul>{view.excluded.filter(f => f.blocking).map(f => <li key={f.key}>{f.origin && f.origin + " → "}{f.name}: «{f.requirement}»</li>)}</ul>
        Исправьте или удалите требование в таблице характеристик ниже, либо отметьте «В РФ», и нажмите «Показать состав» снова.</div>}
      <p>Не войдут в запрос заводу: {view.excluded.length}.</p>
      {view.excluded.filter(f => !f.blocking).length > 0 && <details><summary>Показать исключённые строки</summary><ul>{view.excluded.filter(f => !f.blocking).map(f => <li key={f.key}>{f.name}{f.requirement && ": " + f.requirement} · {f.reason}</li>)}</ul></details>}
    </div>}
    {profile && <div className="pilot-review">
      <label>Загрузить заполненный пилотный XLSX (проверка, в сделку не записывается) <input type="file" accept=".xlsx" disabled={busy} onChange={e => { const f = e.currentTarget.files?.[0]; e.currentTarget.value = ""; check(f); }} /></label>
      {busy && <p>Проверяю файл…</p>}
      {review && <div data-testid="pilot-review">
        <p><b>Файл {review.file ? "«" + review.file + "» " : ""}проверен.</b> Заполнено: {review.answered} из {review.rows.length}. Подтверждено с источником: {review.confirmed ?? 0}. Обязательных без ответа: {review.missing_required.length}. Наличие ответа не означает соответствия.</p>
        {review.answered === 0 && <p role="alert">В файле нет ответов. Ответы вносятся в столбец H «Ответ завода / 供应商答复», источник — в столбец I, подтверждение каждой строки — в J.</p>}
        {review.missing_required.length > 0 && <p className="alert error">Не заполнены обязательные: {review.missing_required.join("; ")}</p>}
        <label><input type="checkbox" checked={onlyFilled} onChange={e => setOnlyFilled(e.target.checked)} /> Только заполненные</label>
        <div className="pilot-review-scroll"><table className="table"><thead><tr><th>Раздел</th><th>Параметр</th><th>Требование</th><th>Ответ завода</th><th>Источник</th><th>Подтверждение</th></tr></thead>
          <tbody>{review.rows.filter(r => !onlyFilled || r.value).map(r => <tr key={r.key} className={!r.value && r.required ? "pilot-review-missing" : undefined}>
            <td>{r.section}</td><td>{r.name}{r.unit && " (" + r.unit + ")"}{r.required && " · обяз."}</td><td>{r.requirement || "—"}</td>
            <td>{r.value ? <b>{r.value}</b> : <span className="muted">не заполнено</span>}</td><td>{r.evidence || "—"}</td><td>{r.confirmed ? "С источником" : r.confirmation === "Нет / 否" ? "Завод не подтверждает" : "Требуется проверка"}</td></tr>)}</tbody></table></div>
        <button className="btn ghost" onClick={() => setReview(null)}>Очистить результат</button>
      </div>}
    </div>}
  </details>;
}
