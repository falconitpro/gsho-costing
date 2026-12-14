import { useState } from "react";
import { api, fmtRub } from "../api";
import type { Deal, LocalOption, Me, Position } from "../types";
import { LocalOptionsBlock } from "./ImagesLocalOptions";

export function DirectorFields({deal, reload}: {deal: Deal; reload: () => void}) {
  const [error, setError] = useState("");
  const [service, setService] = useState(deal.service_flag);
  return <details><summary>Изменить данные сделки</summary>
    <form className="row" onSubmit={async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const data = Object.fromEntries(new FormData(form));
      try {
        await api.patch("/api/deals/" + deal.id, {...data, service_flag: service});
        setError(""); form.closest("details")?.removeAttribute("open"); reload();
      } catch (err) { setError((err as Error).message); }
    }}>
      <label className="f">Контактное лицо<input name="contact" defaultValue={deal.contact}/></label>
      <label className="f">Объект<input name="site" defaultValue={deal.site}/></label>
      <label className="f">Регион<input name="region" defaultValue={deal.region}/></label>
      <label className="f">Приоритет<select name="priority" defaultValue={deal.priority}>
        <option value="low">Низкий</option><option value="normal">Обычный</option><option value="medium">Средний</option>
        <option value="high">Высокий</option><option value="urgent">Срочный</option><option value="critical">Критический</option>
      </select></label>
      <label><input type="checkbox" checked={service} onChange={e => setService(e.target.checked)}/> Сервис до наработки</label>
      {service && <label className="f">Наработка, м·ч<input required type="number" min="100" max="100000" name="target_hours" defaultValue={deal.target_hours ?? ""}/></label>}
      <p className="muted">Изменение наработки потребует пересчёта ТО по зависимым позициям. Монтаж опций сохранится.</p>
      <button className="btn">Сохранить данные</button>
      {error && <p role="alert">{error}</p>}
    </form>
  </details>;
}

type Props = {dealId: string; position: Position; me: Me; reload: () => void; editable: boolean};
export function Installations({dealId, position, me, reload, editable}: Props) {
  const [adding, setAdding] = useState(false);
  const requested=new URLSearchParams(window.location.search).get("option");
  return <>
    <h3>Монтаж опций в России</h3>
    <p className="muted">Монтаж входит в «Доукомплектование в РФ». Не добавляйте его стоимость повторно в ПНР.</p>
    {!position.local_options?.length && <p>У позиции пока нет опций.</p>}
    {position.local_options?.slice().sort((a,b)=>Number(b.id===requested)-Number(a.id===requested)).map(o => <InstallationRow key={JSON.stringify([o.id,o.install_days,o.install_cost_rub,o.installer,o.install_stage,o.needs_install])}
      option={o} dealId={dealId} editable={editable} reload={reload}/>)}
    {editable && <button className="btn secondary" onClick={() => setAdding(!adding)}>{adding ? "Свернуть опции" : "Добавить опцию"}</button>}
    {editable && adding && <LocalOptionsBlock dealId={dealId} position={position} me={me} onChanged={() => { setAdding(false); reload(); }}/>}
  </>;
}

const who = (s: string) => s === "contractor" ? "Подрядчик" : "Сервис";
const when = (s: string) => s === "before_handover" ? "До передачи клиенту" : "Во время ПНР";
function InstallationRow({option: o, dealId, editable, reload}: Pick<Props,"dealId"|"editable"|"reload"> & {option: LocalOption}) {
  const [stage, setStage] = useState(o.install_stage);
  const [installer, setInstaller] = useState(o.installer);
  const [days, setDays] = useState(String(o.install_days));
  const [cost, setCost] = useState(String(o.install_cost_rub));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [active, setActive] = useState(o.needs_install);
  const before = o.needs_install ? [who(o.installer), when(o.install_stage), o.install_days + " дн.", fmtRub(o.install_cost_rub) + " RUB"].join(" · ") : "Монтаж не требуется";
  const after = [who(installer), when(stage), days + " дн.", fmtRub(Number(cost)) + " RUB"].join(" · ");
  return <section>
    <h4>{o.name} · {o.per_unit ? "на одну машину" : "на всю позицию"}{new URLSearchParams(window.location.search).get("option")===o.id?" · из задачи":""}</h4>
    {(!editable || !active) && <p>{before}</p>}
    {editable && !active && <button className="btn secondary" onClick={() => setActive(true)}>Указать монтаж</button>}
    {editable && active && <form onChange={() => setMessage("")} onSubmit={async e => {
      e.preventDefault(); setBusy(true);
      try {
        await api.put("/api/deals/" + dealId + "/positions/" + o.position_id + "/local-options/" + o.id + "/installation",
          {installer, install_stage: stage, install_days: Number(days), install_cost_rub: Number(cost)});
        setMessage("Оценка сохранена"); reload();
      } catch (err) { setMessage((err as Error).message); } finally { setBusy(false); }
    }}>
      <div className="row">
        <label className="f">Исполнитель<select value={installer} onChange={e => setInstaller(e.target.value)}>
          <option value="service">Сервис</option><option value="contractor">Подрядчик</option></select></label>
        <label className="f">Этап монтажа<select value={stage} onChange={e => setStage(e.target.value)}>
          <option value="during_commissioning">Во время ПНР</option><option value="before_handover">До передачи клиенту</option></select></label>
        <label className="f">Монтаж, дней<input type="number" min="0" max="36500" required value={days} onChange={e => setDays(e.target.value)}/></label>
        <label className="f">Монтаж без НДС, RUB<input type="number" min="0" step="0.01" required value={cost} onChange={e => setCost(e.target.value)}/></label>
      </div>
      {before !== after && days && cost && <p><span className="muted">Было: {before}</span><br/><strong>Стало: {after}</strong></p>}
      <p><button className="btn" disabled={busy}>{!Number(cost) && !Number(days) ? "Подтвердить 0 дней и 0 RUB" : "Сохранить оценку монтажа"}</button> <span role="status">{message}</span></p>
    </form>}
  </section>;
}
