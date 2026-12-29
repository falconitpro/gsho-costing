import { api } from "../../api";

/** D-347: данные и фильтры страницы «Операции». Состояние живёт в адресе: ссылку можно отправить, «назад» возвращает прежний отбор. */
export type Money = { currency: string; in: string; out: string; net: string; n_in: number; n_out: number };
export type Group = { key: string; title: string; count: number; totals: Money[]; inn?: string; url?: string };
export type Category = { code: string; title: string; direction: "in" | "out" | "any"; internal: boolean; budget: boolean };
export type Summary = { count: number; not_counted: number; currency: string; totals: Money[]; hidden: { count: number; totals: Money[] };
  series: { step: "day" | "week" | "month"; currency: string; points: { from: string; to: string; in: string; out: string }[] };
  categories: Group[]; counterparties: Group[]; counterparties_total: number; accounts: Group[]; catalog: Category[] };
export type Op = { id: string; on: string; account_id: string | null; account_title: string; direction: "in" | "out"; amount: string; currency: string; party: string; cp_key: string; purpose: string;
  party_inn: string; counterparty: { kind: string; url: string; name: string } | null; category: { code: string; title: string; how: "manual" | "rule" | "auto" }; internal: boolean; can_remember: boolean;
  status: "draft" | "needs_reconciliation" | "posted" | "reversed"; origin_type: string; withdrawn: boolean; unallocated: string; allocated: string; external_ref: string;
  contract: { id: string; number: string; cp_number: string; unconfirmed: boolean; url: string } | null };
export type OpList = { total: number; items: Op[]; days: Record<string, Money[]>; can_edit: boolean; can_categorize: boolean; can_turnover: boolean };
export type View = { id: string; title: string; query: string };
export type Go = (p: Record<string, string | null>) => void;

export type Period = { kind: "month" | "quarter" | "half" | "year" | "all" | "range"; from: string; to: string };
const iso = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d)).toISOString().slice(0, 10);
const MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];
export const MONTHS_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

/** Месяц, квартал, полугодие или год, в который попадает дата. */
export function span(kind: "month" | "quarter" | "half" | "year", at: string): Period {
  const y = Number(at.slice(0, 4)), m = Number(at.slice(5, 7)) - 1;
  if (kind === "year") return { kind, from: iso(y, 0, 1), to: iso(y, 11, 31) };
  const n = kind === "month" ? 1 : kind === "half" ? 6 : 3, a = m - (m % n);
  return { kind, from: iso(y, a, 1), to: iso(y, a + n, 0) };
}
export function shift(p: Period, step: number): Period {
  if (p.kind === "all" || p.kind === "range") return p;
  const y = Number(p.from.slice(0, 4)), m = Number(p.from.slice(5, 7)) - 1;
  return span(p.kind, iso(y, m + step * (p.kind === "year" ? 12 : p.kind === "half" ? 6 : p.kind === "quarter" ? 3 : 1), 1));
}
export function periodOf(sp: URLSearchParams, today: string): Period {
  const k = sp.get("per");
  if (k === "all") return { kind: "all", from: "", to: "" };
  if (k === "range") return { kind: "range", from: sp.get("since") || "", to: sp.get("till") || "" };
  if (k === "month" || k === "quarter" || k === "half" || k === "year") return span(k, sp.get("since") || today);
  // ссылка «неразнесённые», «на сверке» — без периода: показать всё, иначе старые записи не видны
  if (["unallocated", "tx_status", "origin", "withdrawn", "cpk"].some((x) => sp.get(x))) return { kind: "all", from: "", to: "" };
  return span("year", today);
}
export const ru = (d: string) => d.split("-").reverse().join(".");
export const periodText = (p: Period) => p.kind === "all" ? "всё время" : p.kind === "year" ? `${p.from.slice(0, 4)} год`
  : p.kind === "quarter" ? `${Math.floor((Number(p.from.slice(5, 7)) - 1) / 3) + 1} квартал ${p.from.slice(0, 4)}`
    : p.kind === "half" ? `${p.from.slice(5, 7) === "01" ? 1 : 2} полугодие ${p.from.slice(0, 4)}` : p.kind === "month" ? `${MONTHS[Number(p.from.slice(5, 7)) - 1]} ${p.from.slice(0, 4)}` : `${p.from ? ru(p.from) : "…"} – ${p.to ? ru(p.to) : "…"}`;

/** Адресная строка → параметры сервера. */
const PAIRS: [string, string][] = [["account", "account_id"], ["flow", "direction"], ["ccy", "currency"], ["find", "search"], ["article", "category"], ["cpk", "cp_key"], ["cpt", "cp_kind"],
  ["withc", "contract"], ["doc", "contract_id"], ["smin", "amount_min"], ["smax", "amount_max"], ["tx_status", "status"], ["origin", "origin"]];
export const FILTER_KEYS = [...PAIRS.map(([k]) => k), "unallocated", "withdrawn", "own"];
export const VIEW_KEYS = [...FILTER_KEYS, "per", "since", "till", "by"];
export function toQuery(sp: URLSearchParams, p: Period): URLSearchParams {
  const q = new URLSearchParams();
  PAIRS.forEach(([a, b]) => { const v = sp.get(a); if (v) q.set(b, v); });
  if (p.from) q.set("date_from", p.from);
  if (p.to) q.set("date_to", p.to);
  if (sp.get("unallocated") === "1") q.set("unallocated", "true");
  if (sp.get("withdrawn") === "1") q.set("include_withdrawn", "true");
  q.set("internal", sp.get("own") === "only" ? "only" : sp.get("own") === "1" || sp.get("tx_status") || sp.get("origin") ? "show" : "auto");
  return q;
}
const URL_ = "/api/finance/transactions";
export const loadSummary = (q: URLSearchParams) => api.get<Summary>(`${URL_}/summary?${q}`);
export const loadOps = (q: URLSearchParams, offset: number, limit = 100) => { const p = new URLSearchParams(q); p.set("offset", String(offset)); p.set("limit", String(limit)); return api.get<OpList>(`${URL_}?${p}`); };
export const setCategory = (q: URLSearchParams, body: { ids?: string[]; all?: boolean; expected?: number; code: string; remember: boolean }) => api.post<{ assigned: number }>(`${URL_}/category?${q}`, body);
export const exportOps = (q: URLSearchParams) => api.download(`${URL_}/export?${q}`);

const SIGN: Record<string, string> = { RUB: "₽", USD: "$", EUR: "€" };
export const cur = (c: string) => SIGN[c] || c;
/** «12,3 млн» — для графиков; точная сумма — в подсказке и в списке. */
export const short = (v: string | number) => {
  const n = Math.abs(Number(v));
  const f = (x: number, d: number) => x.toLocaleString("ru-RU", { maximumFractionDigits: d });
  return n >= 1e9 ? `${f(n / 1e9, 2)} млрд` : n >= 1e6 ? `${f(n / 1e6, 1)} млн` : n >= 1e3 ? `${f(n / 1e3, 0)} тыс.` : f(n, 0);
};
