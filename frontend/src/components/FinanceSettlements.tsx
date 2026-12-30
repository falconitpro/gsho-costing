import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate, fmtMoney } from "../api";
import { askConfirm } from "../components/Dialogs";

type Entry = { tx: string; on: string; party: string; tx_currency: string; direction: string };
type Match = Entry & { id: string; title: string; client: string; source: { number: string }; mark: string | null;
  actionable: boolean; version: string; unit: string | null; stated: string | null; warning: string; match_reason: string;
  difference: string | null; remaining: string; currency: string; bank_amount: string; intermediary: string | null };
type Data = { checked: number; items: Match[]; conflicts: (Entry & { reason: string; amount: string })[];
  accounts: { title: string; account: string; profile: string; encoded: string; issue: string; count: number; alerts: number; in: string; out: string }[] };
const url = "/api/finance/settlements";
const payment = (t: Entry, amount: string) => <Link to={"/finance?tab=operations&tx=" + t.tx}>{fmtDate(t.on)} · {t.party} · {t.direction === "in" ? "+" : "−"}{fmtMoney(amount, t.tx_currency)}</Link>;

export default function FinanceSettlements({ focus, changed }: { focus: string; changed: () => void }) {
  const [data, setData] = useState<Data>();
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [limit, setLimit] = useState(30);
  const [target, setTarget] = useState(focus);
  async function load() {
    setBusy(true); setError("");
    try { setData(await api.get<Data>(url)); }
    catch (e) { setData(undefined); setError((e as Error).message); }
    finally { setBusy(false); }
  }
  useEffect(() => { if (focus) void load(); }, [focus]);
  async function confirmSettlement(r: Match) {
    if (!await askConfirm([r.client, r.source.number, r.title, fmtDate(r.on), fmtMoney(r.bank_amount, r.tx_currency),
      r.unit && "ЦБ РФ: " + r.unit + " ₽ за 1 " + r.currency,
      r.mark ? "Отозвать временную отметку и заменить её выпиской?" : "Подтвердить разнесение выписки?",
      "Погашение: " + fmtMoney(r.remaining, r.currency)].filter(Boolean).join(" · "))) return;
    setBusy(true); setMessage(""); setError("");
    try {
      await api.postIdem(url + "/confirm", { tx: r.tx, obligation: r.id, mark: r.mark, version: r.version }, r.version);
      setMessage("Погашение подтверждено: " + fmtMoney(r.remaining, r.currency));
      changed(); await load();
    } catch (e) { setError((e as Error).message); setData(undefined); setBusy(false); }
  }
  const rows = data?.items.filter(r => (!target || target === r.tx) &&
    (!filter || (filter === "ready" ? r.actionable : filter === "mark" ? r.mark : filter === "fx" ? r.currency !== r.tx_currency : !r.actionable)) &&
    [r.client, r.party, r.source.number, r.title].join(" ").toLowerCase().includes(query.toLowerCase())) || [];
  return <details className="card" open={!!focus} onToggle={e => { if (e.currentTarget.open && !data && !busy && !error) void load(); }}>
    <summary>Валюты счетов и оплата задолженности по выпискам</summary>
    <div className="row"><button className="btn ghost" disabled={busy} onClick={load}>{busy ? "Проверяю…" : "Обновить сверку"}</button>
      {message && <span role="status">{message}</span>}</div>
    {error && <div className="alert error">{error}</div>}
    {data && <>
      <p>Проверено операций: {data.checked}. Валютных конфликтов по операциям: {data.conflicts.length}. До подтверждения долг не меняется.</p>
      <details><summary>Реквизиты и счета · с замечаниями: {data.accounts.filter(a => a.issue || a.alerts).length}</summary>
        {data.accounts.map((a, i) => <p key={i}><b>{a.title}</b> · номер: {a.encoded || "не определено"} · реквизиты: {a.profile || "нет"} · счёт: {a.account || "не добавлен"}
          {a.account && <> · операций: {a.count} · по данным CRM: +{fmtMoney(a.in, a.account)} / −{fmtMoney(a.out, a.account)}</>}
          {(a.issue || a.alerts > 0) && <span className="badge warn">{a.issue} · проверить: {a.alerts}</span>}</p>)}
        {data.conflicts.map(t => <p key={t.tx}>{payment(t, t.amount)} · {t.reason}</p>)}
      </details>
      <div className="row">
        <input aria-label="Поиск по сверке" placeholder="Контрагент или договор" value={query} onChange={e => setQuery(e.target.value)} />
        <select aria-label="Состояние совпадения" value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">Все варианты</option><option value="ready">К подтверждению</option><option value="review">Проверить</option>
          <option value="fx">Разные валюты</option><option value="mark">Ручные отметки</option></select>
        {target && <button className="btn ghost" onClick={() => setTarget("")}>Показать все платежи</button>}
      </div>
      <p className="muted">Вариантов: {rows.length}. Один платёж может встретиться несколько раз. Разница = свободная сумма минус ожидаемая.</p>
      {rows.slice(0, limit).map(r => <div className="card" key={r.tx + r.id}>
        {payment(r, r.bank_amount)}
        <div><Link to={"/finance?tab=calendar&open=" + r.id}>{r.client} · {r.source.number} · {r.title}</Link> · долг {fmtMoney(r.remaining, r.currency)}</div>
        <div>{r.match_reason}{r.intermediary && " · ИНН " + r.intermediary}
          {r.unit && " · ЦБ РФ на дату оплаты: " + r.unit + " ₽ за 1 " + r.currency}{r.stated && " · в назначении: " + r.stated}
          {r.difference !== null && " · разница: " + fmtMoney(r.difference, r.tx_currency)}</div>
        {r.mark && <Link to={"/finance?tab=operations&tx=" + r.mark}>Временная отметка</Link>}
        {r.actionable ? <button className="btn secondary" disabled={busy} onClick={() => confirmSettlement(r)}>{r.mark ? "Заменить отметку" : "Разнести платёж"}</button>
          : <div className="muted">{r.warning || "Проверьте сумму вручную"}</div>}
      </div>)}
      {rows.length > limit && <button className="btn ghost" onClick={() => setLimit(limit + 30)}>Ещё варианты</button>}
    </>}
  </details>;
}
