import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, fmtMoney } from "../../api";
import { Loading } from "../States";
import { cur, periodText, periodOf, ru, shift, short, span, type Go, type Period } from "./opsModel";

/** D-349: «Финансы» → «Анализ и отчёты»: итоги периода, движение денег по статьям и семь отчётов. Таблицу целиком строит сервер — экран, Excel и PDF показывают одно и то же. */
type Col = { title: string; type: "text" | "money" | "balance" | "pct" | "int"; from?: string; to?: string; on?: boolean; total?: boolean; prev?: boolean };
type Row = { cells: (string | number | null)[]; level: 0 | 1; drill?: Record<string, string>; url?: string; who?: string; net?: boolean };
type Section = { title: string; columns: Col[]; rows: Row[]; empty: string; currency?: string };
type Span = { from: string; to: string; title: string };
type Flow = { in: string; out: string; net: string };
type Head = { period: Span & { compare: string; prev: Span | null } };
type Over = Head & { can_archive: boolean; count: number; last: string | null; cash: { sections: Section[]; notes: string[] }; warnings: { text: string; url: string; action: string }[]; reports: { kind: string; title: string; hint: string }[];
  tiles: { flows: { currency: string; now: Flow; prev: Flow | null }[]; end: { currency: string; value: string | null; unknown: number; accounts: number }[] } };
type Report = Head & { kind: string; title: string; url: string; sections: Section[]; notes: string[] };
const API = "/api/finance/reports";
const PER = [["month", "Месяц", "прошлый месяц"], ["quarter", "Квартал", "прошлый квартал"], ["half", "Полугодие", "прошлое полугодие"], ["year", "Год", "прошлый год"], ["range", "Свой период", "предыдущий период"]] as const;
const TOP = 9;   // статей в блоке до свёртки остальных

export default function Reports({ today, sp, go, stamp }: { today: string; sp: URLSearchParams; go: Go; stamp: number }) {
  if (sp.get("archive") === "1") return <Archive go={go} stamp={stamp} />;
  return <Live today={today} sp={sp} go={go} stamp={stamp} />;
}

type Issue = { id: string; title: string; kind: "month" | "quarter"; date_from: string; date_to: string;
  generated_at: string | null; status: "pending" | "failed" | "ready"; warnings: string[] };

function Archive({ go, stamp }: { go: Go; stamp: number }) {
  const { d, err } = useData<Issue[]>(API + "/issues", stamp);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const list = d?.filter((x) => !filter || filter === x.kind);
  const download = async (id: string, format: string) => {
    setBusy(id + format); setError("");
    try { await api.download(API + "/issues/" + id + "/download?format=" + format); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(""); }
  };
  return <div className="card rp-main">
    <div className="to-head"><div><h2>Архив выпусков</h2></div>
      <button className="btn secondary" onClick={() => go({ archive: null })}>К анализу</button></div>
    {err ? <div className="alert error">{err}</div> : !list ? <Loading text="Загружаю выпуски…" /> : <>
      <p>Первого числа с 09:00 МСК за прошлый месяц. В январе, апреле, июле и октябре также за квартал.</p>
      <p className="muted">Файлы сохраняют данные на момент выпуска. Поздние проводки видны только в текущем расчёте. Долги показаны на дату формирования.</p>
      <div className="seg" aria-label="Тип выпуска" role="group">{[["", "Все"], ["month", "Месяцы"], ["quarter", "Кварталы"]].map(([k, t]) =>
        <button key={k} className={filter === k ? "on" : ""} aria-pressed={filter === k} onClick={() => setFilter(k)}>{t}</button>)}</div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {!list.length && <div className="ops-empty muted">Выпусков пока нет. Первые периоды: декабрь и IV квартал 2026 года.</div>}
      {list.map((x) => <div key={x.id} className="issue-row">
        <div><b>{x.title}</b> · {ru(x.date_from)} – {ru(x.date_to)}
          <div className="muted">{x.generated_at ? "Сформирован " + new Date(x.generated_at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", dateStyle: "short", timeStyle: "short" }) + " МСК"
            : x.status === "failed" ? "Не удалось сформировать. CRM повторит попытку автоматически." : "Готовится"}</div>
          {x.warnings.length > 0 && <details><summary>Нужно проверить: {x.warnings.length}</summary>
            <ul>{x.warnings.map((w) => <li key={w}>{w}</li>)}</ul></details>}
        </div>
        <div className="ops-line">{x.status === "ready" && ["xlsx", "pdf"].map((f) =>
          <button key={f} className="btn secondary" disabled={!!busy} onClick={() => download(x.id, f)}>{busy === x.id + f ? "Загрузка…" : f === "xlsx" ? "Excel" : "PDF"}</button>)}
          <button className="ops-link" onClick={() => go({ archive: null, report: null, per: x.kind, since: x.date_from, till: null, cut: "period", cmp: null })}>Текущий расчёт</button></div>
      </div>)}
    </>}
  </div>;
}

function Live({ today, sp, go, stamp }: { today: string; sp: URLSearchParams; go: Go; stamp: number }) {
  const p: Period = sp.get("per") && sp.get("per") !== "all" ? periodOf(sp, today) : span("quarter", today);
  const cmp = sp.get("cmp") || "prev", kind = sp.get("report") || "", byPeriod = sp.get("cut") === "period";
  const ready = !!p.from && !!p.to && p.from <= p.to;
  const qs = new URLSearchParams({ date_from: p.from, date_to: p.to, compare: cmp }).toString();
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const setPer = (k: Period["kind"]) => {
    if (k === "range") return go({ per: k, since: p.from, till: p.to });
    if (k === "all") return;
    const at = p.from && !(p.from <= today && today <= p.to) ? p.from : today;
    go({ per: k, since: span(k, at).from, till: null, cmp: k === "year" && cmp === "year" ? null : sp.get("cmp") });
  };
  const step = (n: number) => go({ per: p.kind, since: shift(p, n).from, till: null });
  const file = (format: "xlsx" | "pdf") => {
    setErr(""); setBusy(format);
    api.download(`${API}/export?${qs}&format=${format}${kind ? `&kinds=${kind}` : ""}`).catch((e) => setErr((e as Error).message)).finally(() => setBusy(""));
  };
  const what = kind ? "" : "Пакет ";
  return (
    <div className="ops">
      <div className="card ops-bar"><div className="ops-line">
        <div className="seg" role="group" aria-label="Период">{PER.map(([k, t]) => <button key={k} className={p.kind === k ? "on" : ""} aria-pressed={p.kind === k} onClick={() => setPer(k)}>{t}</button>)}</div>
        {p.kind === "range" ? <div className="ops-range"><input type="date" aria-label="С даты" value={p.from} max={p.to || undefined} onChange={(e) => go({ per: "range", since: e.target.value, till: p.to })} /><span>–</span>
          <input type="date" aria-label="По дату" value={p.to} min={p.from || undefined} onChange={(e) => go({ per: "range", since: p.from, till: e.target.value })} /></div>
          : <div className="ops-step"><button aria-label="Предыдущий период" onClick={() => step(-1)}>‹</button><b>{periodText(p)}</b><button aria-label="Следующий период" disabled={p.to >= today} onClick={() => step(1)}>›</button></div>}
        <select className="ops-sel" aria-label="Сравнение" value={cmp} onChange={(e) => go({ cmp: e.target.value === "prev" ? null : e.target.value })}>
          <option value="prev">Сравнение: {PER.find(([k]) => k === p.kind)?.[2]}</option>{p.kind !== "year" && <option value="year">Сравнение: год назад</option>}<option value="none">Без сравнения</option></select>
        <div className="ops-acts">{(["xlsx", "pdf"] as const).map((f) => <button key={f} className="btn secondary" disabled={!ready || !!busy} title={kind ? "Этот отчёт за выбранный период" : "Все отчёты за выбранный период одним файлом"} onClick={() => file(f)}>{busy === f ? "Готовлю…" : what + (f === "xlsx" ? "Excel" : "PDF")}</button>)}</div>
      </div></div>
      {err && <div className="alert error" role="alert">{err}</div>}
      {!ready ? <div className="card muted">Укажите начало и конец периода.</div>
        : kind ? <One key={kind} kind={kind} qs={qs} stamp={stamp} go={go} /> : <Overview qs={`${qs}&table=${byPeriod ? "period" : "quarters"}`} stamp={stamp} go={go} byPeriod={byPeriod} jump={(d) => go({ per: p.kind === "range" ? "month" : p.kind, since: span(p.kind === "range" || p.kind === "all" ? "month" : p.kind, d).from, till: null })} />}
    </div>
  );
}

/** Прежние данные остаются на экране, пока считаются новые. */
function useData<T>(url: string, stamp: number) {
  const [d, setD] = useState<T | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(true);
  useEffect(() => {
    let live = true;
    setErr(""); setBusy(true);
    api.get<T>(url).then((r) => { if (live) setD(r); }).catch((e) => { if (live) { setD(null); setErr((e as Error).message); } }).finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [url, stamp]);
  return { d, err, busy };
}

function Overview({ qs, stamp, go, byPeriod, jump }: { qs: string; stamp: number; go: Go; byPeriod: boolean; jump: (d: string) => void }) {
  const { d, err, busy } = useData<Over>(`${API}?${qs}`, stamp);
  if (err) return <div className="alert error">{err}</div>;
  if (!d) return <Loading text="Считаю отчёты…" />;
  const f = d.tiles.flows, prev = d.period.prev;
  const sum = (v: string, c: string) => `${Number(v) < 0 ? "−" : ""}${short(v)} ${cur(c)}`;
  const tile = (l: string, k: keyof Flow) => <div className="card ops-kpi"><div className="l">{l}</div><div className="v" title={`${fmtMoney(f[0].now[k])} ${cur(f[0].currency)}`}>{sum(f[0].now[k], f[0].currency)}</div>
    {f.slice(1).filter((x) => Number(x.now[k])).map((x) => <div key={x.currency} className="ops-kpi-more">{sum(x.now[k], x.currency)}</div>)}
    {prev && f[0].prev && <div className="s">{prev.title}: {sum(f[0].prev[k], f[0].currency)}</div>}</div>;
  const known = d.tiles.end.filter((e) => e.value !== null), miss = d.tiles.end.reduce((a, e) => a + e.unknown, 0);
  return (
    <div className={busy ? "ops-busy" : ""}>
      {d.last && <div className="card">За этот период операций нет. Последние перед ним — {ru(d.last)}. <button className="ops-link" onClick={() => jump(d.last as string)}>Показать тот период</button></div>}
      <div className="ops-kpis">{tile("Поступления", "in")}{tile("Платежи", "out")}{tile("Чистый поток", "net")}
        <div className="card ops-kpi"><div className="l">Остаток на конец</div>{known.length ? known.map((e, i) => <div key={e.currency} className={i ? "ops-kpi-more" : "v"} title={`${fmtMoney(e.value)} ${cur(e.currency)}`}>{sum(e.value as string, e.currency)}</div>) : <div className="v none">нет данных</div>}
          {miss > 0 && <div className="s">нет входящего остатка: {miss} сч.</div>}</div></div>
      <div className="rp-cols">
        <div className="card rp-main">
          <div className="seg rp-cut" role="group" aria-label="Таблица">{[["", "Год по кварталам"], ["period", "Внутри периода"]].map(([k, t]) => <button key={k} className={byPeriod === !!k ? "on" : ""} aria-pressed={byPeriod === !!k} onClick={() => go({ cut: k || null })}>{t}</button>)}</div>
          {d.cash.sections.map((s) => <Table key={s.title} s={s} fold />)}
          <Notes list={d.cash.notes} />
        </div>
        <div className="rp-side">
          <div className="card"><h2>Отчёты за период</h2>
            {d.can_archive && <button className="ops-link rp-cut" onClick={() => go({ archive: "1" })}>Архив выпусков</button>}
            {d.reports.map((r) => <button key={r.kind} className="rp-item" onClick={() => go({ report: r.kind })}><span><b>{r.title}</b><small>{r.hint}</small></span><i>Открыть</i></button>)}</div>
          {d.warnings.length > 0 && <div className="card rp-warn"><b>Перед выпуском отчёта</b>{d.warnings.map((w) => <div key={w.text}>{w.text} {w.url && <Link to={w.url}>{w.action}</Link>}</div>)}</div>}
        </div>
      </div>
    </div>
  );
}

function One({ kind, qs, stamp, go }: { kind: string; qs: string; stamp: number; go: Go }) {
  const { d, err, busy } = useData<Report>(`${API}/view/${encodeURIComponent(kind)}?${qs}`, stamp);
  const back = <button className="btn secondary" onClick={() => go({ report: null })}>← Все отчёты</button>;
  if (err) return <><div className="alert error">{err}</div>{back}</>;
  if (!d) return <Loading text="Готовлю отчёт…" />;
  return (
    <div className={`card rp-main${busy ? " ops-busy" : ""}`}>
      <div className="to-head"><div><h2>{d.title}</h2><div className="muted">{d.kind === "debt" ? "на сегодня, от периода не зависит" : `${ru(d.period.from)} – ${ru(d.period.to)}`}{d.period.prev && d.sections.some((s) => s.columns.some((c) => c.prev)) && ` · сравнение: ${d.period.prev.title}`}</div></div><span>{back}{d.url && <Link className="btn secondary" to={d.url}>Открыть раздел</Link>}</span></div>
      {d.sections.map((s) => <Table key={s.title} s={s} />)}
      <Notes list={d.notes} />
    </div>
  );
}

const Notes = ({ list }: { list: string[] }) => <>{list.map((x) => <div key={x} className="rp-note">{x}</div>)}</>;

/** Адрес операций, из которых сложилась сумма. */
function toOps(r: Row, c: Col, s: Section) {
  if (!r.drill || !c.from || !c.to) return "";
  const q = new URLSearchParams({ tab: "operations", per: "range", since: c.from, till: c.to, ...r.drill });
  if (s.currency) q.set("ccy", s.currency);
  return `/finance?${q}`;
}

function show(x: string | number | null, c: Col): ReactNode {
  if (x === null || x === "") return c.type === "balance" ? <span className="muted">нет данных</span> : c.type === "text" ? "" : "—";
  if (c.type === "text") return x;
  if (c.type === "pct") return `${Number(x).toLocaleString("ru-RU")}`;
  const n = Number(x);
  if (!n && c.type === "money") return "—";
  return (c.type === "int" ? n : Math.round(n)).toLocaleString("ru-RU").replace("-", "−");
}

/** Таблица отчёта. fold — мелкие статьи сворачиваются в «Другие статьи», итог прежний. */
function Table({ s, fold }: { s: Section; fold?: boolean }) {
  const [all, setAll] = useState(false);
  const [n, setN] = useState(100);
  const rows: (Row & { more?: number })[] = [];
  let run: Row[] = [];
  const flush = () => {
    if (!fold || all || run.length <= TOP) rows.push(...run);
    else {
      const rest = run.slice(TOP - 1);
      rows.push(...run.slice(0, TOP - 1), { level: 1, more: rest.length, cells: s.columns.map((c, i) => c.type === "text" ? "" : (rest.reduce((a, r) => a + Math.round(Number(r.cells[i]) * 100), 0) / 100).toFixed(2)) });
    }
    run = [];
  };
  s.rows.forEach((r) => { if (r.level === 1) run.push(r); else { flush(); rows.push(r); } });
  flush();
  return (
    <div className="rp-sec"><h3>{s.title}</h3>
      {rows.length === 0 ? <div className="muted">{s.empty}</div> : <div className="to-wide"><table className="to-tbl rp-tbl"><thead><tr>{s.columns.map((c, i) => <th key={i} className={cls(c)}>{c.title}</th>)}</tr></thead>
        <tbody>{rows.slice(0, n).map((r, k) => <tr key={k} className={`${r.level ? "" : "h"}${r.net ? " net" : ""}`}>{s.columns.map((c, i) => {
          if (r.more && i === 0) return <td key={i}><button className="ops-link" onClick={() => setAll(true)}>Другие статьи: {r.more}</button></td>;
          const v = show(r.cells[i], c), to = i === 0 && r.url ? r.url + (r.who ? `&who=${encodeURIComponent(r.who)}` : "") : Number(r.cells[i]) ? toOps(r, c, s) : "";
          return <td key={i} className={cls(c)} title={c.type === "money" && Number(r.cells[i]) ? fmtMoney(r.cells[i]) : undefined}>{to ? <Link to={to}>{v}</Link> : v}</td>;
        })}</tr>)}</tbody></table></div>}
      {fold && all && <button className="ops-link rp-fold" onClick={() => setAll(false)}>Свернуть мелкие статьи</button>}
      {rows.length > n && <button className="btn secondary ops-more" onClick={() => setN(n + 200)}>Показать ещё · осталось {rows.length - n}</button>}
    </div>
  );
}
const cls = (c: Col) => [c.type !== "text" && "num", c.total && "sum", c.on && "on", c.prev && "prev"].filter(Boolean).join(" ");
