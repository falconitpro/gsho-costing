import { useState } from "react";
import { api } from "../api";

type Field = { key: string; section: string; name: string; requirement: string; unit: string; required: boolean; reason?: string; blocking?: boolean; origin?: string };
type Preview = { title: string; profile: string; version: string; fields: Field[]; excluded: Field[]; blocking: string[] };
type Review = { answered: number; missing_required: string[]; rows: { key: string; name: string; value: string; evidence: string }[] };

export default function TechProfilePilot({ base, dirty }: { base: string; dirty: boolean }) {
  const [profile, select] = useState("");
  const [view, setView] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<Review | null>(null);
  const url = base + "/tech-profile/pilot-1/" + profile;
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
    try { setReview(await api.upload<Review>(url + "/review", file)); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <details className="card">
    <summary>Пилот: опросники техники на АКБ</summary>
    <p>Пробный технический опросник, не полный RFQ. Используются сохранённые требования позиции. Действующий шаблон и сделка не меняются, файл не отправляется заводу.</p>
    <div className="row"><label>Исполнение <select disabled={busy} value={profile} onChange={(e) => { select(e.target.value); setView(null); setError(""); setReview(null); }}>
      <option value="">Выберите исполнение</option><option value="lhd-bev">ПДМ на АКБ</option><option value="truck-bev">Шахтный самосвал на АКБ</option>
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
      <label>Проверить заполненный пилотный XLSX без записи в сделку <input type="file" accept=".xlsx" disabled={busy} onChange={e => { check(e.currentTarget.files?.[0]); e.currentTarget.value = ""; }} /></label>
      {review && <div><p>Получено ответов: {review.answered} из {review.rows.length}. Обязательных без ответа: {review.missing_required.length}. Наличие ответа не означает соответствия.</p>
        {review.missing_required.length > 0 && <p>Не заполнены: {review.missing_required.join("; ")}</p>}
        <ul>{review.rows.filter(r => r.value).map(r => <li key={r.key}>{r.name}: {r.value}{r.evidence && " · " + r.evidence}</li>)}</ul></div>}
    </div>}
  </details>;
}
