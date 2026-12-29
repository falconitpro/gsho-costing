import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, fmtMoney } from "../../api";
import type { Me } from "../../types";
import { Loading } from "../States";
import { OpDrawer } from "./OpDrawer";
import OpsFilters from "./OpsFilters";
import { Series } from "./Operations";
import { cur, periodOf, periodText, ru, toQuery, type Category, type Go, type Group, type Money, type Op, type Summary } from "./opsModel";

/** D-348: «Финансы» → «Обороты»: слева контрагенты с приходом и расходом, справа — выбранный или несколько рядом. Открыто ФД и ЗГД. */
type Acc = { id: string; title: string; currency: string; bank_name: string; account_masked: string };
type Row = Group & { inn: string; url: string; kind: string; kind_title: string; card: string; last: string };
type Listing = { currency: string; totals: Money[]; count: number; hidden: number; items: Row[]; catalog: Category[] };
type Detail = { count: number; not_counted: number; currency: string; totals: Money[]; hidden: Summary["hidden"]; first: string | null; last: string | null; series: Summary["series"];
  months: Group[]; categories: Group[]; contracts: Group[]; counterparties: Row[] };
type BalOp = Op & { balance: string };
const API = "/api/finance/turnover";
const SORT = [["turn", "По обороту"], ["in", "По приходу"], ["out", "По расходу"], ["last", "По дате"], ["n", "По числу операций"], ["name", "По названию"]] as const;
const VIEWS = [["ops", "Операции"], ["month", "По месяцам"], ["article", "По статьям"], ["contract", "По договорам"]] as const;
const ZERO: Money = { currency: "RUB", in: "0", out: "0", net: "0", n_in: 0, n_out: 0 };
const of = (g: { totals: Money[] }, c: string) => g.totals.find((t) => t.currency === c) || { ...ZERO, currency: c };
const sum = (v: string, c: string) => `${fmtMoney(v)}\u00a0${cur(c)}`;
/** В таблице основная валюта названа в заголовке, у остальных — знак у суммы. */
const cell = (v: string, c: string, main: string) => c === main ? fmtMoney(v) : sum(v, c);
const whole = (v: string) => Math.round(Number(v)).toLocaleString("ru-RU");

/** Ссылка «Обороты» из карточки контрагента и карточки операции; видят те, кому открыт раздел. */
export function TurnoverLink({ me, card }: { me: Me; card: string }) {
  const ok = (me.perms?.finance_section ?? 0) > 0 && [...me.roles.map((r) => r.code as string), ...(me.acting_roles || [])].some((r) => r === "fd" || r === "gd");
  return ok ? <Link className="btn ghost" to={`/finance?tab=turnover&per=all&card=${encodeURIComponent(card)}`}>Обороты</Link> : null;
}

export default function Turnover({ today, accounts, canEdit, sp, go: go0, stamp, onChanged, renderCard }:
  { today: string; accounts: Acc[]; canEdit: boolean; sp: URLSearchParams; go: Go; stamp: number; onChanged: () => void; renderCard: (id: string) => ReactNode }) {
  const go: Go = (p) => go0("cpk" in p ? { ...p, who: p.cpk, cpk: null } : p);
  const period = periodOf(sp, today);
  const q = toQuery(sp, period);
  q.delete("cp_key");
  if (q.get("internal") === "auto") q.set("internal", q.get("category") ? "show" : "hide");
  const qs = q.toString();
  const card = sp.get("card") || "", who = sp.get("who") || "", cmp = sp.get("cmp") === "1";
  const keys = who.split("|").filter(Boolean);
  const [d, setD] = useState<Listing | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const goRef = useRef(go0);
  goRef.current = go0;
  useEffect(() => {
    let live = true;
    setErr(""); setBusy(true);
    api.get<Listing>(`${API}?${qs}`).then((r) => {
      if (!live) return;
      setD(r);
      const hit = card ? r.items.filter((x) => x.card === card).map((x) => x.key) : [];
      if (hit.length) goRef.current({ card: null, who: hit.join("|") });
    }).catch((e) => { if (live) setErr((e as Error).message); }).finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [qs, stamp, card]);
  const pick = (k: string) => {
    if (!cmp) return go({ who: who === k ? null : k, card: null, tx: null });
    go({ who: (keys.includes(k) ? keys.filter((x) => x !== k) : [...keys, k]).join("|"), card: null, tx: null });
  };
  const dq = new URLSearchParams(q);
  if (who) dq.set("cp_key", who);
  const dqs = dq.toString();
  const open = sp.get("tx");
  const waiting = !!card && d !== null && d.items.some((x) => x.card === card);
  const download = () => { setErr(""); api.download(`${API}/export?${dqs}`).catch((e) => setErr((e as Error).message)); };
  return (
    <div className="ops">
      <div className="card ops-bar">
        <OpsFilters turnover sp={sp} go={go} today={today} period={period} accounts={accounts} catalog={d?.catalog || []} party=""
          actions={<>
            <button className="btn secondary" aria-pressed={cmp} onClick={() => go({ cmp: cmp ? null : "1", who: cmp ? keys[0] || null : who })}>{cmp ? "Закончить сравнение" : "Сравнить"}</button>
            <button className="btn secondary" title={who ? "Полная выписка по выбранным контрагентам" : "Сводка по всем контрагентам"} onClick={download}>Excel</button></>} />
      </div>
      {err && <div className="alert error" role="alert">{err}</div>}
      {!d ? !err && <Loading text="Считаю обороты…" /> : <div className={`to-cols${busy ? " ops-busy" : ""}${who && !cmp ? " one" : ""}`}>
        <Names d={d} keys={keys} cmp={cmp} own={!!sp.get("own")} pick={pick} go={go} />
        {card && !waiting ? <div className="card to-main muted">По карточке операций за выбранный период нет. <button className="ops-link" onClick={() => go({ card: null })}>Показать всех контрагентов</button></div>
          : !waiting && <Main key={who} qs={dqs} stamp={stamp} keys={keys} cmp={cmp} list={d.items} period={periodText(period)} sp={sp} go={go} open={open} />}
      </div>}
      {open && d && <OpDrawer key={open} id={open} stamp={stamp} canEdit={canEdit} catalog={d.catalog} go={go} onChanged={onChanged}>{renderCard(open)}</OpDrawer>}
    </div>
  );
}

function Names({ d, keys, cmp, own, pick, go }: { d: Listing; keys: string[]; cmp: boolean; own: boolean; pick: (k: string) => void; go: Go }) {
  const [find, setFind] = useState("");
  const [sort, setSort] = useState<(typeof SORT)[number][0]>("turn");
  const [n, setN] = useState(100);
  const c = d.currency, f = find.trim().toLowerCase();
  const v = (g: Row) => { const t = of(g, c); return sort === "in" ? Number(t.in) : sort === "out" ? Number(t.out) : sort === "n" ? g.count : Number(t.in) + Number(t.out); };
  const list = d.items.filter((g) => !f || `${g.title} ${g.inn}`.toLowerCase().includes(f));
  if (sort === "name") list.sort((a, b) => a.title.localeCompare(b.title, "ru"));
  else if (sort === "last") list.sort((a, b) => b.last.localeCompare(a.last));
  else if (sort !== "turn") list.sort((a, b) => v(b) - v(a));
  const money = (g: Row, k: "in" | "out") => {
    const xs = g.totals.filter((t) => Number(t[k]));
    return <span className={`m ${k}`}>{xs.length === 0 ? <i>—</i> : xs.map((t) => <span key={t.currency}>{whole(t[k])}{t.currency !== c && ` ${cur(t.currency)}`}</span>)}</span>;
  };
  return (
    <div className="card to-names">
      <div className="to-find"><input className="ops-find" type="search" placeholder="Название или ИНН" aria-label="Найти контрагента" value={find} onChange={(e) => setFind(e.target.value)} />
        <select className="ops-sel" aria-label="Порядок" value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}>{SORT.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></div>
      <div className="to-n to-h"><span>Контрагенты: {list.length}</span><span className="m">Приход, {cur(c)}</span><span className="m">Расход, {cur(c)}</span></div>
      <div className="to-list">
        {list.slice(0, n).map((g) => <button key={g.key} className={`to-n${keys.includes(g.key) ? " on" : ""}`} aria-pressed={keys.includes(g.key)} onClick={() => pick(g.key)}>
          <span className="t">{cmp && <input type="checkbox" tabIndex={-1} readOnly checked={keys.includes(g.key)} />}<span><b>{g.title}</b><small>{g.inn && `ИНН ${g.inn} · `}{g.count}{"\u00a0"}оп.{sort === "last" && ` · ${ru(g.last)}`}</small></span></span>{money(g, "in")}{money(g, "out")}</button>)}
        {list.length === 0 && <div className="muted ops-empty">{f ? "Таких контрагентов нет" : "По этим фильтрам операций нет"}</div>}
        {list.length > n && <button className="btn secondary ops-more" onClick={() => setN(n + 200)}>Показать ещё · осталось {list.length - n}</button>}
      </div>
      {(d.hidden > 0 || own) && <div className="to-own">{own ? "Переводы между своими счетами показаны" : `Скрыты переводы между своими счетами, депозиты и конвертация: ${d.hidden}`} · <button className="ops-link" onClick={() => go({ own: own ? null : "1" })}>{own ? "Скрыть" : "Показать"}</button></div>}
    </div>
  );
}

function Main({ qs, stamp, keys, cmp, list, period, sp, go, open }: { qs: string; stamp: number; keys: string[]; cmp: boolean; list: Row[]; period: string; sp: URLSearchParams; go: Go; open: string | null }) {
  const [x, setX] = useState<Detail | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let live = true;
    setErr("");
    api.get<Detail>(`${API}/detail?${qs}`).then((r) => { if (live) setX(r); }).catch((e) => { if (live) setErr((e as Error).message); });
    return () => { live = false; };
  }, [qs, stamp]);
  if (err) return <div className="alert error">{err}</div>;
  if (!x) return <div className="card to-main"><Loading text="Загружаю…" /></div>;
  const one = keys.length === 1 ? list.find((g) => g.key === keys[0]) || x.counterparties[0] : null;
  const many = keys.length > 1;
  const view = VIEWS.some(([k]) => k === sp.get("by")) ? sp.get("by") as string : "ops";
  const c = x.currency, main = of(x, c), rest = x.totals.filter((t) => t.currency !== c);
  const kpi = (l: string, k: "in" | "out" | "net") => <div className="ops-kpi"><div className="l">{l}</div><div className={`v ${k}`}>{sum(main[k], c)}</div>
    {rest.filter((t) => Number(t[k])).map((t) => <div key={t.currency} className="ops-kpi-more">{sum(t[k], t.currency)}</div>)}</div>;
  const n = (k: "n_in" | "n_out") => x.totals.reduce((a, t) => a + t[k], 0);
  const none = x.count === 0;
  return (
    <div className="card to-main">
      <div className="to-head"><div><h2>{one ? one.title : many ? `Сравнение: ${keys.length}` : keys.length ? "Контрагент" : "Все контрагенты"}</h2>
        <div className="muted">{[one?.inn && `ИНН ${one.inn}`, one?.kind_title, period, x.last && `последняя операция ${ru(x.last)}`].filter(Boolean).join(" · ")}</div></div>
        <span>{one?.url && <Link className="btn secondary" to={one.url}>Карточка</Link>}{keys.length > 0 && <button className="btn secondary" onClick={() => go({ who: null, tx: null })}>{many ? "Снять выбор" : "Все контрагенты"}</button>}</span></div>
      {cmp && keys.length < 2 && <div className="to-tip">Отметьте в списке двух или больше контрагентов.</div>}
      {none ? <div className="muted ops-empty">За этот период и по этим фильтрам операций нет.{x.hidden.count > 0 && <> Скрыты внутренние: {x.hidden.count}. <button className="ops-link" onClick={() => go({ own: "1" })}>Показать</button></>}
        {" "}<button className="ops-link" onClick={() => go({ per: "all", since: null, till: null })}>За всё время</button></div> : <>
        <div className="to-kpis">{kpi(`Приход, ${n("n_in")} оп.`, "in")}{kpi(`Расход, ${n("n_out")} оп.`, "out")}{kpi("Разница", "net")}</div>
        {x.not_counted > 0 && <div className="muted to-nc">Не учтены в суммах: {x.not_counted} оп. — черновики, на сверке, сторно и отозванные.</div>}
        {many && <Cuts first="Контрагент" rows={x.counterparties} total={x.totals} c={c} open={(g) => go({ who: g.key, cmp: null })} last />}
        {x.series.points.length > 1 && <Series s={x} go={go} plain />}
        <div className="seg to-views" role="group" aria-label="Представление">{VIEWS.map(([k, t]) => <button key={k} className={view === k ? "on" : ""} aria-pressed={view === k} onClick={() => go({ by: k === "ops" ? null : k })}>{t}</button>)}</div>
        {view === "ops" ? <Ops qs={qs} stamp={stamp} c={c} names={keys.length !== 1} open={open} go={go} />
          : view === "month" ? <Cuts first="Месяц" rows={x.months} total={x.totals} c={c} open={(g) => go({ per: "month", since: g.key, till: null, by: null })} />
            : view === "article" ? <Cuts first="Статья" rows={x.categories} total={x.totals} c={c} open={(g) => go({ article: g.key, by: null })} />
              : <Cuts first="Договор" rows={x.contracts} total={x.totals} c={c} open={(g) => go(g.key ? { doc: g.key, docn: g.title, by: null } : { withc: "no", by: null })} />}</>}
    </div>
  );
}

/** Разрез с итогом; строка открывает свои операции. */
function Cuts({ first, rows, total, c, open, last }: { first: string; rows: (Group & { last?: string })[]; total: Money[]; c: string; open: (g: Group) => void; last?: boolean }) {
  const td = (g: { totals: Money[] }, k: "in" | "out" | "net") => <td className={`num ${k}`}>{g.totals.filter((t) => Number(t[k])).map((t) => <div key={t.currency}>{cell(t[k], t.currency, c)}</div>)}</td>;
  return (
    <div className="to-wide"><table className="to-tbl"><thead><tr><th>{first}</th><th className="num">Операций</th><th className="num">Приход, {cur(c)}</th><th className="num">Расход, {cur(c)}</th><th className="num">Разница, {cur(c)}</th>{last && <th className="num">Последняя</th>}</tr></thead>
      <tbody>{rows.map((g) => <tr key={g.key} className="ops-row" onClick={() => open(g)}><td><button className="ops-party" onClick={(e) => { e.stopPropagation(); open(g); }}>{g.title}</button></td><td className="num">{g.count}</td>{td(g, "in")}{td(g, "out")}{td(g, "net")}{last && <td className="num">{g.last && ru(g.last)}</td>}</tr>)}</tbody>
      <tfoot><tr><td>Итого</td><td className="num">{rows.reduce((a, g) => a + g.count, 0)}</td>{td({ totals: total }, "in")}{td({ totals: total }, "out")}{td({ totals: total }, "net")}{last && <td />}</tr></tfoot></table></div>
  );
}

function Ops({ qs, stamp, c, names, open, go }: { qs: string; stamp: number; c: string; names: boolean; open: string | null; go: Go }) {
  const [d, setD] = useState<{ total: number; items: BalOp[] } | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const load = useCallback(async (from: BalOp[]) => {
    const n = ++seq.current;
    setBusy(true); setErr("");
    try {
      const r = await api.get<{ total: number; items: BalOp[] }>(`${API}/operations?${qs}&offset=${from.length}`);
      if (n === seq.current) setD({ total: r.total, items: [...from, ...r.items] });
    } catch (e) { if (n === seq.current) setErr((e as Error).message); } finally { if (n === seq.current) setBusy(false); }
  }, [qs]);
  useEffect(() => { load([]); }, [load, stamp]);
  if (err) return <div className="alert error">{err}</div>;
  if (!d) return <Loading text="Загружаю…" />;
  return (
    <>
      <div className="to-wide"><table className="to-tbl to-ops"><thead><tr><th className="d">Дата</th><th>{names ? "Контрагент и назначение" : "Назначение"}</th><th className="a">Статья</th><th className="num">Приход, {cur(c)}</th><th className="num">Расход, {cur(c)}</th>
        {!names && <th className="num b" title="Приход минус расход от первой операции отбора">Итог с начала</th>}</tr></thead>
        <tbody>{d.items.map((t) => {
          const flip = () => go({ tx: open === t.id ? null : t.id });
          return <tr key={t.id} className={`ops-row${open === t.id ? " on" : ""}${t.status !== "posted" || t.withdrawn ? " off" : ""}`} onClick={flip}><td className="d"><button className="ops-party" onClick={(e) => { e.stopPropagation(); flip(); }}>{ru(t.on)}</button></td>
            <td>{names && <b>{t.party || "Не указан"}</b>}<div className="to-p" title={t.purpose}>{t.purpose || "без назначения"}</div></td><td className="a">{t.category.title}</td>
            {(["in", "out"] as const).map((k) => <td key={k} className={`num ${k}`}>{t.direction === k && cell(t.amount, t.currency, c)}</td>)}{!names && <td className="num b muted">{cell(t.balance, t.currency, c)}</td>}</tr>;
        })}</tbody></table></div>
      {d.items.length < d.total && <button className="btn secondary ops-more" disabled={busy} onClick={() => load(d.items)}>{busy ? "Загружаю…" : `Показать ещё · осталось ${(d.total - d.items.length).toLocaleString("ru-RU")}`}</button>}
    </>
  );
}
