import { useState } from "react";
import { api } from "../../api";

/** D-260: подсказка ИИ по машине или гарантийному случаю. Только черновик: в CRM ничего не записывается. */
type AiResult = { summary: string; risks?: string[]; next_steps?: string[]; gaps?: string[]; missing?: string[]; claim_text?: string; model?: string };

function List({ title, items }: { title: string; items?: string[] }) {
  if (!items || items.length === 0) return null;
  return <div className="ai-block"><h3>{title}</h3><ul>{items.map((x, i) => <li key={i}>{x}</li>)}</ul></div>;
}

export default function AiPanel({ url, label, claim = false }: { url: string; label: string; claim?: boolean }) {
  const [r, setR] = useState<AiResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [text, setText] = useState("");
  const [copied, setCopied] = useState(false);
  const run = async () => {
    setBusy(true); setErr(""); setCopied(false);
    try { const x = await api.post<AiResult>(url); setR(x); setText(x.claim_text || ""); }
    catch (e) { setErr(String((e as Error).message || e)); }
    finally { setBusy(false); }
  };
  const copy = async () => { try { await navigator.clipboard.writeText(text); setCopied(true); } catch { setCopied(false); } };
  if (!r) return (
    <div className="ai-start">
      <button className="btn ghost" disabled={busy} onClick={run}>{busy ? "ИИ читает историю…" : label}</button>
      {err && <span className="alert error" role="alert">{err}</span>}
    </div>);
  return (
    <section className="card ai-panel" aria-label="Подсказка ИИ">
      <div className="ai-head"><h2>Подсказка ИИ</h2>
        <span className="muted">Черновик по данным CRM — проверьте. Ничего не записано.{r.model && ` Модель: ${r.model}.`}</span></div>
      {r.summary && <p>{r.summary}</p>}
      <div className="ai-cols">
        <List title="Требует внимания" items={r.risks} />
        <List title="Что сделать" items={r.next_steps} />
        <List title={claim ? "Не хватает для претензии" : "Не хватает данных"} items={claim ? r.missing : r.gaps} />
      </div>
      {claim && <label className="ai-claim">Черновик претензии заводу — можно поправить и скопировать
        <textarea rows={12} value={text} onChange={(e) => { setText(e.target.value); setCopied(false); }} /></label>}
      <div className="row">
        {claim && <button className="btn primary" disabled={!text} onClick={copy}>{copied ? "Скопировано" : "Скопировать текст"}</button>}
        <button className="btn ghost" disabled={busy} onClick={run}>{busy ? "ИИ читает историю…" : "Спросить заново"}</button>
        <button className="btn ghost" onClick={() => setR(null)}>Скрыть</button>
        {err && <span className="alert error" role="alert">{err}</span>}
      </div>
    </section>);
}
