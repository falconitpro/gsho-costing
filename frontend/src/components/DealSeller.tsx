/** Продавец клиенту в сделке — компания группы. По умолчанию — основная компания; менять могут ФД, ЗГД, КД до подписания договора с клиентом. */
import { useState } from "react";
import { api } from "../api";
import { askAlert, askConfirm } from "./Dialogs";

export type Seller = { id: string | null; name: string; is_default: boolean; can_change: boolean; locked: string; options: { id: string; name: string; is_default: boolean }[] };

export default function DealSeller({ dealId, seller, onSaved }: { dealId: string; seller?: Seller; onSaved: () => void }) {
  const [busy, setBusy] = useState(false);
  if (!seller || !seller.id) return null;
  if (!seller.can_change || seller.options.length < 2)
    return <span className="dsel" title={seller.locked ? `изменить нельзя: ${seller.locked}` : "продавец клиенту — компания группы"}> · продавец {seller.name}</span>;
  const change = async (id: string) => {
    const to = seller.options.find((o) => o.id === id);
    if (!to || id === seller.id) return;
    if (!(await askConfirm(`Продавцом по сделке станет «${to.name}». КП, договор с клиентом, закупка и финансы пойдут от её имени. Продолжить?`))) return;
    setBusy(true);
    try {
      const r = await api.patch<{ warning: string | null }>(`/api/deals/${dealId}/seller`, { entity_id: id });
      if (r.warning) void askAlert(r.warning);
      onSaved();
    } catch (e) { void askAlert((e as Error).message); } finally { setBusy(false); }
  };
  return <label className="dsel"> · продавец{" "}
    <select aria-label="Продавец по сделке" value={seller.id} disabled={busy} onChange={(e) => change(e.target.value)}>
      {seller.options.map((o) => <option key={o.id} value={o.id}>{o.name}{o.is_default ? " (по умолчанию)" : ""}</option>)}</select></label>;
}
