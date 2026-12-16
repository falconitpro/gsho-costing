import { api, fmtDate, fmtRub } from "../api";

/** D-329: кто выиграл торги. Выбор из цен конкурентов сделки (цена, марка и модель фиксируются в итоге),
 *  ручной ввод (конкурент, необязательный ИНН, марка, модель, цена) или «победитель неизвестен».
 *  Цены видят и вводят только КД и ЗГД; менеджер выбирает из списка без цен — цену копирует сервер. */
export type WinnerOffer = { id: string; competitor: string; inn: string; brand: string; model: string; equipment: string; qty: number; on: string; source: string;
  amount?: number; currency?: string; vat_included?: boolean; rub_net?: number };
export type WinnerRefs = { offers: WinnerOffer[]; competitors: { name: string; inn: string }[]; models: { brand: string; model: string; ours: boolean }[]; can_price: boolean };
export type Winner = { mode: "" | "offer" | "manual" | "unknown"; offer_id: string; competitor: string; inn: string; brand: string; model: string;
  amount: string; currency: string; vat_included: boolean; final_amount: string };
export type WinnerSaved = Partial<Omit<Winner, "amount" | "final_amount">> & { amount?: number; final_amount?: number; on?: string; equipment?: string };

export const emptyWinner = (): Winner => ({ mode: "", offer_id: "", competitor: "", inn: "", brand: "", model: "", amount: "", currency: "RUB", vat_included: true, final_amount: "" });
const CURS = ["RUB", "CNY", "USD", "EUR"];
const num = (v: string) => (v.trim() ? Number(v.replace(",", ".").replace(/\s/g, "")) : null);

export function winnerOk(w: Winner): boolean {
  if (w.mode === "unknown") return true;
  if (w.mode === "offer") return !!w.offer_id;
  if (w.mode === "manual") return !!(w.competitor.trim() || w.inn.trim());
  return false;
}

export function winnerBody(w: Winner) {
  if (!w.mode) return undefined;
  if (w.mode === "unknown") return { mode: "unknown" };
  const final_amount = num(w.final_amount);
  if (w.mode === "offer") return { mode: "offer", offer_id: w.offer_id, final_amount };
  return { mode: "manual", competitor: w.competitor.trim(), inn: w.inn.trim(), brand: w.brand.trim(), model: w.model.trim(),
    amount: num(w.amount), currency: w.currency, vat_included: w.vat_included, final_amount };
}

export const offerTitle = (o: WinnerOffer) => [o.competitor || "название неизвестно", [o.brand, o.model].filter(Boolean).join(" ") || o.equipment,
  o.amount != null ? `${fmtRub(o.amount)} ${o.currency} ${o.vat_included ? "с НДС" : "без НДС"}` : "", fmtDate(o.on)].filter(Boolean).join(" · ");

/** Короткая строка о сохранённом победителе (для итога и проигранных позиций). */
export function winnerText(w?: WinnerSaved | null): string {
  if (!w || !w.mode) return "";
  if (w.mode === "unknown") return "победитель неизвестен";
  const price = w.final_amount ?? w.amount;
  return [w.competitor || "название неизвестно", w.inn ? `ИНН ${w.inn}` : "", [w.brand, w.model].filter(Boolean).join(" "),
    price != null ? `${fmtRub(price)} ${w.currency || ""}${w.vat_included ? " с НДС" : " без НДС"}${w.final_amount != null ? " (итоговая)" : ""}` : ""].filter(Boolean).join(" · ");
}

export default function WinnerPicker({ refs, value, onChange, compact, idp }: { refs: WinnerRefs; value: Winner; onChange: (w: Winner) => void; compact?: boolean; idp: string }) {
  const set = (p: Partial<Winner>) => onChange({ ...value, ...p });
  const brands = [...new Set(refs.models.map((m) => m.brand))];
  const models = refs.models.filter((m) => !value.brand.trim() || m.brand.toLowerCase() === value.brand.trim().toLowerCase());
  const chosen = refs.offers.find((o) => o.id === value.offer_id);
  const pickCompetitor = (name: string) => {
    const c = refs.competitors.find((x) => x.name.toLowerCase() === name.trim().toLowerCase());
    set({ competitor: name, inn: c?.inn && !value.inn ? c.inn : value.inn });
  };
  async function lookup() {
    try {
      const r = await api.get<{ existing: { name: string } | null; results: { name: string }[] }>(`/api/competitors/lookup?inn=${encodeURIComponent(value.inn.trim())}`);
      const name = r.existing?.name || r.results[0]?.name;
      if (name) set({ competitor: name });
    } catch { /* сообщение об ошибке — при сохранении; поиск по ИНН необязателен */ }
  }
  return (
    <div className={compact ? "wp wp-compact" : "wp"}>
      <div className="wp-modes" role="radiogroup" aria-label="Кто выиграл">
        {!compact && <span className="muted">Кто выиграл:</span>}
        <label><input type="radio" name={idp} checked={value.mode === "offer"} disabled={!refs.offers.length} onChange={() => set({ mode: "offer" })} /> из конкурентов сделки ({refs.offers.length})</label>
        <label><input type="radio" name={idp} checked={value.mode === "manual"} onChange={() => set({ mode: "manual" })} /> вручную</label>
        <label><input type="radio" name={idp} checked={value.mode === "unknown"} onChange={() => set({ mode: "unknown" })} /> неизвестен</label>
        {value.mode ? <button type="button" className="linkbtn" onClick={() => onChange(emptyWinner())}>не указывать</button> : <span className="muted">необязательно</span>}
      </div>
      {value.mode === "offer" && <div className="oc-line">
        <select className="wp-offer" value={value.offer_id} onChange={(e) => set({ offer_id: e.target.value })} aria-label="предложение победителя">
          <option value="">— выберите предложение —</option>
          {refs.offers.map((o) => <option key={o.id} value={o.id}>{offerTitle(o)}</option>)}</select>
        {refs.can_price && <input className="oc-price" placeholder="итоговая цена, если другая" value={value.final_amount} onChange={(e) => set({ final_amount: e.target.value })}
          title="цена победы после переторжки — в той же валюте и с тем же НДС, что предложение" />}
        {refs.can_price && chosen?.currency && <span className="muted">{chosen.currency} {chosen.vat_included ? "с НДС" : "без НДС"}</span>}
        {chosen && !refs.can_price && <span className="muted">цена зафиксируется из записи КД / ЗГД</span>}
      </div>}
      {value.mode === "manual" && <div className="oc-line">
        <input className="oc-name" list={`${idp}-c`} placeholder="конкурент-победитель" value={value.competitor} onChange={(e) => pickCompetitor(e.target.value)} />
        <datalist id={`${idp}-c`}>{refs.competitors.map((c) => <option key={c.name} value={c.name}>{c.inn ? `ИНН ${c.inn}` : ""}</option>)}</datalist>
        <input className="wp-inn" inputMode="numeric" placeholder="ИНН (необязательно)" value={value.inn} onChange={(e) => set({ inn: e.target.value.replace(/\D/g, "").slice(0, 12) })} />
        {refs.can_price && value.inn.length >= 10 && <button type="button" className="linkbtn" onClick={lookup}>найти по ИНН</button>}
        <input className="wp-brand" list={`${idp}-b`} placeholder="марка" value={value.brand} onChange={(e) => set({ brand: e.target.value })} />
        <datalist id={`${idp}-b`}>{brands.map((b) => <option key={b} value={b} />)}</datalist>
        <input className="wp-model" list={`${idp}-m`} placeholder="модель" value={value.model} onChange={(e) => set({ model: e.target.value })} />
        <datalist id={`${idp}-m`}>{models.map((m) => <option key={m.brand + m.model} value={m.model}>{m.brand}</option>)}</datalist>
        {refs.can_price && <>
          <input className="oc-price" placeholder="цена победителя" value={value.amount} onChange={(e) => set({ amount: e.target.value })} />
          <select value={value.currency} onChange={(e) => set({ currency: e.target.value })} aria-label="валюта">{CURS.map((c) => <option key={c}>{c}</option>)}</select>
          <select value={value.vat_included ? "gross" : "net"} onChange={(e) => set({ vat_included: e.target.value === "gross" })} aria-label="НДС">
            <option value="gross">с НДС</option><option value="net">без НДС</option></select></>}
      </div>}
    </div>
  );
}
