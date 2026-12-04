import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, fmtDate } from "../api";
import { askPrompt } from "../components/Dialogs";
import { Crumbs } from "../components/Levels";
import AiPanel from "../components/fleet/AiPanel";
import { ErrorState, Loading } from "../components/States";

/** D-258: гарантийный случай — маршрут из 8 шагов (предложение «Парк техники» v1, раздел 5): клиент сообщил → диагностика → претензия заводу →
 *  рассмотрение заводом → решение → устранение → результат клиенту → закрыт. Переписка — тремя ветками (клиент / завод / внутренние),
 *  у письма — от кого, кому, копия, тема; затраты — с плательщиком; закрытие — только с итогом и основанием. */
type Msg = { id: string; on: string; kind: string; party: string; party_title: string; direction: string; sender: string; to_addr: string; cc_addr: string;
  subject: string; title: string; text: string; files: { i: number; name: string }[]; author: string; voided: boolean; void_reason: string };
type Cost = { id: string; kind: string; kind_title: string; payer: string; payer_title: string; amount: number; currency: string; note: string; removed?: boolean; removed_reason?: string };
type Case = { id: string; number: string; machine_id: string; machine: string; serial: string; client_name: string; site_name: string; machine_factory_id: string | null;
  contact_name: string; contact_phone: string; found_on: string | null; reported_on: string | null; hours: number | null; conditions: string; component: string;
  symptom: string; fault_code: string; cause: string; stage: string; stage_title: string; stage_index: number; decision: string; decision_title: string;
  decision_note: string; remedy: string; remedy_note: string; factory_ref: string; responsible_id: string | null; responsible_name: string;
  days_open: number | null; factory_waiting_days: number | null; closed_at: string | null; close_reason: string; outcome: string; client_act: boolean;
  costs: Cost[]; costs_total: Record<string, Record<string, number>>; claims: { id: string; number: string; factory: string; status: string; sent_at: string | null; answer_due: string | null; answer: string }[];
  orders: { id: string; number: string; status: string }[]; requests: { id: string; number: string; status: string }[];
  link_candidates: Record<string, { id: string; number: string }[]>; messages: Msg[]; can_edit: boolean;
  dicts: { stages: [string, string][]; decisions: Record<string, string>; remedies: Record<string, string>; payers: Record<string, string>; cost_kinds: Record<string, string> } };
type Meta = { users: { id: string; name: string }[] };
const today = () => new Date().toISOString().slice(0, 10);
const FIELDS = ["contact_name", "contact_phone", "found_on", "hours", "conditions", "component", "symptom", "fault_code", "cause", "decision", "decision_note",
  "remedy", "remedy_note", "factory_ref", "responsible_id"] as const;

export default function WarrantyCasePage() {
  const { id = "", cid = "" } = useParams();
  const nav = useNavigate();
  const [c, setC] = useState<Case | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [f, setF] = useState<Record<string, string>>({});
  const [dirty, setDirty] = useState(false);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [branch, setBranch] = useState("");
  const [m, setM] = useState({ party: "client", direction: "in", sender: "", to_addr: "", cc_addr: "", subject: "", text: "", on: today() });
  const [files, setFiles] = useState<File[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const [cost, setCost] = useState({ kind: "parts", payer: "factory", amount: "", currency: "RUB", note: "" });
  const [close, setClose] = useState({ open: false, outcome: "", close_reason: "", client_act: false });
  const load = () => api.get<Case>(`/api/fleet/cases/${cid}`).then((x) => {
    setC(x); setErr(""); setDirty(false);
    setF(Object.fromEntries(FIELDS.map((k) => [k, x[k] == null ? "" : String(x[k])])));
  }).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); api.get<Meta>("/api/fleet/meta").then(setMeta).catch(() => setMeta(null)); }, [cid]);
  if (!c) return err ? <ErrorState hint={err} onRetry={load} /> : <Loading text="Открываем гарантийный случай…" />;
  const ed = c.can_edit && !c.closed_at;
  const set = (k: string, v: string) => { setF({ ...f, [k]: v }); setDirty(true); };
  const run = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); setMsg(ok); load(); } catch (e) { setMsg((e as Error).message); } };

  async function save() {
    const body: Record<string, unknown> = {};
    FIELDS.forEach((k) => { body[k] = k === "hours" ? (f[k].trim() ? Number(f[k].replace(",", ".")) : null) : k === "found_on" || k === "responsible_id" ? (f[k] || null) : f[k]; });
    await run(() => api.put(`/api/fleet/cases/${cid}`, body), "Сохранено");
  }
  async function stage(s: string) {
    const comment = await askPrompt(`Перевести случай на этап «${c!.dicts.stages.find(([k]) => k === s)?.[1]}»? Комментарий (необязательно):`, "");
    if (comment === null) return;
    await run(() => api.post(`/api/fleet/cases/${cid}/stage`, { stage: s, comment }), "Этап изменён");
  }
  async function send() {
    const extra: Record<string, string> = { on: m.on, kind: "letter", party: m.party, case_id: cid, direction: m.party === "internal" ? "" : m.direction,
      sender: m.sender, to_addr: m.to_addr, cc_addr: m.cc_addr, subject: m.subject, text: m.text };
    await run(async () => { await api.uploadMany(`/api/fleet/machines/${id}/events`, files, extra); setM({ ...m, sender: "", to_addr: "", cc_addr: "", subject: "", text: "" }); setFiles([]); if (fileRef.current) fileRef.current.value = ""; },
      m.party === "internal" ? "Внутренний комментарий добавлен" : "Письмо добавлено в переписку");
  }
  const total = Object.entries(c.costs_total).flatMap(([p, cur]) => Object.entries(cur).map(([k, v]) => `${c.dicts.payers[p]}: ${v.toLocaleString("ru-RU")} ${k}`));
  const shown = c.messages.filter((x) => !branch || x.party === branch);
  const input = (k: string, label: string, type = "text", wide = false) => (
    <label className={wide ? "mf-wide" : undefined}>{label}<input type={type} value={f[k] || ""} disabled={!ed} onChange={(e) => set(k, e.target.value)} /></label>);
  const area = (k: string, label: string) => <label className="mf-comment">{label}<textarea rows={2} value={f[k] || ""} disabled={!ed} onChange={(e) => set(k, e.target.value)} /></label>;

  return (
    <>
      <Crumbs items={[{ label: "Парк", to: "/fleet" }, { label: `${c.machine}${c.serial ? ` № ${c.serial}` : ""}`, to: `/fleet/${c.machine_id}?tab=warranty` }, { label: c.number }]} />
      <header className={"mp-head " + (c.closed_at ? "green" : "red")}>
        <div className="mp-title">
          <div><h1>Гарантийный случай {c.number}</h1>
            <div className="mp-sub"><Link to={`/fleet/${c.machine_id}?tab=warranty`}>{c.machine}{c.serial && ` № ${c.serial}`}</Link> · {c.client_name}{c.site_name && ` · ${c.site_name}`}</div>
            <div className="mp-meta">
              <span>Узел: <b>{c.component || "—"}</b></span>
              <span>Решение: <b>{c.decision_title || "не принято"}</b></span>
              <span>Ответственный: <b>{c.responsible_name || "—"}</b></span>
              {c.days_open != null && <span>Открыт <b>{c.days_open} дн.</b></span>}
              {c.factory_waiting_days != null && <span className="mp-unc">ждём завод {c.factory_waiting_days} дн.</span>}
            </div>
          </div>
          {c.can_edit && <div className="mp-acts">
            {c.closed_at ? <button className="btn ghost" onClick={async () => { const r = await askPrompt("Почему случай открывается снова?", ""); if (r) run(() => api.post(`/api/fleet/cases/${cid}/reopen`, { reason: r }), "Случай открыт снова"); }}>Открыть снова</button>
              : <button className="btn primary" onClick={() => setClose({ ...close, open: true })}>Закрыть случай</button>}
          </div>}
        </div>
        <ol className="wc-steps" aria-label="Маршрут гарантийного случая">
          {c.dicts.stages.map(([k, t], i) => (
            <li key={k} className={i < c.stage_index ? "done" : i === c.stage_index ? "cur" : ""}>
              {ed && k !== "closed" && k !== c.stage ? <button type="button" onClick={() => stage(k)} title="Перевести на этот этап">{i + 1}. {t}</button> : <span>{i + 1}. {t}</span>}
            </li>))}
        </ol>
      </header>
      {msg && <div className="alert info" role="status">{msg}</div>}
      {c.can_edit && <AiPanel url={`/api/fleet/cases/${c.id}/ai-draft`} label="Сводка и черновик претензии (ИИ)" claim />}

      {close.open && !c.closed_at && (
        <div className="card">
          <h2>Закрытие случая</h2>
          <label className="mf-comment">Итог<textarea rows={2} value={close.outcome} onChange={(e) => setClose({ ...close, outcome: e.target.value })} placeholder="что сделано, чем закончилось" /></label>
          <label className="mf-comment">Основание<input value={close.close_reason} onChange={(e) => setClose({ ...close, close_reason: e.target.value })} placeholder="акт клиента, письмо завода, решение" /></label>
          <label className="mf-same"><input type="checkbox" checked={close.client_act} onChange={(e) => setClose({ ...close, client_act: e.target.checked })} /> Акт / подтверждение клиента получено</label>
          <div className="row mf-acts"><button className="btn primary" onClick={() => run(() => api.post(`/api/fleet/cases/${cid}/close`, close), "Случай закрыт").then(() => setClose({ ...close, open: false }))}>Закрыть</button>
            <button className="btn ghost" onClick={() => setClose({ ...close, open: false })}>Отмена</button></div>
        </div>)}
      {c.closed_at && <div className="alert ok">Закрыт {fmtDate(c.closed_at)}: {c.outcome} · основание: {c.close_reason}{c.client_act && " · акт клиента получен"}</div>}

      <div className="wc-grid">
        <section className="card">
          <h3>Неисправность и диагностика</h3>
          <div className="mf-grid">
            {input("found_on", "Обнаружена", "date")}{input("hours", "Моточасы")}{input("component", "Узел / компонент")}{input("fault_code", "Код неисправности")}
            {input("contact_name", "Заявитель у клиента")}{input("contact_phone", "Телефон")}
          </div>
          {area("symptom", "Симптом")}{area("conditions", "Условия эксплуатации")}{area("cause", "Диагностика / предварительная причина")}
          <h3 className="mp-h3">Решение и устранение</h3>
          <div className="mf-grid">
            <label>Решение<select value={f.decision || ""} disabled={!ed} onChange={(e) => set("decision", e.target.value)}><option value="">— не принято —</option>
              {Object.entries(c.dicts.decisions).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
            <label>Способ устранения<select value={f.remedy || ""} disabled={!ed} onChange={(e) => set("remedy", e.target.value)}><option value="">—</option>
              {Object.entries(c.dicts.remedies).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
            {input("factory_ref", "№ претензии у завода")}
            <label>Ответственный<select value={f.responsible_id || ""} disabled={!ed} onChange={(e) => set("responsible_id", e.target.value)}><option value="">—</option>
              {(meta?.users || []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></label>
          </div>
          {area("decision_note", "Комментарий к решению")}{area("remedy_note", "План устранения")}
          {ed && <div className="row mf-acts"><button className="btn primary" disabled={!dirty} onClick={save}>Сохранить</button>{dirty && <span className="mp-unc">есть несохранённые изменения</span>}</div>}
        </section>

        <section className="card">
          <h3>Претензия заводу, наряды, обращения</h3>
          {c.claims.map((x) => <div key={x.id} className="mp-kv"><span>Претензия {x.number}</span><b><Link to="/supply?tab=claims">{x.factory} · {x.status}</Link>
            {x.answer_due && <span className="muted"> · ответ до {fmtDate(x.answer_due)}</span>}{x.answer && <div className="muted">{x.answer}</div>}</b></div>)}
          {c.orders.map((x) => <div key={x.id} className="mp-kv"><span>Наряд {x.number}</span><b><Link to="/service">{x.status}</Link></b></div>)}
          {c.requests.map((x) => <div key={x.id} className="mp-kv"><span>Обращение {x.number}</span><b>{x.status}</b></div>)}
          {!c.claims.length && !c.orders.length && !c.requests.length && <div className="fl-empty">Документов пока нет.</div>}
          {ed && <div className="row mf-acts">
            <button className="btn" onClick={() => run(async () => { const r = await api.post<{ number: string }>(`/api/fleet/cases/${cid}/factory-claim`, {}); setMsg(`Создана претензия ${r.number} — допишите детали в «Снабжении → Гарантия»`); }, "Претензия заводу создана")}
              disabled={!c.machine_factory_id} title={c.machine_factory_id ? "Черновик претензии с узлом, описанием и моточасами" : "Укажите завод в паспорте машины"}>Претензия заводу</button>
            {(["order", "request", "claim"] as const).map((k) => c.link_candidates[k]?.length > 0 && (
              <select key={k} value="" onChange={(e) => e.target.value && run(() => api.post(`/api/fleet/cases/${cid}/link`, { kind: k, id: e.target.value }), "Документ привязан")}
                aria-label="Привязать документ"><option value="">привязать {k === "order" ? "наряд" : k === "request" ? "обращение" : "претензию"}…</option>
                {c.link_candidates[k].map((x) => <option key={x.id} value={x.id}>{x.number}</option>)}</select>))}
          </div>}

          <h3 className="mp-h3">Затраты и плательщик</h3>
          {c.costs.length === 0 ? <div className="fl-empty">Затрат нет.</div> : (
            <table className="wc-costs"><tbody>{c.costs.map((x) => (
              <tr key={x.id} className={x.removed ? "removed" : ""}><td>{x.kind_title}</td><td>{x.payer_title}</td><td className="num">{x.amount.toLocaleString("ru-RU")} {x.currency}</td>
                <td>{x.note}{x.removed && <span className="mp-void"> снято: {x.removed_reason}</span>}</td>
                <td>{ed && !x.removed && <button type="button" className="linkbtn" onClick={async () => { const r = await askPrompt("Почему строка снимается?", ""); if (r) run(() => api.post(`/api/fleet/cases/${cid}/costs/${x.id}/remove`, { reason: r }), "Строка снята"); }}>снять</button>}</td></tr>))}</tbody></table>)}
          {total.length > 0 && <div className="wc-total">Итого: {total.join(" · ")}</div>}
          {ed && <div className="row mf-acts wc-costform">
            <select value={cost.kind} onChange={(e) => setCost({ ...cost, kind: e.target.value })} aria-label="Вид затрат">{Object.entries(c.dicts.cost_kinds).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
            <select value={cost.payer} onChange={(e) => setCost({ ...cost, payer: e.target.value })} aria-label="Плательщик">{Object.entries(c.dicts.payers).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
            <input inputMode="decimal" placeholder="сумма" value={cost.amount} onChange={(e) => setCost({ ...cost, amount: e.target.value })} aria-label="Сумма" />
            <select value={cost.currency} onChange={(e) => setCost({ ...cost, currency: e.target.value })} aria-label="Валюта">{["RUB", "USD", "EUR", "CNY"].map((x) => <option key={x}>{x}</option>)}</select>
            <input placeholder="комментарий" value={cost.note} onChange={(e) => setCost({ ...cost, note: e.target.value })} aria-label="Комментарий" />
            <button className="btn ghost" disabled={!cost.amount.trim()} onClick={() => run(async () => { await api.post(`/api/fleet/cases/${cid}/costs`, { ...cost, amount: Number(cost.amount.replace(",", ".")) }); setCost({ ...cost, amount: "", note: "" }); }, "Затраты добавлены")}>добавить</button>
          </div>}
        </section>
      </div>

      <section className="card wc-mail">
        <h3>Переписка по случаю</h3>
        <div className="row mp-filter">
          {([["", "Все"], ["client", "С клиентом"], ["factory", "С заводом"], ["internal", "Внутренние комментарии"]] as const).map(([k, t]) => (
            <button key={k} type="button" className={"chip" + (branch === k ? " on" : "")} onClick={() => setBranch(k)}>{t}</button>))}
        </div>
        {c.can_edit && (
          <div className="wc-compose">
            <div className="mf-grid">
              <label>Ветка<select value={m.party} onChange={(e) => setM({ ...m, party: e.target.value })}><option value="client">с клиентом</option><option value="factory">с заводом</option><option value="internal">внутренний комментарий</option></select></label>
              {m.party !== "internal" && <label>Письмо<select value={m.direction} onChange={(e) => setM({ ...m, direction: e.target.value })}><option value="in">входящее</option><option value="out">исходящее</option></select></label>}
              <label>Дата<input type="date" max={today()} value={m.on} onChange={(e) => setM({ ...m, on: e.target.value })} /></label>
              {m.party !== "internal" && <><label>От кого<input value={m.sender} onChange={(e) => setM({ ...m, sender: e.target.value })} /></label>
                <label>Кому<input value={m.to_addr} onChange={(e) => setM({ ...m, to_addr: e.target.value })} /></label>
                <label>Копия<input value={m.cc_addr} onChange={(e) => setM({ ...m, cc_addr: e.target.value })} /></label></>}
              <label className="mf-wide">Тема<input value={m.subject} onChange={(e) => setM({ ...m, subject: e.target.value })} /></label>
            </div>
            <label className="mf-comment">Текст<textarea rows={4} value={m.text} onChange={(e) => setM({ ...m, text: e.target.value })} placeholder="Вставьте текст письма или сообщения из мессенджера" /></label>
            <label className="mp-files">Вложения<input ref={fileRef} type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files || []))} /></label>
            {m.party === "internal" && <div className="mf-hint">Внутренний комментарий виден только сотрудникам и никуда не отправляется.</div>}
            <div className="mf-hint">Письма из CRM пока не отправляются — сюда вносится уже состоявшаяся переписка (почта CRM не подключена).</div>
            <div className="row mf-acts"><button className="btn primary" disabled={!(m.subject.trim() || m.text.trim() || files.length)} onClick={send}>Добавить в переписку</button></div>
          </div>)}
        {shown.length === 0 ? <div className="fl-empty">Переписки нет.</div> : (
          <ol className="wc-thread">{shown.map((x) => (
            <li key={x.id} className={"wc-m p-" + (x.party || "internal") + (x.direction ? " d-" + x.direction : "") + (x.voided ? " voided" : "")}>
              <div className="wc-mh"><b>{fmtDate(x.on)}</b> · {x.party_title || "внутри компании"}{x.direction && ` · ${x.direction === "in" ? "входящее" : "исходящее"}`}{x.author && <span className="muted"> · внёс {x.author}</span>}</div>
              {(x.sender || x.to_addr || x.cc_addr) && <div className="wc-addr">{x.sender && <>от: {x.sender} </>}{x.to_addr && <>кому: {x.to_addr} </>}{x.cc_addr && <>копия: {x.cc_addr}</>}</div>}
              <div className="mp-evt">{x.subject || x.title}</div>
              {x.text && <div className="mp-evx">{x.text}</div>}
              {x.files.length > 0 && <div className="mp-evf">{x.files.map((fl) => <a key={fl.i} href={`/api/fleet/events/${x.id}/files/${fl.i}`} target="_blank" rel="noreferrer">📎 {fl.name}</a>)}</div>}
              {x.voided && <div className="mp-void">Отменено: {x.void_reason}</div>}
            </li>))}</ol>)}
      </section>
      <div className="row mf-acts"><button className="btn ghost" onClick={() => nav(`/fleet/${c.machine_id}?tab=warranty`)}>← к машине</button></div>
    </>
  );
}
