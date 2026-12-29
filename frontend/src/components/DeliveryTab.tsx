import { useEffect, useState, type ChangeEvent, type ReactNode } from "react";
import { api, fmtDate } from "../api";
import DeliveryMail, { type MailList } from "./DeliveryMail";
import { askConfirm } from "./Dialogs";
import { Loading } from "./States";

// Вкладка «Поставка» (логистика, этапы 5а–5б): рейсы партий — состав машин, вехи с файлами, документы (проекты и сверка), места, счета.

type FileRow = { id: string; name: string; url: string; links: string[]; comment: string; generated: boolean; at: string };
type Milestone = { key: string; title: string; who: string; plan: string | null; forecast: string | null; fact: string | null; late: boolean;
  shift_days: number | null; linked: boolean; note: string; source: string; need: string; files: FileRow[] };
type Doc = { code: string; no: number; title: string; who: string; mode: "gen" | "check"; group: string; status: string; status_title: string;
  na_reason: string; number: string; date: string | null; comment: string; version: number; files: FileRow[]; action: string; todo: boolean };
type Machine = Record<string, string | number | boolean | string[] | null> & { position_id: string; unit_no: number; designation: string; machine_type: string;
  kit: string[]; from_acceptance: string[] };
type Place = Record<string, string | number | null> & { id: string };
type Invoice = { id: string; kind: string; vendor: string; number: string; issued: string | null; amount: number; currency: string; due: string | null;
  paid_on: string | null; comment: string; overdue?: boolean };
type Summary = { kind: string; title: string; currency: string; plan: number | null; invoiced: number; paid: number; other_currency: number };
type Unit = { position_id: string; unit_no: number; trip_id: string; serial: string; label: string; kit: string[] };
type Trip = { id: string; batch_id: string; trip_id: string; name: string; batch_name: string; label: string; multi: boolean; shipped: boolean;
  batch_trips: { id: string; name: string; units: number; shipped: boolean }[]; batch_machines: Unit[]; route: string; trip: Record<string, string | boolean>; milestones: Milestone[]; docs: Doc[]; machines: Machine[];
  places: Place[]; totals: { places: number; net_kg: number; gross_kg: number; volume_m3: number; incomplete: number };
  invoices: { invoices: Invoice[]; summary: Summary[]; kinds: Record<string, string> }; todo: number;
  next: { key: string; title: string; date: string | null; late: boolean } | null };
type Data = { trips: Trip[]; multi_batch: boolean; groups: { key: string; title: string }[]; statuses: Record<string, string>; can_edit: boolean; status: string };
type Panel = { kind: "gen" | "check" | "doc"; code: string } | null;

const TRIP_FIELDS: [string, string, string?][] = [["carrier", "Перевозчик"], ["carrier_address", "Адрес перевозчика"], ["forwarder", "Экспедитор"],
  ["broker", "Таможенный представитель"], ["customs_post", "Таможня назначения"], ["svh", "СВХ"], ["vehicle", "Тягач, госномер"], ["trailer", "Прицеп"],
  ["driver", "Водитель"], ["cmr_no", "CMR №"], ["cmr_date", "CMR, дата", "date"], ["invoice_no", "Инвойс №"], ["invoice_date", "Инвойс, дата", "date"],
  ["insurance_policy", "Полис страхования"], ["loading_window", "Окно погрузки"], ["unloading_window", "Окно выгрузки"], ["special", "Особые условия"]];
const MACHINE_COLS: [string, string][] = [["serial", "Заводской №"], ["dt_no", "ДТ машины"], ["engine_no", "№ двигателя"], ["engine_model", "Модель двигателя"], ["engine_type", "Тип двигателя"],
  ["power_kw", "Мощность, кВт"], ["manufactured", "Изготовлена"], ["util_list_code", "Строка перечня № 81"]];
const PLACE_COLS: [string, string, boolean?][] = [["marks", "Маркировка"], ["packaging", "Упаковка"], ["contents", "Содержимое"], ["length_m", "Д, м", true],
  ["width_m", "Ш, м", true], ["height_m", "В, м", true], ["net_kg", "Нетто, кг", true], ["gross_kg", "Брутто, кг", true]];
const DOT: Record<string, string> = { checked: "ok", draft: "info", sent: "info", received: "warn", mismatch: "bad", na: "off" };
const LANGS: Record<string, string> = { "": "только русский", en: "русский и английский", zh: "русский и китайский" };
const num = (v: number | null | undefined) => (v == null ? "—" : v.toLocaleString("ru-RU", { maximumFractionDigits: 2 }));
const short = (s: string | null) => (s ? fmtDate(s).slice(0, 5) : "");

function Attach({ label = "Приложить", onFiles }: { label?: string; onFiles: (fs: File[]) => void }) {
  const pick = (e: ChangeEvent<HTMLInputElement>) => { const fs = Array.from(e.target.files || []); e.target.value = ""; if (fs.length) onFiles(fs); };
  return <label className="dlv-link">{label}<input type="file" multiple hidden onChange={pick} /></label>;
}

function Files({ files, canEdit, onDelete }: { files: FileRow[]; canEdit: boolean; onDelete: (f: FileRow) => void }) {
  return (<ul className="dlv-files">{files.map((f) => (
    <li key={f.id}><a href={f.url} target="_blank" rel="noreferrer">{f.name}</a>{f.generated && <span className="muted"> · проект CRM</span>}
      {canEdit && <button className="dlv-x" title="Убрать из рейса" onClick={() => onDelete(f)}>×</button>}</li>))}</ul>);
}

export default function DeliveryTab({ dealId }: { dealId: string }) {
  const base = `/api/deals/${dealId}/delivery`;
  const [data, setData] = useState<Data | null>(null);
  const [cur, setCur] = useState("");
  const [sub, setSub] = useState<"ms" | "trip" | "inv">("ms");
  const [msg, setMsg] = useState("");
  const [panel, setPanel] = useState<Panel>(null);
  const [all, setAll] = useState(false);
  const [mail, setMail] = useState<MailList | null>(null);
  const [mailAt, setMailAt] = useState("");       // открытая панель сообщений: list | new | id сообщения-источника
  const fail = (e: unknown) => setMsg((e as Error).message);
  const load = () => api.get<Data>(base).then((d) => { setData(d); setCur((c) => c || d.trips[0]?.id || ""); }).catch(fail);
  useEffect(() => { load(); }, [dealId]);
  const canMail = !!data?.can_edit && data.trips.length > 0;
  useEffect(() => { setMail(null); setMailAt(""); if (canMail) api.get<MailList>(`${base}/mail`).then(setMail).catch(fail); }, [dealId, canMail]);
  if (!data) return <Loading card msg={msg} />;
  if (!data.trips.length) return <div className="card"><h2>Поставка</h2><p className="muted">Рейсов пока нет: партии формирует логист во вкладке «Логистика и таможня».</p></div>;
  const t = data.trips.find((b) => b.id === cur) || data.trips[0];
  const url = `${base}/${t.batch_id}/t/${t.trip_id}`;
  const apply = (b: Trip) => setData({ ...data, trips: data.trips.map((x) => (x.id === b.id ? b : x)) });
  const setTrips = (r: { trips: Trip[]; current?: string }, ok = "") => { setData({ ...data, trips: r.trips }); if (r.current) setCur(r.current);
    else if (!r.trips.some((x) => x.id === cur)) setCur(r.trips.find((x) => x.batch_id === t.batch_id)?.id || r.trips[0].id); setMsg(ok); };
  const runTrips = (p: Promise<{ trips: Trip[]; current?: string }>, ok = "") => p.then((r) => setTrips(r, ok)).catch(fail);
  const run = (p: Promise<Trip>, ok = "") => p.then((b) => { apply(b); setMsg(ok); }).catch(fail);
  const upload = (fs: File[], milestone: string, doc: string) =>
    run(api.uploadMany<Trip>(`${url}/files`, fs, { milestone, doc }), `Приложено файлов: ${fs.length}`);
  const delFile = async (f: FileRow) => { if (await askConfirm(`Убрать файл «${f.name}» из рейса? В хранилище и журнале он останется.`)) run(api.del<Trip>(`${url}/files/${f.id}`)); };
  const ed = data.can_edit;
  const openPanel = (p: Panel) => { setMailAt(""); setPanel(p); };

  return (
    <div className="card dlv">
      <div className="dlv-trips">
        {data.trips.map((b) => (
          <button key={b.id} className={`dlv-trip${b.id === t.id ? " on" : ""}`} onClick={() => { setCur(b.id); setPanel(null); }}>
            <b>{data.multi_batch ? `${b.batch_name} · ` : ""}{b.name}{b.next ? ` · ${b.next.title.toLowerCase()}` : " · закрыт"}</b>
            <span className="muted">{[b.machines.map((m) => m.serial).filter(Boolean).join(", ") || `${b.machines.length} маш.`, b.totals.places ? `${b.totals.places} мест` : "",
              b.totals.gross_kg ? `${num(b.totals.gross_kg)} кг` : "", b.todo ? `к действию: ${b.todo}` : ""].filter(Boolean).join(" · ")}</span>
          </button>))}
        <div className="seg dlv-sub">
          {([["ms", "Вехи и документы"], ["trip", "Рейс, машины и места"], ["inv", "Счета и платежи"]] as const).map(([k, l]) => (
            <button key={k} className={sub === k ? "on" : ""} onClick={() => setSub(k)}>{l}</button>))}
        </div>
      </div>
      {msg && <div className="alert info dlv-msg">{msg}<button className="dlv-x" onClick={() => setMsg("")}>×</button></div>}
      {sub === "ms" && (
        <div className="dlv-grid">
          <Milestones t={t} url={url} ed={ed} run={run} upload={upload} delFile={delFile} mail={mail?.open || 0} onMail={(at) => { setPanel(null); setMailAt(at); }} />
          <div className="dlv-docs">
            <div className="dlv-head">
              <h3>Документы рейса</h3>
              <div className="seg">{[["К действию", false], ["Все", true]].map(([l, v]) => (
                <button key={String(v)} className={all === v ? "on" : ""} onClick={() => setAll(v as boolean)}>{l as string}</button>))}</div>
            </div>
            {data.groups.map((g) => {
              const rows = t.docs.filter((d) => d.group === g.key && (all || d.todo));
              if (!rows.length) return null;
              return (<div key={g.key}><div className="dlv-group">{g.title}</div>
                {rows.map((d) => (
                  <div key={d.code} className="dlv-doc">
                    <div className="dlv-doc-t"><button className="dlv-name" onClick={() => openPanel({ kind: "doc", code: d.code })}>{d.title}</button>
                      <span className="muted">{d.who}{d.number ? ` · № ${d.number}` : ""}{d.files.length ? ` · файлов: ${d.files.length}` : ""}</span></div>
                    <span className={`dlv-st ${DOT[d.status] || ""}`} title={d.na_reason || d.comment}>{d.status_title}{d.version ? `, v${d.version}` : ""}</span>
                    {ed && ["generate", "regenerate"].includes(d.action) && <button className="btn ghost" onClick={() => openPanel({ kind: "gen", code: d.code })}>{d.action === "generate" ? "Сформировать" : "Обновить"}</button>}
                    {ed && d.action === "open" && <button className="btn ghost" onClick={() => openPanel({ kind: "doc", code: d.code })}>Открыть</button>}
                    {ed && d.action === "check" && <button className="btn ghost" onClick={() => openPanel({ kind: "check", code: d.code })}>Сверить</button>}
                    {ed && d.action === "attach" && <label className="btn ghost">Приложить<input type="file" multiple hidden onChange={(e) => {
                      const fs = Array.from(e.target.files || []); e.target.value = ""; if (fs.length) upload(fs, "", d.code); }} /></label>}
                    {(!ed || !d.action) && <span />}
                  </div>))}</div>);
            })}
            {!all && !t.docs.some((d) => d.todo) && <p className="muted">Все документы рейса в работе или сверены.</p>}
            <p className="muted dlv-note">CRM готовит проект документа из данных сделки и рейса. Подписанный оригинал хранится отдельно и при пересборке проекта не меняется.</p>
          </div>
        </div>)}
      {sub === "trip" && <TripData t={t} url={url} batchUrl={`${base}/${t.batch_id}`} ed={ed} run={run} runTrips={runTrips} />}
      {sub === "inv" && <Invoices t={t} url={url} ed={ed} run={run} />}
      {mailAt && mail && <DeliveryMail key={mailAt} base={base} at={mailAt} mail={mail} setMail={setMail} onClose={() => setMailAt("")}
        onTrips={(trips, ok) => setTrips({ trips: trips as Trip[] }, ok)} />}
      {panel && (() => {
        const d = t.docs.find((x) => x.code === panel.code);
        if (!d) return null;
        return (<div className="dlv-drawer" role="dialog" aria-label={d.title}>
          <div className="dlv-head"><h3>{d.title}</h3><button className="dlv-x" onClick={() => setPanel(null)} aria-label="Закрыть">×</button></div>
          <p className="muted">№ {d.no} реестра · {d.who} · {d.status_title}{d.na_reason ? ` (${d.na_reason})` : ""}</p>
          {panel.kind === "gen" && <GenPanel d={d} url={url} apply={apply} fail={fail} />}
          {panel.kind === "check" && <CheckPanel d={d} t={t} url={url} ed={ed} run={(p) => run(p, "Сверка сохранена").then(() => setPanel(null))} keep={run} fail={fail} />}
          {ed && panel.kind === "doc" && d.mode === "gen" && AI_MS[d.code] && <AiPanel d={d} t={t} url={url} keep={run} fail={fail} />}
          <DocMeta d={d} ed={ed} statuses={data.statuses} save={(b) => run(api.put<Trip>(`${url}/docs/${d.code}`, b), "Сохранено")}
            upload={(fs) => upload(fs, "", d.code)} delFile={delFile} />
          {ed && panel.kind === "doc" && d.mode === "gen" && <button className="btn" onClick={() => openPanel({ kind: "gen", code: d.code })}>Сформировать проект</button>}
          {ed && panel.kind === "doc" && d.mode === "check" && <button className="btn ghost" onClick={() => openPanel({ kind: "check", code: d.code })}>Сверить</button>}
        </div>);
      })()}
    </div>);
}

function Milestones({ t, url, ed, run, upload, delFile, mail, onMail }: { mail: number; onMail: (at: string) => void; t: Trip; url: string; ed: boolean; run: (p: Promise<Trip>, ok?: string) => Promise<void>;
  upload: (fs: File[], m: string, d: string) => void; delFile: (f: FileRow) => void }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [edit, setEdit] = useState<{ key: string; forecast: string; fact: string; note: string } | null>(null);
  const save = () => {
    if (!edit) return;
    const m = t.milestones.find((x) => x.key === edit.key)!;
    run(api.post<Trip>(`${url}/milestones/${edit.key}`, { forecast: edit.forecast || null, set_forecast: (edit.forecast || null) !== (m.forecast || null),
      fact: edit.fact || null, set_fact: (edit.fact || null) !== (m.fact ? String(m.fact).slice(0, 10) : null), note: edit.note }), "Веха сохранена").then(() => setEdit(null));
  };
  return (
    <div className="dlv-ms">
      <div className="dlv-head"><h3>Вехи рейса</h3>{ed && <button className="dlv-link" onClick={() => onMail("new")}>Вставить сообщение</button>}</div>
      {ed && mail > 0 && <button className="dlv-mail-in" onClick={() => onMail("list")}><b>Из писем: {mail}</b><span className="muted">посмотреть даты вех</span></button>}
      {t.milestones.map((m) => {
        const st = m.fact ? "ok" : m.late ? "bad" : "";
        return (<div key={m.key} className="dlv-m">
          <span className={`dlv-dot ${st}`} />
          <div className="dlv-m-b">
            <div className="dlv-m-r"><b>{m.title}</b>
              <span className={m.fact ? "" : m.late ? "dlv-late" : ""}>{m.fact ? <b>{short(m.fact)}</b> : m.forecast ? `прогноз ${short(m.forecast)}` : ""}</span></div>
            <div className="dlv-m-r muted"><span title={m.linked ? (t.multi ? "Этап партии во вкладке «Контракт, этапы и даты» отмечается, когда веху прошли все рейсы партии"
              : "Факт этой вехи — это факт этапа во вкладке «Контракт, этапы и даты»") : ""}>{m.who}{m.linked ? " · этап" : ""}</span><span className="dlv-nw">{m.plan ? `план ${short(m.plan)}` : ""}</span></div>
            {m.note && <div className="muted">{m.note}{ed && m.source && <> <button className="dlv-link" onClick={() => onMail(m.source)}>открыть</button></>}</div>}
            <div className="dlv-m-a">
              {m.files.length > 0 && <button className="dlv-link" onClick={() => setOpen({ ...open, [m.key]: !open[m.key] })}>Файлы: {m.files.length}</button>}
              {ed && <Attach onFiles={(fs) => upload(fs, m.key, "")} />}
              {ed && <button className="dlv-link" onClick={() => setEdit({ key: m.key, forecast: m.forecast ? String(m.forecast).slice(0, 10) : "",
                fact: m.fact ? String(m.fact).slice(0, 10) : "", note: m.note })}>Даты</button>}
              {m.need && !m.fact && <span className="muted">нужен: {m.need}</span>}
            </div>
            {open[m.key] && <Files files={m.files} canEdit={ed} onDelete={delFile} />}
            {edit?.key === m.key && (<div className="dlv-edit">
              <label>Прогноз<input type="date" value={edit.forecast} onChange={(e) => setEdit({ ...edit, forecast: e.target.value })} /></label>
              <label>Факт<input type="date" value={edit.fact} onChange={(e) => setEdit({ ...edit, fact: e.target.value })} /></label>
              <label className="dlv-wide">Комментарий<input value={edit.note} onChange={(e) => setEdit({ ...edit, note: e.target.value })} /></label>
              <button className="btn" onClick={save}>Сохранить</button><button className="btn ghost" onClick={() => setEdit(null)}>Отмена</button>
            </div>)}
          </div>
        </div>);
      })}
    </div>);
}

function GenPanel({ d, url, apply, fail }: { d: Doc; url: string; apply: (b: Trip) => void; fail: (e: unknown) => void }) {
  const [lang, setLang] = useState("");
  const [pdf, setPdf] = useState(false);
  const [pv, setPv] = useState<{ missing: string[]; langs: string[]; fields?: { no: string; title: string; value: string; source: string }[] } | null>(null);
  const [made, setMade] = useState<{ name: string; url: string }[]>([]);
  useEffect(() => { api.get<typeof pv>(`${url}/docs/${d.code}/preview?lang=${lang}`).then(setPv).catch(fail); }, [d.code, lang]);
  const gen = () => api.post<Trip & { generated: { name: string; url: string }[]; pdf_missing: boolean }>(`${url}/docs/${d.code}/generate`, { lang, pdf })
    .then((r) => { apply(r); setMade(r.generated); }).catch(fail);
  if (!pv) return <Loading />;
  return (<div className="dlv-sect">
    {pv.missing.length > 0 ? (<div className="alert warn"><b>Не заполнено ({pv.missing.length}):</b> {pv.missing.join("; ")}. В проекте будет «____».</div>)
      : <div className="alert ok">Все поля заполнены.</div>}
    {pv.langs.length > 0 && <label className="dlv-f">Язык<select value={lang} onChange={(e) => setLang(e.target.value)}>
      {["", ...pv.langs].map((l) => <option key={l} value={l}>{LANGS[l]}</option>)}</select></label>}
    {pv.fields && (<details><summary>Графы CMR и источники</summary><table className="dlv-tbl"><tbody>{pv.fields.map((f) => (
      <tr key={f.no}><td>{f.no}</td><td>{f.title}</td><td>{f.value}</td><td className="muted">{f.source}</td></tr>))}</tbody></table></details>)}
    <label className="dlv-chk"><input type="checkbox" checked={pdf} onChange={(e) => setPdf(e.target.checked)} />также PDF</label>
    <button className="btn" onClick={gen}>Сформировать и сохранить в документы рейса</button>
    {made.length > 0 && <div className="dlv-made">Готово: {made.map((f) => <a key={f.url} href={f.url} target="_blank" rel="noreferrer">{f.name}</a>)}</div>}
  </div>);
}

type CheckRow = { key: string; label: string; expected: string; actual: string; result: string; ai?: boolean; verified?: boolean };
type AiVal = { field: string; title: string; value: string; current: string; verified: boolean };
type AiRes = { rows: CheckRow[]; trip: AiVal[]; machines: { position_id: string; unit_no: number; label: string; values: AiVal[] }[];
  milestones: { key: string; title: string; fact: string; verified: boolean }[]; unmatched_machines: number; number: string; date: string | null;
  file: string; recognized_pages: number };
// входящие документы, которые читает ИИ (этап 6), и вехи, к файлам которых они обычно приложены
const AI_MS: Record<string, string[]> = { invoice: ["ready"], conformity_doc: [], export_decl: ["export"], dt: ["dt_filed", "release"], dts: ["release"],
  epsm: [], cmr: ["picked", "border"] };

function AiPanel({ d, t, url, keep, fail, onRows }: { d: Doc; t: Trip; url: string; keep: (p: Promise<Trip>, ok?: string) => Promise<void>;
  fail: (e: unknown) => void; onRows?: (r: CheckRow[]) => void }) {
  const files = [...d.files, ...t.milestones.filter((m) => AI_MS[d.code]?.includes(m.key)).flatMap((m) => m.files)]
    .filter((f, i, a) => !f.generated && a.findIndex((x) => x.id === f.id) === i);
  const [fid, setFid] = useState(files[files.length - 1]?.id || "");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<AiRes | null>(null);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const [err, setErr] = useState("");
  const [done, setDone] = useState(false);
  if (!files.length) return <p className="muted dlv-ai">ИИ заполнит сверку по файлу документа: приложите скан или PDF.</p>;
  const go = () => {
    setBusy(true); setRes(null); setErr(""); setDone(false);
    api.post<AiRes>(`${url}/docs/${d.code}/recognize`, { attachment_id: fid || files[0].id }).then((r) => {
      setRes(r);
      const p: Record<string, boolean> = {};
      r.trip.forEach((x) => { p[`t:${x.field}`] = x.verified; });
      r.machines.forEach((m) => m.values.forEach((x) => { p[`m:${m.position_id}:${m.unit_no}:${x.field}`] = x.verified && (!x.current || x.field !== "serial"); }));
      r.milestones.forEach((x) => { p[`s:${x.key}`] = x.verified; });
      setPick(p);
      if (onRows && r.rows.length) onRows(r.rows);
    }).catch((e: unknown) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  const n = Object.values(pick).filter(Boolean).length;
  const applyAll = () => {
    if (!res) return;
    const trip = Object.fromEntries(res.trip.filter((x) => pick[`t:${x.field}`]).map((x) => [x.field, x.value]));
    const machines = res.machines.map((m) => ({ position_id: m.position_id, unit_no: m.unit_no,
      values: Object.fromEntries(m.values.filter((x) => pick[`m:${m.position_id}:${m.unit_no}:${x.field}`]).map((x) => [x.field, x.value])) }))
      .filter((m) => Object.keys(m.values).length);
    const milestones = res.milestones.filter((x) => pick[`s:${x.key}`]).map((x) => ({ key: x.key, fact: x.fact }));
    keep(api.post<Trip & { errors: string[] }>(`${url}/ai/apply`, { code: d.code, number: res.number, doc_date: res.date, trip, machines, milestones })
      .then((b) => { if (b.errors.length) fail(new Error(`Применено, кроме: ${b.errors.join("; ")}`)); return b; }), "Данные документа применены")
      .then(() => { setRes(null); setDone(true); });
  };
  const Item = ({ k, title, value, current, verified }: { k: string; title: string; value: string; current?: string; verified: boolean }) => (
    <label className="dlv-chk"><input type="checkbox" checked={!!pick[k]} onChange={(e) => setPick({ ...pick, [k]: e.target.checked })} />
      <span>{title}: <b>{/^\d{4}-\d{2}-\d{2}$/.test(value) ? fmtDate(value) : value}</b>{current ? <span className="muted"> (сейчас {current})</span> : null}{!verified && <span className="dlv-late"> · нет в файле</span>}</span></label>);
  return (<div className="dlv-sect dlv-ai">
    <div className="dlv-form">
      {files.length > 1 && <label className="dlv-f">Файл<select value={fid} onChange={(e) => setFid(e.target.value)}>
        {files.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select></label>}
      <button className="btn ghost" disabled={busy} onClick={go}>{busy ? "Читаю документ…" : "Распознать ИИ"}</button>
    </div>
    {err && <p className="dlv-late">{err}</p>}
    {done && <p className="muted">Выбранное применено.</p>}
    {res && (<>
      <p className="muted">Прочитан файл {res.file}{res.recognized_pages ? `, распознано страниц со скана: ${res.recognized_pages}` : ""}.
        {res.rows.length > 0 ? " Строки сверки заполнены — проверьте итог и сохраните." : ""} Значения с пометкой «нет в файле» модель могла додумать.</p>
      {res.trip.length + res.machines.length + res.milestones.length > 0 ? (<>
        {res.trip.length > 0 && <div><b>Данные рейса</b>{res.trip.map((x) => <Item key={x.field} k={`t:${x.field}`} {...x} />)}</div>}
        {res.machines.map((m) => (<div key={`${m.position_id}:${m.unit_no}`}><b>{m.label}</b>
          {m.values.map((x) => <Item key={x.field} k={`m:${m.position_id}:${m.unit_no}:${x.field}`} {...x} />)}</div>))}
        {res.milestones.length > 0 && <div><b>Факты вех</b>{res.milestones.map((x) => <Item key={x.key} k={`s:${x.key}`} title={x.title} value={fmtDate(x.fact)} verified={x.verified} />)}</div>}
        <button className="btn" disabled={!n} onClick={applyAll}>Применить выбранное ({n})</button>
      </>) : <p className="muted">Новых данных для рейса, машин и вех нет.</p>}
      {res.unmatched_machines > 0 && <p className="muted">Машин в документе, не найденных в рейсе: {res.unmatched_machines}. Проверьте состав рейса.</p>}
    </>)}
  </div>);
}

function CheckPanel({ d, t, url, ed, run, keep, fail }: { d: Doc; t: Trip; url: string; ed: boolean; run: (p: Promise<Trip>) => Promise<void>;
  keep: (p: Promise<Trip>, ok?: string) => Promise<void>; fail: (e: unknown) => void }) {
  const [rows, setRows] = useState<CheckRow[] | null>(null);
  const [comment, setComment] = useState(d.comment);
  useEffect(() => { api.get<{ items: CheckRow[] }>(`${url}/docs/${d.code}/check`).then((r) => setRows(r.items)).catch(fail); }, [d.code]);
  if (!rows) return <Loading />;
  const set = (i: number, k: keyof CheckRow, v: string) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return (<div className="dlv-sect">
    {ed && AI_MS[d.code] && <AiPanel d={d} t={t} url={url} keep={keep} fail={fail} onRows={(ai) => setRows(rows.map((r) => {
      const x = ai.find((a) => a.key === r.key); return x && x.ai ? { ...r, actual: x.actual, result: x.result || r.result, ai: true, verified: x.verified } : r; }))} />}
    <p className="muted">Сравните документ с данными CRM. Все строки «совпадает» — документ сверен; хотя бы одно расхождение — опишите его.</p>
    {d.files.length > 0 && <p>Файл: {d.files.map((f) => <a key={f.id} href={f.url} target="_blank" rel="noreferrer">{f.name} </a>)}</p>}
    <table className="dlv-tbl"><thead><tr><th>Что</th><th>Ожидаем по CRM</th><th>В документе</th><th>Итог</th></tr></thead>
      <tbody>{rows.map((r, i) => (<tr key={r.key}><td>{r.label}</td><td>{r.expected}</td>
        <td><input value={r.actual} onChange={(e) => set(i, "actual", e.target.value)} />
          {r.ai && <span className={r.verified ? "dlv-ai-tag" : "dlv-ai-tag dlv-late"}>{r.verified ? "ИИ" : "ИИ · нет в файле"}</span>}</td>
        <td><select value={r.result} onChange={(e) => set(i, "result", e.target.value)}><option value="">—</option><option value="ok">совпадает</option><option value="diff">расхождение</option></select></td></tr>))}</tbody></table>
    <label className="dlv-f">Комментарий (расхождения)<input value={comment} onChange={(e) => setComment(e.target.value)} /></label>
    <div className="dlv-m-a">
      <button className="btn ghost" onClick={() => setRows(rows.map((r) => ({ ...r, result: "ok" })))}>Всё совпадает</button>
      <button className="btn" onClick={() => run(api.put<Trip>(`${url}/docs/${d.code}/check`, { items: rows, comment }))}>Сохранить сверку</button>
    </div>
  </div>);
}

function DocMeta({ d, ed, statuses, save, upload, delFile }: { d: Doc; ed: boolean; statuses: Record<string, string>; save: (b: object) => void;
  upload: (fs: File[]) => void; delFile: (f: FileRow) => void }) {
  const [f, setF] = useState({ status: d.status, number: d.number, date: d.date || "", comment: d.comment });
  useEffect(() => setF({ status: d.status, number: d.number, date: d.date || "", comment: d.comment }), [d.code, d.status, d.number, d.comment]);
  return (<div className="dlv-sect">
    <div className="dlv-head"><b>Файлы документа</b>{ed && <Attach onFiles={upload} />}</div>
    {d.files.length ? <Files files={d.files} canEdit={ed} onDelete={delFile} /> : <p className="muted">Файлов нет.</p>}
    {ed && (<div className="dlv-form">
      <label className="dlv-f">Статус<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
        {Object.entries(statuses).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label className="dlv-f">Номер<input value={f.number} onChange={(e) => setF({ ...f, number: e.target.value })} /></label>
      <label className="dlv-f">Дата<input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></label>
      <label className="dlv-f dlv-wide">Комментарий<input value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} /></label>
      <button className="btn ghost" onClick={() => save({ ...f, date: f.date || null })}>Сохранить</button>
    </div>)}
  </div>);
}

function Section({ title, children, right }: { title: string; children: ReactNode; right?: ReactNode }) {
  return <div className="dlv-sect"><div className="dlv-head"><h3>{title}</h3>{right}</div>{children}</div>;
}

type TripsRes = { trips: Trip[]; current?: string };
function Composition({ t, batchUrl, ed, runTrips }: { t: Trip; batchUrl: string; ed: boolean; runTrips: (p: Promise<TripsRes>, ok?: string) => Promise<void> }) {
  const [asg, setAsg] = useState<Record<string, string>>({});
  useEffect(() => setAsg({}), [t]);
  const key = (u: Unit) => `${u.position_id}:${u.unit_no}`;
  const shipped = new Set(t.batch_trips.filter((x) => x.shipped).map((x) => x.id));
  const changed = t.batch_machines.filter((u) => asg[key(u)] && asg[key(u)] !== u.trip_id);
  const empty = !t.machines.length && t.multi;
  const save = () => runTrips(api.put<TripsRes>(`${batchUrl}/assign`, { units: changed.map((u) => ({ position_id: u.position_id, unit_no: u.unit_no, trip_id: asg[key(u)] })) }),
    "Состав рейсов сохранён. Проверьте грузовые места рейсов.");
  const del = async () => { if (await askConfirm(`Удалить пустой «${t.name}»?`)) runTrips(api.del<TripsRes>(`${batchUrl}/t/${t.trip_id}`), "Рейс удалён"); };
  return (
    <Section title={`Состав рейсов: ${t.batch_name}`} right={ed ? (<div className="dlv-m-a">
      <button className="btn ghost" onClick={() => runTrips(api.post<TripsRes>(`${batchUrl}/trips`, {}), "Рейс добавлен: выберите для него машины")}>Новый рейс</button>
      {empty && <button className="btn ghost" onClick={del}>Удалить рейс</button>}
      {changed.length > 0 && <button className="btn" onClick={save}>Сохранить состав</button>}</div>) : null}>
      <p className="muted">Машины одной партии можно отправить разными рейсами. У каждого рейса свои вехи, документы, места и счета; ЗИП в комплекте едет со своей машиной.
        Этап партии отмечается, когда веху прошли все рейсы. После «Забрано с завода» состав рейса не меняется.</p>
      <table className="dlv-tbl"><thead><tr><th>Машина</th><th>Заводской №</th><th>Рейс</th></tr></thead>
        <tbody>{t.batch_machines.map((u) => (<tr key={key(u)} className={u.trip_id === t.trip_id ? "dlv-cur" : ""}><td>{u.label}{u.kit.length ? <span className="muted"> · с ЗИП</span> : null}</td>
          <td>{u.serial || "—"}</td>
          <td><select disabled={!ed || shipped.has(u.trip_id)} value={asg[key(u)] || u.trip_id} onChange={(e) => setAsg({ ...asg, [key(u)]: e.target.value })}>
            {t.batch_trips.map((x) => <option key={x.id} value={x.id} disabled={x.shipped && x.id !== u.trip_id}>{x.name}{x.shipped ? " (забран)" : ""}</option>)}</select></td></tr>))}</tbody></table>
    </Section>);
}

function TripData({ t, url, batchUrl, ed, run, runTrips }: { t: Trip; url: string; batchUrl: string; ed: boolean; run: (p: Promise<Trip>, ok?: string) => Promise<void>;
  runTrips: (p: Promise<TripsRes>, ok?: string) => Promise<void> }) {
  const [trip, setTrip] = useState(t.trip);
  const [name, setName] = useState(t.name);
  const [ms, setMs] = useState(t.machines);
  const [pl, setPl] = useState(t.places);
  useEffect(() => { setTrip(t.trip); setName(t.name); setMs(t.machines); setPl(t.places); }, [t]);
  const setM = (i: number, k: string, v: string) => setMs(ms.map((m, j) => (j === i ? { ...m, [k]: v } : m)));
  const setP = (i: number, k: string, v: string) => setPl(pl.map((p, j) => (j === i ? { ...p, [k]: v } : p)));
  const saveTrip = async () => {
    if (name.trim() && name.trim() !== t.name) await runTrips(api.put<TripsRes>(url, { name: name.trim() }));
    await run(api.put<Trip>(`${url}/trip`, { trip }), "Данные рейса сохранены");
  };
  return (<>
    {(t.batch_machines.length > 1 || t.multi) && <Composition t={t} batchUrl={batchUrl} ed={ed} runTrips={runTrips} />}
    <Section title="Данные рейса" right={ed ? <button className="btn ghost" onClick={saveTrip}>Сохранить</button> : null}>
      <div className="dlv-form">
        {t.multi && <label className="dlv-f">Название рейса<input disabled={!ed} maxLength={40} value={name} onChange={(e) => setName(e.target.value)} /></label>}
        {TRIP_FIELDS.map(([k, l, type]) => (<label key={k} className="dlv-f">{l}<input type={type || "text"} disabled={!ed} value={String(trip[k] || "")}
          onChange={(e) => setTrip({ ...trip, [k]: e.target.value })} /></label>))}
        <label className="dlv-chk"><input type="checkbox" disabled={!ed} checked={!!trip.through_cmr} onChange={(e) => setTrip({ ...trip, through_cmr: e.target.checked })} />
          Сквозная CMR до клиента (накладная РФ не нужна)</label>
      </div>
    </Section>
    <Section title="Машины рейса" right={ed ? <button className="btn ghost" onClick={() => run(api.put<Trip>(`${batchUrl}/machines`, { machines: ms, trip_id: t.trip_id }), "Машины сохранены")}>Сохранить</button> : null}>
      <p className="muted">Заводской номер и номер двигателя подтягиваются из приёмки. ЗИП в комплекте едет с машиной одной строкой ДТ.
        «ДТ машины» — только если машина оформляется не по ДТ рейса.</p>
      {!ms.length && <p className="muted">В рейсе пока нет машин — выберите их в составе рейсов выше.</p>}
      <div className="dlv-scroll"><table className="dlv-tbl"><thead><tr><th>Машина</th>{MACHINE_COLS.map(([, l]) => <th key={l}>{l}</th>)}<th>Комплект ЗИП</th></tr></thead>
        <tbody>{ms.map((m, i) => (<tr key={`${m.position_id}-${m.unit_no}`}><td>{m.machine_type} {m.designation} №{m.unit_no}</td>
          {MACHINE_COLS.map(([k]) => (<td key={k}><input type={k === "manufactured" ? "date" : "text"} disabled={!ed} value={String(m[k] ?? "")}
            title={m.from_acceptance.includes(k) ? "из приёмки" : ""} placeholder={k === "dt_no" ? String(t.trip.dt_no || "") : undefined}
            onChange={(e) => setM(i, k, e.target.value)} /></td>))}
          <td>{m.kit.join("; ") || "—"}</td></tr>))}</tbody></table></div>
    </Section>
    <Section title="Грузовые места" right={ed ? (<div className="dlv-m-a">
      <button className="btn ghost" onClick={() => api.post<{ places: Place[] }>(`${url}/places/suggest`).then((r) => setPl(r.places))}>Заполнить из позиций и приёмки</button>
      <button className="btn ghost" onClick={() => setPl([...pl, { id: Math.random().toString(36).slice(2, 10), qty: 1 } as Place])}>Добавить место</button>
      <button className="btn" onClick={() => run(api.put<Trip>(`${url}/places`, { places: pl }), "Места сохранены")}>Сохранить</button></div>) : null}>
      <div className="dlv-scroll"><table className="dlv-tbl"><thead><tr><th>№</th>{PLACE_COLS.map(([, l]) => <th key={l}>{l}</th>)}{ed && <th />}</tr></thead>
        <tbody>{pl.map((p, i) => (<tr key={p.id}><td>{i + 1}</td>
          {PLACE_COLS.map(([k, , n]) => (<td key={k}><input className={n ? "dlv-n" : ""} inputMode={n ? "decimal" : undefined} disabled={!ed} value={String(p[k] ?? "")}
            onChange={(e) => setP(i, k, e.target.value)} /></td>))}
          {ed && <td><button className="dlv-x" onClick={() => setPl(pl.filter((_, j) => j !== i))}>×</button></td>}</tr>))}</tbody></table></div>
      <p className="muted">Итого мест: {t.totals.places} · нетто {num(t.totals.net_kg)} кг · брутто {num(t.totals.gross_kg)} кг · {num(t.totals.volume_m3)} м³
        {t.totals.incomplete ? ` · без веса или габаритов: ${t.totals.incomplete}` : ""}</p>
    </Section>
  </>);
}

const EMPTY_INV = { kind: "freight", vendor: "", number: "", issued: "", amount: "", currency: "RUB", due: "", paid_on: "", comment: "" };
function Invoices({ t, url, ed, run }: { t: Trip; url: string; ed: boolean; run: (p: Promise<Trip>, ok?: string) => Promise<void> }) {
  const [f, setF] = useState<Record<string, string>>(EMPTY_INV);
  const [editId, setEditId] = useState("");
  const body = (x: Record<string, string>) => ({ ...x, amount: Number(String(x.amount).replace(",", ".")) || 0, issued: x.issued || null, due: x.due || null, paid_on: x.paid_on || null });
  const submit = () => run(editId ? api.put<Trip>(`${url}/invoices/${editId}`, body(f)) : api.post<Trip>(`${url}/invoices`, body(f)), "Счёт сохранён")
    .then(() => { setF(EMPTY_INV); setEditId(""); });
  const today = new Date().toISOString().slice(0, 10);
  return (<>
    <Section title="План и факт по статьям">
      <table className="dlv-tbl"><thead><tr><th>Статья</th><th>План</th><th>Выставлено</th><th>Оплачено</th><th>Валюта</th></tr></thead>
        <tbody>{t.invoices.summary.map((s) => (<tr key={s.kind}><td>{s.title}</td><td>{num(s.plan)}</td>
          <td className={s.plan != null && s.invoiced > s.plan ? "dlv-late" : ""}>{num(s.invoiced)}</td><td>{num(s.paid)}</td>
          <td>{s.currency}{s.other_currency ? ` (+${s.other_currency} в др. валюте)` : ""}</td></tr>))}</tbody></table>
      <p className="muted">План — из расчёта партии. Счета пока не передаются в «Финансы» автоматически.</p>
    </Section>
    <Section title="Счета рейса">
      {t.invoices.invoices.length ? (<table className="dlv-tbl"><thead><tr><th>Статья</th><th>Контрагент</th><th>№</th><th>Сумма</th><th>Оплатить до</th><th>Оплачен</th>{ed && <th />}</tr></thead>
        <tbody>{t.invoices.invoices.map((i) => (<tr key={i.id}><td>{t.invoices.kinds[i.kind]}</td><td>{i.vendor}</td><td>{i.number}</td><td>{num(i.amount)} {i.currency}</td>
          <td className={i.overdue ? "dlv-late" : ""}>{fmtDate(i.due)}</td><td>{i.paid_on ? fmtDate(i.paid_on) : "—"}</td>
          {ed && <td className="dlv-m-a">
            {!i.paid_on && <button className="dlv-link" onClick={() => run(api.put<Trip>(`${url}/invoices/${i.id}`, body({ ...(i as unknown as Record<string, string>), amount: String(i.amount), paid_on: today })))}>Оплачен сегодня</button>}
            <button className="dlv-link" onClick={() => { setEditId(i.id); setF(Object.fromEntries(Object.entries({ ...EMPTY_INV, ...i }).map(([k, v]) => [k, v == null ? "" : String(v)]))); }}>Изменить</button>
            <button className="dlv-x" onClick={async () => { if (await askConfirm("Удалить счёт?")) run(api.del<Trip>(`${url}/invoices/${i.id}`)); }}>×</button></td>}</tr>))}</tbody></table>)
        : <p className="muted">Счетов пока нет.</p>}
      {ed && (<div className="dlv-form">
        <label className="dlv-f">Статья<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>
          {Object.entries(t.invoices.kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label className="dlv-f">Контрагент<input value={f.vendor} onChange={(e) => setF({ ...f, vendor: e.target.value })} /></label>
        <label className="dlv-f">Номер<input value={f.number} onChange={(e) => setF({ ...f, number: e.target.value })} /></label>
        <label className="dlv-f">Дата счёта<input type="date" value={f.issued} onChange={(e) => setF({ ...f, issued: e.target.value })} /></label>
        <label className="dlv-f">Сумма<input inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
        <label className="dlv-f">Валюта<select value={f.currency} onChange={(e) => setF({ ...f, currency: e.target.value })}>{["RUB", "CNY", "USD", "EUR"].map((c) => <option key={c}>{c}</option>)}</select></label>
        <label className="dlv-f">Оплатить до<input type="date" value={f.due} onChange={(e) => setF({ ...f, due: e.target.value })} /></label>
        <label className="dlv-f">Оплачен<input type="date" value={f.paid_on} onChange={(e) => setF({ ...f, paid_on: e.target.value })} /></label>
        <button className="btn" onClick={submit}>{editId ? "Сохранить счёт" : "Добавить счёт"}</button>
        {editId && <button className="btn ghost" onClick={() => { setEditId(""); setF(EMPTY_INV); }}>Отмена</button>}
      </div>)}
    </Section>
  </>);
}
