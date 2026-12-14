import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Loading } from "./States";
import { PARTS_PAGE, PartsPager, type PartsPage } from "./PartsPager";

/** D-327: запчасти из каталога, применимые к конкретной машине (модель + серийный №), — с поиском и постранично.
 *  Используется в паспорте машины («Парк» → машина → «Запчасти по каталогу») и в «Запчасти → Парк машин». */
type Row = { id: string; article: string; name_ru: string; assembly: string; stock_total: number; status: string; status_title: string;
  serial_check?: boolean; serial_range?: string; seen_on?: string[] };
const TITLE: Record<string, string> = { confirmed: "подтверждено", replaced: "заменена", probable: "вероятно", unverified: "не подтверждено" };
const TONE: Record<string, string> = { confirmed: "ok", probable: "info", unverified: "warn", replaced: "" };

export default function MachineCatalogParts({ machineId, auto = true }: { machineId: string; auto?: boolean }) {
  const [d, setD] = useState<PartsPage<Row> | null>(null);
  const [q, setQ] = useState("");
  const [started, setStarted] = useState(auto);
  const [err, setErr] = useState("");
  const load = (offset = 0) => api.get<PartsPage<Row>>(`/api/parts/fleet/machines/${machineId}/parts?limit=${PARTS_PAGE}&offset=${offset}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ""}`)
    .then((r) => { setD(r); setErr(""); }).catch((e) => setErr((e as Error).message));
  useEffect(() => { if (started) load(0); }, [machineId, started]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!started) return <button className="btn ghost" onClick={() => setStarted(true)}>показать применимые</button>;
  if (err) return <div className="alert info">{err}</div>;
  if (!d) return <Loading />;
  return (
    <>
      <form className="row" onSubmit={(e) => { e.preventDefault(); load(0); }}>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Артикул, название, узел" aria-label="Поиск запчасти для машины" />
        <button className="btn ghost">Найти</button>
        <span className="muted">Найдено: {d.total}{d.by_status && Object.keys(d.by_status).length > 1
          ? ` (${Object.entries(d.by_status).map(([k, v]) => `${TITLE[k] || k} — ${v}`).join(", ")})` : ""}</span>
      </form>
      {d.items.length === 0 ? <p className="muted">В каталоге нет запчастей с применимостью к этой машине — её задают в карточке запчасти.</p> : (
        <table><thead><tr><th>Узел</th><th>Артикул</th><th>Наименование</th><th>Применимость</th><th className="num">Свободно</th></tr></thead>
          <tbody>{d.items.map((p) => (
            <tr key={p.id}><td>{p.assembly}</td><td><Link to={`/catalog?s=parts&part=${p.id}`}>{p.article}</Link></td><td>{p.name_ru}</td>
              <td><span className={`badge ${TONE[p.status] || ""}`}>{p.status_title}</span>
                {p.seen_on?.length ? <span className="muted"> есть на зав. № {p.seen_on.join(", ")} — сверьте</span>
                  : p.serial_check ? <span className="muted"> проверьте зав. № ({p.serial_range})</span> : null}</td>
              <td className="num">{p.stock_total}</td></tr>))}</tbody></table>)}
      <PartsPager total={d.total} offset={d.offset} limit={d.limit} onPage={load} />
    </>);
}
