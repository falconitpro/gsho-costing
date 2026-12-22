import { useRef, useState } from "react";
import { api } from "../../api";

/** D-261: загрузка поставленного парка из Excel — шаблон, проверка без записи, затем загрузка исправных строк. */
type Row = { row: number; ok: boolean; errors: string[]; warnings: string[]; client?: string; machine?: string; serial?: string; catalog?: boolean };
type Report = { apply: boolean; file_hash: string; total: number; ok: number; errors: number; created: number; with_warnings: number; rows: Row[] };

export default function FleetImport({ onClose, onDone }: { onClose: () => void; onDone: (created: number) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [rep, setRep] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [onlyBad, setOnlyBad] = useState(true);
  const ref = useRef<HTMLInputElement>(null);
  const send = async (apply: boolean) => {
    if (!file) return;
    setBusy(true); setErr("");
    try {
      const r = await api.upload<Report>("/api/fleet/import", file, { apply: String(apply), expected_hash: apply ? rep?.file_hash || "" : "" });
      setRep(r);
      if (apply) onDone(r.created);
    } catch (e) { setErr(String((e as Error).message || e)); }
    finally { setBusy(false); }
  };
  const rows = rep ? rep.rows.filter((x) => !onlyBad || !x.ok || x.warnings.length) : [];
  return (
    <section className="card fi-card" aria-label="Загрузка парка из Excel">
      <h2>Загрузка парка из Excel</h2>
      <ol className="fi-steps">
        <li>Скачайте <button className="btn ghost fi-tpl" onClick={() => api.download("/api/fleet/import/template", "Парк_шаблон.xlsx").catch((e) => setErr((e as Error).message))}>шаблон</button> и заполните: одна строка — одна машина.</li>
        <li>Нажмите «Проверить» — CRM покажет ошибки по строкам и ничего не запишет.</li>
        <li>Исправьте файл или загрузите только исправные строки. Новых клиентов загрузка не заводит, машины с заводским номером, который уже есть в парке, пропускает. Повтор того же исходного файла не создаёт новые паспорта, даже если номера нет.</li>
      </ol>
      <div className="row">
        <input ref={ref} type="file" accept=".xlsx,.xlsm" aria-label="Файл Excel" onChange={(e) => { setFile(e.target.files?.[0] || null); setRep(null); }} />
        <button className="btn primary" disabled={!file || busy} onClick={() => send(false)}>{busy && !rep ? "Проверяем…" : "Проверить"}</button>
        <button className="btn ghost" onClick={onClose}>Закрыть</button>
      </div>
      {err && <div className="alert error" role="alert">{err}</div>}
      {rep && (
        <>
          <div className={"alert " + (rep.apply ? "ok" : rep.errors ? "warn" : "info")} role="status">
            {rep.apply
              ? <>Загружено машин: <b>{rep.created}</b> из {rep.total}. Условия гарантии помечены «не сверены с договором» — сверьте в карточках.</>
              : <>Строк: <b>{rep.total}</b> · готово к загрузке: <b>{rep.ok}</b>{rep.with_warnings ? ` (с замечаниями: ${rep.with_warnings})` : ""} · с ошибками: <b>{rep.errors}</b>. Пока ничего не записано.</>}
          </div>
          {!rep.apply && rep.ok > 0 && (
            <div className="row">
              <button className="btn primary" disabled={busy} onClick={() => send(true)}>{busy ? "Загружаем…" : `Загрузить ${rep.ok} ${rep.errors ? "исправных строк" : "строк"}`}</button>
              {rep.errors > 0 && <span className="muted">Строки с ошибками будут пропущены — их можно исправить и загрузить тем же файлом позже.</span>}
            </div>)}
          <label className="fi-only"><input type="checkbox" checked={onlyBad} onChange={(e) => setOnlyBad(e.target.checked)} /> только строки с ошибками и замечаниями</label>
          {rows.length > 0 && (
            <div className="pf-table-wrap"><table className="mp-plan fi-tbl">
              <thead><tr><th>Строка</th><th>Машина</th><th>Клиент</th><th>Итог</th></tr></thead>
              <tbody>{rows.map((x) => (
                <tr key={x.row} className={x.ok ? "" : "fi-bad"}>
                  <td>{x.row}</td>
                  <td>{x.machine || "—"}{x.serial && <div className="muted">№ {x.serial}</div>}{x.ok && !x.catalog && <div className="muted">нет в каталоге ГШО — заведётся как «другой производитель»</div>}</td>
                  <td>{x.client || "—"}</td>
                  <td>{x.ok ? (rep.apply ? "загружена" : "готова") : "не загружается"}
                    {x.errors.map((e, i) => <div key={"e" + i} className="fi-err">{e}</div>)}
                    {x.warnings.map((w, i) => <div key={"w" + i} className="muted">{w}</div>)}</td>
                </tr>))}</tbody>
            </table></div>)}
        </>)}
    </section>);
}
