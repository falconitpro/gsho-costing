import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { fmtMoney } from "../../api";
import { Loading } from "../States";
import OpsFilters from "./OpsFilters";
import { CategorySelect, OpDrawer } from "./OpDrawer";
import { cur, exportOps, loadOps, loadSummary, MONTHS_SHORT, periodOf, ru, setCategory, short, toQuery, type Go, type Group, type Op, type OpList, type Summary } from "./opsModel";

/** D-347: «Финансы» → «Операции»: отбор, итоги, графики и список по одним и тем же фильтрам. Карточка операции — справа, список остаётся на месте. */
type Acc = { id: string; title: string; currency: string; bank_name: string; account_masked: string };
const DAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];
const BY = [["day", "По дням"], ["cp", "По контрагентам"], ["article", "По статьям"], ["account", "По счетам"]] as const;
const STATUS: Record<string, string> = { draft: "черновик", needs_reconciliation: "требует сверки", reversed: "сторнирована" };
const HOW = { auto: "Определена автоматически", rule: "По правилу для контрагента", manual: "Указана вручную" };
const sum = (v: string, c: string) => `${fmtMoney(v)}\u00a0${cur(c)}`;

export default function Operations({ today, accounts, canEdit, sp, go, stamp, onChanged, renderCard, renderImport, renderForm }:
  { today: string; accounts: Acc[]; canEdit: boolean; sp: URLSearchParams; go: Go; stamp: number; onChanged: () => void;
    renderCard: (id: string) => ReactNode; renderImport: (id: string) => ReactNode; renderForm: (done: (id: string) => void) => ReactNode }) {
  const importId = sp.get("import") || "";
  const [panel, setPanel] = useState<"" | "import" | "form">(importId ? "import" : "");
  useEffect(() => { if (importId) setPanel("import"); }, [importId]);
  const period = periodOf(sp, today);
  const q = toQuery(sp, period), qs = q.toString();
  const [s, setS] = useState<Summary | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<Map<string, Op>>(new Map());
  const [note, setNote] = useState("");
  const by = (BY.some(([k]) => k === sp.get("by")) ? sp.get("by") : "day") as (typeof BY)[number][0];
  useEffect(() => {
    let live = true;
    setErr(""); setBusy(true);
    loadSummary(new URLSearchParams(qs)).then((r) => { if (live) setS(r); }).catch((e) => { if (live) setErr((e as Error).message); }).finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [qs, stamp]);
  useEffect(() => { setPicked(new Map()); setNote(""); }, [qs]);
  const open = sp.get("tx");
  const assign = async (code: string, remember: boolean, all: boolean) => {
    setErr("");
    try {
      const r = await setCategory(q, all ? { all: true, expected: s?.count, code, remember } : { ids: [...picked.keys()], code, remember });
      setPicked(new Map()); setNote(`Статья назначена: ${r.assigned} оп.`); onChanged();
    } catch (e) { setErr((e as Error).message); }
  };
  const download = async () => { setErr(""); try { await exportOps(q); } catch (e) { setErr((e as Error).message); } };
  return (
    <div className="ops">
      <div className="card ops-bar">
        <OpsFilters sp={sp} go={go} today={today} period={period} accounts={accounts} catalog={s?.catalog || []} party={s?.counterparties[0]?.title || ""}
          actions={<>
            <button className="btn secondary" onClick={download}>Excel</button>
            {canEdit && <button className="btn secondary" aria-expanded={panel === "import"} onClick={() => { setPanel(panel === "import" ? "" : "import"); if (importId) go({ import: null }); }}>{panel === "import" ? "Закрыть импорт" : "Загрузить выписки"}</button>}
            {canEdit && <button className="btn add" aria-expanded={panel === "form"} onClick={() => setPanel(panel === "form" ? "" : "form")}>Операция</button>}</>} />
      </div>
      {panel === "import" && <div className="card">{renderImport(importId)}</div>}
      {panel === "form" && renderForm((id) => { setPanel(""); onChanged(); go({ tx: id }); })}
      {err && <div className="alert error" role="alert">{err}</div>}
      {!s ? !err && <Loading text="Считаю операции…" /> : <div className={busy ? "ops-busy" : ""}>
        <Totals s={s} sp={sp} go={go} />
        {s.count > 0 && <div className="ops-charts"><Series s={s} go={go} /><Where s={s} flow={sp.get("flow") || ""} active={sp.get("article") || ""} go={go} /></div>}
        <div className="card ops-list">
          <div className="ops-list-head"><h2>Операции <span className="muted">{s.count.toLocaleString("ru-RU")}</span></h2>
            <div className="seg" role="group" aria-label="Группировка">{BY.map(([k, t]) => <button key={k} className={by === k ? "on" : ""} aria-pressed={by === k} onClick={() => go({ by: k === "day" ? null : k })}>{t}</button>)}</div></div>
          {note && <div className="ops-note" role="status">{note}</div>}
          {s.count === 0 ? <div className="muted ops-empty">По этим фильтрам операций нет.{s.hidden.count > 0 && <> Скрыты переводы между своими счетами: {s.hidden.count}. <button className="ops-link" onClick={() => go({ own: "1" })}>Показать</button></>}</div>
            : by === "day" ? <Rows q={qs} stamp={stamp} days picked={picked} setPicked={setPicked} open={open} go={go} />
              : <Groups key={by} by={by} s={s} qs={qs} stamp={stamp} picked={picked} setPicked={setPicked} open={open} go={go} />}
        </div>
      </div>}
      {picked.size > 0 && s && <Bulk picked={picked} total={s.count} s={s} onAssign={assign} onClear={() => setPicked(new Map())} />}
      {open && s && <OpDrawer key={open} id={open} stamp={stamp} canEdit={canEdit} catalog={s.catalog} go={go} onChanged={onChanged}>{renderCard(open)}</OpDrawer>}
    </div>
  );
}

function Totals({ s, sp, go }: { s: Summary; sp: URLSearchParams; go: Go }) {
  const main = s.totals.find((t) => t.currency === s.currency) || { currency: s.currency, in: "0.00", out: "0.00", net: "0.00", n_in: 0, n_out: 0 };
  const rest = s.totals.filter((t) => t.currency !== main.currency);
  const more = (k: "in" | "out" | "net") => rest.filter((t) => Number(t[k])).map((t) => <div key={t.currency} className="ops-kpi-more">{sum(t[k], t.currency)}</div>);
  const own = sp.get("own"), h = s.hidden.totals.find((t) => t.currency === s.currency) || s.hidden.totals[0];
  return (
    <div className="ops-kpis">
      <div className="card ops-kpi"><div className="l">Приход</div><div className="v in">{sum(main.in, main.currency)}</div>{more("in")}<div className="s">{s.totals.reduce((a, t) => a + t.n_in, 0)} оп.</div></div>
      <div className="card ops-kpi"><div className="l">Расход</div><div className="v">{sum(main.out, main.currency)}</div>{more("out")}<div className="s">{s.totals.reduce((a, t) => a + t.n_out, 0)} оп.</div></div>
      <div className="card ops-kpi"><div className="l">Разница</div><div className="v">{sum(main.net, main.currency)}</div>{more("net")}<div className="s">приход минус расход{s.not_counted > 0 && ` · не учтены в суммах: ${s.not_counted}`}</div></div>
      <div className="card ops-kpi"><div className="l">Между своими счетами</div>
        {own ? <><div className="v">показаны</div><div className="s"><button className="ops-link" onClick={() => go({ own: null })}>Скрыть</button>{own !== "only" && <> · <button className="ops-link" onClick={() => go({ own: "only" })}>Только они</button></>}</div></>
          : s.hidden.count ? <><div className="v">{h ? sum(Number(h.out) ? h.out : h.in, h.currency) : "—"}</div>
            <div className="s">скрыты: {s.hidden.count} оп., с депозитами и конвертацией · <button className="ops-link" onClick={() => go({ own: "1" })}>Показать</button></div></>
            : <><div className="v none">нет</div><div className="s">по этим фильтрам</div></>}</div>
    </div>
  );
}

const nice = (v: number) => { const p = 10 ** Math.floor(Math.log10(v || 1)); return [1, 2, 2.5, 5, 10].map((k) => k * p).find((x) => x >= v) || v; };

export function Series({ s, go, plain }: { s: Pick<Summary, "series">; go: Go; plain?: boolean }) {
  const pts = s.series.points, step = s.series.step;
  const top = nice(Math.max(1, ...pts.map((p) => Math.max(Number(p.in), Number(p.out)))));
  const every = Math.ceil(pts.length / 13);
  const lab = (p: { from: string }) => step === "month" ? MONTHS_SHORT[Number(p.from.slice(5, 7)) - 1] + (pts.length > 12 ? ` ${p.from.slice(2, 4)}` : "") : `${p.from.slice(8, 10)}.${p.from.slice(5, 7)}`;
  return (
    <div className={plain ? "to-chart" : "card ops-chart"}>
      <div className="ops-chart-head"><h2>Движение {step === "month" ? "по месяцам" : step === "week" ? "по неделям" : "по дням"}</h2><span className="ops-leg in">приход</span><span className="ops-leg out">расход</span></div>
      <div className="ops-plot">
        {[1, 0.5].map((k) => <div key={k} className="ops-grid" style={{ bottom: `${k * 100}%` }}><span>{short(top * k)}</span></div>)}
        <div className="ops-cols">{pts.map((p) => <button key={p.from} className="ops-col" title={`${p.from === p.to ? ru(p.from) : `${ru(p.from)} – ${ru(p.to)}`}\nПриход ${sum(p.in, s.series.currency)}\nРасход ${sum(p.out, s.series.currency)}`}
          aria-label={`${ru(p.from)}: приход ${sum(p.in, s.series.currency)}, расход ${sum(p.out, s.series.currency)}. Показать этот период`}
          onClick={() => go(step === "month" ? { per: "month", since: p.from, till: null } : { per: "range", since: p.from, till: p.to })}>
          <i className="in" style={{ height: `${Number(p.in) / top * 100}%` }} /><i className="out" style={{ height: `${Number(p.out) / top * 100}%` }} /></button>)}</div>
      </div>
      <div className="ops-axis">{pts.map((p, i) => <span key={p.from}>{i % every === 0 ? lab(p) : ""}</span>)}</div>
    </div>
  );
}

function Where({ s, flow, active, go }: { s: Summary; flow: string; active: string; go: Go }) {
  const [side, setSide] = useState<"in" | "out">("out");
  const [all, setAll] = useState(false);
  const d = flow === "in" || flow === "out" ? flow : side;
  const rows = s.categories.map((g) => ({ g, v: Number(g.totals.find((t) => t.currency === s.currency)?.[d] || 0) })).filter((x) => x.v > 0).sort((a, b) => b.v - a.v);
  const total = rows.reduce((a, x) => a + x.v, 0), max = rows[0]?.v || 1;
  return (
    <div className="card ops-chart">
      <div className="ops-chart-head"><h2>{d === "out" ? "Куда ушли деньги" : "Откуда пришли деньги"}</h2>
        {!flow && <button className="ops-link" onClick={() => setSide(d === "out" ? "in" : "out")}>{d === "out" ? "Показать приход" : "Показать расход"}</button>}</div>
      {rows.length === 0 && <div className="muted">Таких операций нет</div>}
      <div className="ops-where">{(all ? rows : rows.slice(0, 7)).map(({ g, v }) => <button key={g.key} className={`ops-w${active === g.key ? " on" : ""}`} aria-pressed={active === g.key}
        title={`${g.title}: ${sum(v.toFixed(2), s.currency)}`} onClick={() => go(active === g.key ? { article: null, flow: null } : { article: g.key, flow: d })}>
        <span className="t">{g.title}</span><span className="b"><i className={d} style={{ width: `${Math.max(1, v / max * 100)}%` }} /></span><b>{short(v)}</b><span className="p">{Math.round(v / total * 100) || "<1"}%</span></button>)}</div>
      {rows.length > 7 && <button className="ops-link" onClick={() => setAll(!all)}>{all ? "Свернуть" : `Ещё статьи: ${rows.length - 7}`}</button>}
    </div>
  );
}

type RowsP = { q: string; stamp: number; days?: boolean; picked: Map<string, Op>; setPicked: (m: Map<string, Op>) => void; open: string | null; go: Go };

function Rows({ q, stamp, days, picked, setPicked, open, go }: RowsP) {
  const [d, setD] = useState<OpList | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const size = useRef(100);
  const seq = useRef(0);
  const load = useCallback(async (from: OpList | null) => {
    const n = ++seq.current;
    setBusy(true); setErr("");
    try {
      const p = new URLSearchParams(q);
      let r = await loadOps(p, from ? from.items.length : 0);
      if (from) r = { ...r, items: [...from.items, ...r.items], days: { ...from.days, ...r.days } };
      while (!from && r.items.length < Math.min(size.current, r.total)) {   // после правки список той же длины — строка не «уезжает»
        const x = await loadOps(p, r.items.length);
        if (!x.items.length) break;
        r = { ...x, items: [...r.items, ...x.items], days: { ...r.days, ...x.days } };
      }
      if (n !== seq.current) return;
      size.current = r.items.length; setD(r);
    } catch (e) { if (n === seq.current) setErr((e as Error).message); } finally { if (n === seq.current) setBusy(false); }
  }, [q]);
  useEffect(() => { size.current = 100; }, [q]);
  useEffect(() => { load(null); }, [load, stamp]);
  if (err) return <div className="alert error">{err}</div>;
  if (!d) return <Loading text="Загружаю…" />;
  const toggle = (rows: Op[], on: boolean) => { const m = new Map(picked); rows.forEach((r) => (on ? m.set(r.id, r) : m.delete(r.id))); setPicked(m); };
  const cat = d.can_categorize;
  let last = "";
  return (
    <>
      <table className="ops-tbl"><thead><tr>{cat && <th className="c"><input type="checkbox" aria-label="Выбрать все загруженные" checked={d.items.length > 0 && d.items.every((r) => picked.has(r.id))} onChange={(e) => toggle(d.items, e.target.checked)} /></th>}
        <th>Контрагент и назначение</th><th className="a">Статья</th><th className="s">Счёт</th><th className="num">Сумма</th></tr></thead>
        <tbody>{d.items.map((t) => {
          const head = days && t.on !== last;
          last = t.on;
          const flip = () => go({ tx: open === t.id ? null : t.id });
          return <Fragment key={t.id}>
            {head && <tr className="ops-day"><td colSpan={cat ? 5 : 4}><div><span><b>{ru(t.on)}</b>, {DAYS[new Date(t.on).getUTCDay()]}</span>
              <span className="r">{(d.days[t.on] || []).map((m) => <Fragment key={m.currency}>{m.n_in > 0 && <span className="in">+{sum(m.in, m.currency)}</span>}{m.n_out > 0 && <span>−{sum(m.out, m.currency)}</span>}</Fragment>)}</span></div></td></tr>}
            <tr className={`ops-row${open === t.id ? " on" : ""}${t.status === "reversed" || t.withdrawn ? " off" : ""}`} onClick={flip}>
              {cat && <td className="c" onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Выбрать: ${t.party}`} checked={picked.has(t.id)} onChange={(e) => toggle([t], e.target.checked)} /></td>}
              <td><button className="ops-party" onClick={(e) => { e.stopPropagation(); flip(); }}>{t.party || "Контрагент не указан"}</button>
                <div className="ops-purpose" title={t.purpose}>{!days && `${ru(t.on)} · `}{t.purpose || "без назначения"}</div></td>
              <td className="a"><span className={t.category.code === "none" ? "ops-art none" : "ops-art"} title={HOW[t.category.how]}>{t.category.title}</span></td>
              <td className="s">{t.account_title || "без счёта"}</td>
              <td className="num"><b className={t.direction}>{t.direction === "out" ? "−" : "+"}{sum(t.amount, t.currency)}</b>
                {(t.withdrawn || t.origin_type === "reversal" || STATUS[t.status]) && <div className="ops-st">{t.withdrawn ? "отозвана" : t.origin_type === "reversal" ? "сторно" : STATUS[t.status]}</div>}</td>
            </tr></Fragment>;
        })}</tbody></table>
      {d.items.length < d.total && <button className="btn secondary ops-more" disabled={busy} onClick={() => load(d)}>{busy ? "Загружаю…" : `Показать ещё · осталось ${(d.total - d.items.length).toLocaleString("ru-RU")}`}</button>}
    </>
  );
}

function Groups({ by, s, qs, ...rest }: { by: "cp" | "article" | "account"; s: Summary; qs: string } & Omit<RowsP, "q" | "days">) {
  const [open, setOpen] = useState<string | null>(null);
  const [n, setN] = useState(50);
  const list: Group[] = by === "cp" ? s.counterparties : by === "article" ? s.categories : s.accounts;
  const sub = useMemo(() => {
    const p = new URLSearchParams(qs);
    if (p.get("internal") === "auto" && !p.get("category") && !p.get("cp_key")) p.set("internal", "hide");   // внутри группы — ровно те операции, что посчитаны в строке
    p.set(by === "cp" ? "cp_key" : by === "article" ? "category" : "account_id", open || "");
    return p.toString();
  }, [qs, by, open]);
  return (
    <>
      <table className="ops-tbl"><thead><tr><th>{by === "cp" ? "Контрагент" : by === "article" ? "Статья" : "Счёт"}</th><th className="num n">Операций</th><th className="num">Приход</th><th className="num">Расход</th></tr></thead>
        <tbody>{list.slice(0, n).map((g) => {
          const on = open === g.key, flip = () => setOpen(on ? null : g.key);
          return <Fragment key={g.key}>
            <tr className={`ops-row${on ? " on" : ""}`} onClick={flip}>
              <td><button className="ops-party" aria-expanded={on} onClick={(e) => { e.stopPropagation(); flip(); }}>{on ? "▾" : "▸"} {g.title}</button>{g.inn && <span className="muted ops-inn">ИНН {g.inn}</span>}</td>
              <td className="num n">{g.count}</td>
              {(["in", "out"] as const).map((k) => <td key={k} className="num">{g.totals.filter((t) => Number(t[k])).map((t) => <div key={t.currency} className={k}>{sum(t[k], t.currency)}</div>)}</td>)}</tr>
            {on && <tr className="ops-sub"><td colSpan={4}>{!g.key ? <div className="muted">Эти записи видны в группировке «По дням».</div> : <Rows q={sub} {...rest} />}</td></tr>}</Fragment>;
        })}</tbody></table>
      {list.length > n && <button className="btn secondary ops-more" onClick={() => setN(n + 100)}>Показать ещё · осталось {list.length - n}</button>}
      {by === "cp" && s.counterparties_total > list.length && n >= list.length && <div className="muted ops-empty">Показаны {list.length} из {s.counterparties_total} — уточните поиск или период.</div>}
    </>
  );
}

function Bulk({ picked, total, s, onAssign, onClear }: { picked: Map<string, Op>; total: number; s: Summary; onAssign: (code: string, remember: boolean, all: boolean) => Promise<void>; onClear: () => void }) {
  const [code, setCode] = useState("");
  const [remember, setRemember] = useState(false);
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const rows = [...picked.values()];
  const dirs = new Set(rows.map((r) => r.direction));
  const dir = all ? undefined : dirs.size === 1 ? rows[0].direction : null;
  return (
    <div className="ops-bulk" role="region" aria-label="Выбранные операции">
      <b>Выбрано: {all ? total : picked.size}</b>
      {total > picked.size && <button className="ops-link" onClick={() => setAll(!all)}>{all ? `Только отмеченные (${picked.size})` : `Выбрать все по фильтру (${total})`}</button>}
      <CategorySelect catalog={s.catalog} direction={dir} value={code} onChange={setCode} empty="Назначить статью…" auto />
      {rows.some((r) => r.can_remember) && code && code !== "auto" && <label className="ops-chk"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> и для всех операций этих контрагентов</label>}
      <button className="btn" disabled={!code || busy} onClick={() => { setBusy(true); onAssign(code === "auto" ? "" : code, remember && code !== "auto", all).finally(() => setBusy(false)); }}>{busy ? "Сохраняю…" : "Назначить"}</button>
      <button className="btn ghost" onClick={onClear}>Снять выбор</button>
    </div>
  );
}
