import { useEffect, useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import "./ContractRiskReview.css";

type Limits = { max_file_mb: number; max_pages: number; max_chars: number; max_ocr_pages: number };
type Source = { documents?: Source[]; limits?: Limits; mode?: string; id: string; name: string; kind: string; version: number; uploaded_at: string; sha256?: string; provider?: string; model?: string };
type FileCoverage = { id: string; name: string; pages?: number; read_pages?: number; processed_pages?: number; ocr_pages?: number; ocr_success?: number; selected_chars?: number; extraction_complete?: boolean; source_chars_known?: boolean };
type Coverage = { stage?: string; failed_chunks?: number; pending_chunks?: number; planned_calls?: number; blocked_reason?: string | null; blocked_fragment?: number | null; current_fragment?: number | null; documents?: number; read_documents?: number; files?: FileCoverage[]; checked_chunks?: number; chunks?: number; source_chars?: number; source_chars_known?: boolean; selected_chars?: number; pages?: number; read_pages?: number; processed_pages?: number; ocr_pages?: number; ocr_success?: number; extraction_complete?: boolean; synthesis_complete?: boolean };
type Finding = { file_name?: string; key: string; role: string; severity: string; clause: string; quote: string; title: string; impact: string; proposal: string; action: string; verified: boolean; section: number };
type Result = { findings?: Finding[]; summaries?: string[]; warnings?: string[]; provider?: string; model?: string };
type Review = { can_resume?: boolean; id: string; source: Source; status: string; created_at: string; count: number; coverage: Coverage; result?: Result };
type Data = { limits: Limits; modes: Record<string, string>; files: Source[]; reviews: Review[]; roles: Record<string, string>; provider: string; model: string; ocr_provider: string; ocr_model: string; available: boolean; availability_reason?: string };
type Comparison = { new: Finding[]; repeated: Finding[]; not_repeated: Finding[]; comparable: boolean };
const levels: Record<string, string> = { critical: "Критический", high: "Высокий", medium: "Средний", low: "Низкий" };
const states: Record<string, string> = { running: "Обработка", complete: "Проверка завершена", partial: "Неполная проверка", failed: "Не выполнено", interrupted: "Прервано" };
const kinds: Record<string, string> = { draft: "Проект", for_signing: "На подпись", signed_scan: "Подписанный скан", edo: "ЭДО", other: "Другой файл" };
const sourceName = (s: Source) => `${kinds[s.kind] || s.kind} v${s.version} — ${s.name}`;
const modeNames: Record<string, string> = { quick: "Быстрая", full: "Комплексная", deep: "Углублённая" };
const limitText = (n: number) => n === 0 ? "без лимита" : n.toLocaleString("ru-RU");
const finished = (r: Review) => ["complete", "partial"].includes(r.status);
const explanation = (e: unknown) => e instanceof Error ? e.message : "Не удалось выполнить запрос";

export default function ContractRiskReview({ id, onFiles }: { id: string; onFiles: () => void }) {
  const url = `/api/legal/contracts/${id}/risk-reviews`;
  const [data, setData] = useState<Data | null>(null);
  const [file, setFile] = useState("");
  const [attachments, setAttachments] = useState<string[]>([]);
  const [mode, setMode] = useState("full");
  const [selected, setSelected] = useState("");
  const [review, setReview] = useState<Review | null>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [severity, setSeverity] = useState("");
  const [role, setRole] = useState("");
  const [previous, setPrevious] = useState("");
  const [compare, setCompare] = useState<Comparison | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [confirmed, setConfirmed] = useState(false);
  const [reload, setReload] = useState(0);
  // Запросы продолжаются и после закрытия карточки. При новом открытии восстанавливаем статус из БД.
  useEffect(() => {
    let alive = true;
    const load = (background = false) => (background ? api.bg<Data>(url) : api.get<Data>(url)).then((value) => {
      if (!alive) return;
      setData(value);
      setFile((old) => value.files.some((f) => f.id === old) ? old : [...value.files].sort((a, b) => (b.uploaded_at || "").localeCompare(a.uploaded_at || "")).find((f) => f.kind === "draft" || f.kind === "for_signing")?.id || value.files[value.files.length - 1]?.id || "");
      setSelected((old) => value.reviews.some((r) => r.id === old) ? old : value.reviews[0]?.id || "");
    }).catch((e) => { if (alive) setError(explanation(e)); });
    void load();
    const timer = window.setInterval(() => { void load(true); }, 6000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [url, reload]);
  const selectedStatus = data?.reviews.find((r) => r.id === selected)?.status;
  const selectedProgress = JSON.stringify(data?.reviews.find((r) => r.id === selected)?.coverage || {});
  useEffect(() => {
    if (!selected) return;
    let alive = true;
    api.bg<Review>(`${url}/${selected}`).then((r) => { if (alive) setReview(r); }).catch((e) => { if (alive) setError(explanation(e)); });
    return () => { alive = false; };
  }, [url, selected, selectedStatus, selectedProgress, reload]);
  useEffect(() => { setPrevious(""); setCompare(null); setEdits({}); setConfirmed(false); }, [selected]);
  useEffect(() => { setConsent(false); }, [file, attachments, mode, data?.provider, data?.model, data?.ocr_provider, data?.ocr_model, data?.limits.max_file_mb, data?.limits.max_pages, data?.limits.max_chars, data?.limits.max_ocr_pages]);
  const active = data?.reviews.some((r) => r.status === "running");
  const start = async () => {
    if (!data || !consent || !file || active || busy) return;
    setBusy(true); setError("");
    try {
      const row = await api.post<Review>(url, { file_id: file, attachment_ids: attachments.filter((item) => item !== file && data.files.some((f) => f.id === item)), mode, consent, provider: data.provider, model: data.model, ocr_provider: data.ocr_provider, ocr_model: data.ocr_model });
      setSelected(row.id); setReview(row); setConsent(false); setReload((n) => n + 1);
    } catch (e) { setError(explanation(e)); }
    finally { setBusy(false); }
  };
  const resume = async (item: Review) => {
    if (!data || active || busy) return;
    if (!await askConfirm("Продолжить проверку этих же файлов? Необработанные страницы и фрагменты будут переданы настроенным сервисам ИИ. Сохранённое OCR используется повторно; если извлечённый текст совпадает, подтверждённые фрагменты пропускаются.", { ok: "Продолжить" })) return;
    setBusy(true); setError("");
    try {
      const row = await api.post<Review>(`${url}/${item.id}/resume`, { consent: true, provider: data.provider, model: data.model, ocr_provider: data.ocr_provider, ocr_model: data.ocr_model });
      setSelected(row.id); setReview(row); setReload((n) => n + 1);
    } catch (e) { setError(explanation(e)); }
    finally { setBusy(false); }
  };
  if (!data) return <div className="cr-review">{error ? <div role="alert" className="alert error">{error} <button className="btn ghost" onClick={() => setReload((n) => n + 1)}>Повторить</button></div> : <div role="status">Загрузка анализа рисков…</div>}</div>;
  const r = review?.id === selected ? review : null;
  const findings = r?.result?.findings || [];
  const visible = findings.filter((f) => (!severity || f.severity === severity) && (!role || f.role === role));
  const latest = [...data.files].sort((a, b) => (b.uploaded_at || "").localeCompare(a.uploaded_at || "")).find((f) => f.kind === "draft" || f.kind === "for_signing");
  const updateEdit = (key: string, value: string) => { setEdits((old) => ({ ...old, [key]: value })); setConfirmed(false); };
  return <section className="cr-review" aria-label="Анализ рисков договора">
    <div className="cr-entry"><div><h3>Глубокий анализ рисков</h3><div className="muted">Внутреннее заключение по договору и выбранным приложениям. Не заменяет согласование юристом.</div></div></div>
    {error && <div className="alert error" role="alert">{error} <button className="btn ghost" onClick={() => { setError(""); setReload((n) => n + 1); }}>Обновить</button></div>}
    {!data.files.length ? <div className="alert info">Загрузите проект договора в DOCX, PDF или скан. <button className="btn ghost" onClick={onFiles}>Перейти к документам</button></div> :
      <div className="cr-panel">
        <label className="cr-field">Версия документа<select value={file} onChange={(e) => { setFile(e.target.value); setAttachments([]); }} disabled={busy || active}>{data.files.map((f) => <option key={f.id} value={f.id}>{sourceName(f)}</option>)}</select></label>
        {data.files.length > 1 && <fieldset className="cr-attachments"><legend>Дополнительные документы и приложения</legend>
          <small className="muted">Выберите только относящиеся к этой редакции файлы. Другие версии не добавляются автоматически.</small>
          {data.files.filter((f) => f.id !== file).map((f) => <label key={f.id} className="cr-check"><input type="checkbox" checked={attachments.includes(f.id)} disabled={busy || active || (attachments.length >= 50 && !attachments.includes(f.id))} onChange={(e) => setAttachments((old) => e.target.checked ? [...old, f.id] : old.filter((x) => x !== f.id))} />{sourceName(f)}</label>)}
        </fieldset>}
        <label className="cr-field">Режим проверки<select value={mode} onChange={(e) => setMode(e.target.value)} disabled={busy || active}>
          <option value="quick">Быстрая — существенные риски, без сводной проверки</option>
          <option value="full">Комплексная — все фрагменты и сводная проверка</option>
          <option value="deep">Углублённая — дополнительная перекрёстная проверка</option>
        </select></label>
        {!data.available ? <div className="alert warn">{data.availability_reason || "ИИ недоступен. Проверьте маршрут «Оценка рисков договора», разрешение юридического блока и лимиты."}</div> :
          <>
            <div className="muted">Модель анализа: {data.provider} / {data.model}. OCR: {data.ocr_provider ? `${data.ocr_provider} / ${data.ocr_model}` : "не настроено; сканы могут быть недоступны"}. </div>
            <div className="cr-limit-grid" aria-label="Лимиты для каждого документа">
              <div><small>Размер файла, МБ</small><b>{limitText(data.limits.max_file_mb)}</b></div>
              <div><small>Страниц</small><b>{limitText(data.limits.max_pages)}</b></div>
              <div><small>Символов</small><b>{limitText(data.limits.max_chars)}</b></div>
              <div><small>Страниц OCR</small><b>{limitText(data.limits.max_ocr_pages)}</b></div>
            </div><div className="muted">Лимиты анализа на документ. Бюджет ИИ и суточный лимит действуют отдельно.</div>
            <label className="cr-check"><input type="checkbox" checked={consent} disabled={busy || active} onChange={(e) => setConsent(e.target.checked)} />Разрешаю передачу текста всех выбранных документов и, при необходимости, страниц сканов указанным сервисам ИИ по действующим настройкам конфиденциальности.</label>
            <button className="btn" disabled={!consent || !file || busy || active} onClick={() => void start()}>{active || busy ? "Анализ выполняется…" : "Запустить проверку"}</button>
          </>}
      </div>}
    {data.reviews.length > 0 && <div className="cr-panel">
      <label className="cr-field">История заключений<select value={selected} onChange={(e) => setSelected(e.target.value)}>{data.reviews.map((x) => <option key={x.id} value={x.id}>{new Date(x.created_at).toLocaleString("ru-RU")} · {sourceName(x.source)} · {states[x.status] || x.status}</option>)}</select></label>
      {r && <>
        <div className="cr-heading"><b>{states[r.status] || r.status}</b><span className="muted">{modeNames[r.source.mode || "full"]} · {sourceName(r.source)}</span></div>
        <div className="muted">Модель: {r.source.provider} / {r.source.model}. SHA-256: <code className="cr-hash">{r.source.sha256}</code></div>
        {(r.source.documents?.length || 0) > 1 && <details><summary>Исходные документы ({r.source.documents?.length})</summary><ul>{r.source.documents?.map((s) => <li key={s.id}>{sourceName(s)} · <code className="cr-hash">{s.sha256}</code></li>)}</ul></details>}
        {((r.source.documents || [r.source]).some((s) => !data.files.some((f) => f.id === s.id)) || (latest && latest.id !== r.source.id)) && <div className="alert warn">Заключение относится к другой или удалённой версии файла. Не переносите выводы автоматически на новый проект.</div>}
        {r.status === "running" && <div role="status" className="alert info">{r.coverage.stage === "extraction" ? "Извлечение текста и OCR" : r.coverage.stage === "synthesis" ? "Сводная межраздельная проверка" : "Анализ фрагментов"}. Можно закрыть карточку и вернуться позже.</div>}
        {r.status === "interrupted" && <div className="alert warn">Обработка прервана. Подтверждённые фрагменты сохранены, если они уже были обработаны.</div>}
        {r.coverage.blocked_reason && r.status !== "running" && <div className="alert warn" role="status"><b>Причина приостановки{r.coverage.blocked_fragment ? ` · фрагмент ${r.coverage.blocked_fragment}` : ""}</b><div>{r.coverage.blocked_reason}</div><div>Подтверждённые результаты сохранены; после устранения причины продолжите эту же проверку.</div></div>}
        {r.status === "partial" && !r.coverage.blocked_reason && <div className="alert warn">Заключение неполное. Проверьте ограничения извлечения и неподтверждённые фрагменты; не используйте его как итоговое согласование.</div>}
        {r.can_resume && <button className="btn ghost" disabled={active || busy || !data.available} onClick={() => void resume(r)}>Продолжить проверку</button>}
        {r.coverage.source_chars != null && <div className="cr-coverage">
          <div className="cr-heading"><b>Полнота обработки</b><span className="badge">{r.coverage.extraction_complete === false ? "Извлечение неполное" : r.coverage.extraction_complete ? "Текст извлечён" : "Прежний формат отчёта"}</span></div>
          <div className="cr-limit-grid">
            <div><small>Документов с текстом</small><b>{r.coverage.read_documents ?? "—"} / {r.coverage.documents ?? "—"}</b></div>
            <div><small>Страниц с текстом</small><b>{r.coverage.pages ? `${r.coverage.read_pages ?? 0} / ${r.coverage.pages}` : "Не определяется"}</b></div>
            <div><small>Фрагментов проверено</small><b>{r.coverage.checked_chunks ?? 0} / {r.coverage.chunks ?? "—"}</b></div>
            <div><small>OCR: распознано / обработано</small><b>{r.coverage.ocr_success ?? "—"} / {r.coverage.ocr_pages ?? 0}</b></div>
          </div>
          {!!r.coverage.chunks && <progress aria-label="Подтверждённые фрагменты" max={r.coverage.chunks} value={r.coverage.checked_chunks ?? 0}/>}
          {r.coverage.failed_chunks != null && <small className="muted">Требуют повтора: {r.coverage.failed_chunks} · ожидают обработки: {r.coverage.pending_chunks ?? "—"}{r.status === "running" && r.coverage.current_fragment ? ` · текущий фрагмент: ${r.coverage.current_fragment}` : ""}</small>}
          {r.coverage.planned_calls != null && <small className="muted">Базовый объём проверки: {r.coverage.planned_calls.toLocaleString("ru-RU")} обращений к ИИ без учёта повторов, дробления и OCR. Расход зависит от модели и фактических ответов; квоты шлюза действуют.</small>}
          <small className="muted">Символов подготовлено для анализа: {r.coverage.selected_chars?.toLocaleString("ru-RU")} из {r.coverage.source_chars?.toLocaleString("ru-RU")}{r.coverage.source_chars_known === false ? " извлечённых (общий объём неизвестен)" : ""}. {r.coverage.synthesis_complete ? "Сводная проверка завершена." : ""}</small>
          {!!r.coverage.files?.length && <details><summary>Полнота по документам</summary><ul>{r.coverage.files.map((f) => <li key={f.id}>{f.name}: {f.pages ? `страниц с текстом ${f.read_pages ?? 0}/${f.pages}; ` : ""}{f.selected_chars ?? 0} символов; {f.extraction_complete ? "извлечение завершено" : "извлечение неполное"}</li>)}</ul></details>}
        </div>}
        {!!r.result?.warnings?.length && <div className="alert warn"><b>Ограничения проверки</b><ul>{r.result.warnings.map((w) => <li key={w}>{w}</li>)}</ul></div>}
        {finished(r) && <>
          <button className="btn ghost" onClick={() => api.download(`${url}/${r.id}/report`, "internal-risk-report.docx").catch((e) => setError(explanation(e)))}>Скачать внутреннее заключение DOCX</button>
          <div className="cr-metrics">{Object.entries(levels).map(([k, label]) => <button key={k} className={`cr-metric ${severity === k ? "cr-active" : ""}`} onClick={() => setSeverity(severity === k ? "" : k)} aria-pressed={severity === k}><span>{label}</span><b>{findings.filter((f) => f.severity === k).length}</b></button>)}</div>
          <div className="alert info">Цитата считается подтверждённой только относительно извлечённого текста. Неподтверждённые пункты — вопросы для проверки. Даже отсутствие найденных рисков не означает безопасность договора.</div>
          {!!r.result?.summaries?.length && <details><summary>Выводы по фрагментам и вопросы ЗГД</summary><ul>{r.result.summaries.map((s, i) => <li key={i}>{s}</li>)}</ul></details>}
          <div className="cr-filters"><label className="cr-field">Служба<select value={role} onChange={(e) => setRole(e.target.value)}><option value="">Все службы</option>{Object.entries(data.roles).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label><label className="cr-field">Серьёзность<select value={severity} onChange={(e) => setSeverity(e.target.value)}><option value="">Все уровни</option>{Object.entries(levels).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label></div>
          {!visible.length && <div className="muted">Нет выводов по выбранным фильтрам.</div>}
          {visible.map((f) => <article key={f.key} className="cr-finding">
            <div className="cr-heading"><span className={`badge ${f.severity === "critical" || f.severity === "high" ? "bad" : f.severity === "medium" ? "warn" : ""}`}>{levels[f.severity]}</span><span className="muted">{data.roles[f.role]?.split(":")[0]} · {f.section ? `фрагмент ${f.section}` : "сводная проверка"}</span><span className={`badge ${f.verified ? "ok" : "warn"}`}>{f.verified ? "Цитата найдена" : "Требует проверки"}</span></div>
            <h4>{f.title}</h4>
            {f.file_name && <div className="muted">Документ: {f.file_name}</div>}
            {f.clause && <div className="muted">Место по оценке ИИ: {f.clause}</div>}
            {f.quote && <blockquote>{f.quote}</blockquote>}
            <div><b>Последствия для компании</b><p>{f.impact}</p></div>
            <div><b>Действие · {data.roles[f.role]?.split(":")[0]}</b><p>{f.action}</p></div>
            <div><b>Предлагаемая редакция</b><p>{f.proposal}</p></div>
            {f.verified && <label className="cr-check"><input type="checkbox" checked={Object.prototype.hasOwnProperty.call(edits, f.key)} onChange={(e) => { if (e.target.checked) updateEdit(f.key, f.proposal); else { setEdits((old) => Object.fromEntries(Object.entries(old).filter(([k]) => k !== f.key))); setConfirmed(false); } }} />Включить в проект протокола разногласий</label>}
            {Object.prototype.hasOwnProperty.call(edits, f.key) && <label className="cr-field">Редакция для контрагента (проверьте и исправьте)<textarea rows={3} value={edits[f.key]} onChange={(e) => updateEdit(f.key, e.target.value)} /></label>}
          </article>)}
          {!!Object.keys(edits).length && <div className="cr-panel"><b>Проект протокола разногласий · {Object.keys(edits).length} пунктов</b><label className="cr-check"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />Проверил цитаты и редакции; они не содержат внутренних оценок, стратегии или конфиденциальных сведений.</label><button className="btn ghost" disabled={!confirmed || Object.values(edits).some((t) => !t.trim() || t.length > 4000)} onClick={() => api.download(`${url}/${r.id}/protocol`, "protocol-draft.docx", { edits, confirmed }).catch((e) => setError(explanation(e)))}>Скачать черновик DOCX</button></div>}
          {data.reviews.some((x) => x.id !== r.id && finished(x)) && <div className="cr-panel"><b>Сравнение заключений</b><label className="cr-field">Предыдущая проверка<select value={previous} onChange={(e) => { setPrevious(e.target.value); setCompare(null); }}><option value="">Выберите заключение</option>{data.reviews.filter((x) => x.id !== r.id && finished(x)).map((x) => <option key={x.id} value={x.id}>{sourceName(x.source)} · {new Date(x.created_at).toLocaleString("ru-RU")}</option>)}</select></label><button className="btn ghost" disabled={!previous} onClick={() => api.get<Comparison>(`${url}/${r.id}/compare?previous=${encodeURIComponent(previous)}`).then(setCompare).catch((e) => setError(explanation(e)))}>Сравнить</button>
            {compare && <><div className="alert info">Сопоставление по цитате и службе приблизительное. «Не повторились» не означает устранение риска.{!compare.comparable && " Одна из проверок неполна."}</div>{([["Новые", compare.new], ["Повторились", compare.repeated], ["Не повторились", compare.not_repeated]] as [string, Finding[]][]).map(([label, fs]) => <div key={label}><b>{label}: {fs.length}</b><ul>{fs.map((f) => <li key={f.key}>{levels[f.severity]} · {f.title}</li>)}</ul></div>)}</>}
          </div>}
        </>}
      </>}
    </div>}
  </section>;
}
