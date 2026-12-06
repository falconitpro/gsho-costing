import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";
import { Loading } from "../States";

// D-175 (пакет A2, согласовано владельцем 26.11): «Последняя активность» — события по видимым сделкам (сервер: /api/workplace/activity).
// Не смешивается с задачами и поручениями; сумм и содержимого обсуждений нет.
// D-297: у ролей без реестра сделок сервер отдаёт свою ленту (наряды, документы, гарантия, кадры, выписки) и подпись scope.

type Item = { id: number | string; at: string; author: string; title: string; kind: string; deal_id: string; deal_number: string; client: string; url: string };
type Resp = { items: Item[]; next_before: string | null; scope?: string };

function when(iso: string): string {
  const d = new Date(iso);
  const msk = (x: Date) => x.toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow" });
  const today = new Date();
  const y = new Date(today.getTime() - 86400000);
  const hm = d.toLocaleTimeString("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit" });
  if (msk(d) === msk(today)) return `сегодня ${hm}`;
  if (msk(d) === msk(y)) return `вчера ${hm}`;
  return `${d.toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit" })} ${hm}`;
}

/** live (D-222, новый вид пульта ЗГД): заголовок «Что происходит», инициалы автора, обновление раз в минуту без перезагрузки. */
export default function RecentActivity({ limit = 8, live = false }: { limit?: number; live?: boolean }) {
  const [items, setItems] = useState<Item[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [fresh, setFresh] = useState<Set<number | string>>(new Set());   // D-224: только что пришедшие — подсвечены несколько секунд
  const [scope, setScope] = useState("по сделкам, которые вы видите");
  const load = (before?: string) => {
    setBusy(true);
    api.get<Resp>(`/api/workplace/activity?limit=${limit}${before ? `&before=${encodeURIComponent(before)}` : ""}`)
      .then((r) => { setItems((p) => (before && p ? [...p, ...r.items] : r.items)); setNext(r.next_before); if (r.scope) setScope(r.scope); })
      .catch((e) => setErr((e as Error).message)).finally(() => setBusy(false));
  };
  useEffect(() => {
    load();
    if (!live) return;
    const t = setInterval(() => { if (document.visibilityState === "visible") api.bg<Resp>(`/api/workplace/activity?limit=${limit}`).then((r) => setItems((p) => {
      if (!p) return r.items;
      const seen = new Set(p.map((x) => x.id));
      const nw = r.items.filter((x) => !seen.has(x.id));
      if (nw.length) { setFresh(new Set(nw.map((x) => x.id))); setTimeout(() => setFresh(new Set()), 6000); }
      return nw.length ? [...nw, ...p] : p;
    })).catch(() => undefined); }, 60000);
    return () => clearInterval(t);
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const ini = (who: string) => who.replace(/\(.*\)/, "").trim().split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "—";
  return (
    <section className="card wp-act" aria-label="Последняя активность">
      <div className="wp-exec-h"><h2>{live ? "Что происходит" : "Последняя активность"}</h2><span className="muted">{scope}</span>{live && <span className="wpx-live">обновляется само</span>}</div>
      {err ? <p className="muted">Не загрузилось: {err}</p> : items === null ? <Loading p /> : !items.length ? <p className="muted">Событий пока нет.</p> :
        <ol className="wp-act-list">{items.map((i) => (
          <li key={i.id} className={live ? `wpx-act${fresh.has(i.id) ? " wpx-fresh" : ""}` : undefined}>
            {live && <span className="wpx-ava" title={i.author}>{ini(i.author)}</span>}
            <time dateTime={i.at}>{when(i.at)}</time>
            <span className="wp-act-main"><Link to={i.url}>{i.title}</Link>
              <span className="muted">{[i.deal_number, i.client].filter(Boolean).join(" · ")}</span></span>
            <span className="wp-act-who">{i.author}</span>
          </li>))}</ol>}
      {next && items && <button type="button" className="btn ghost wp-act-more" disabled={busy} onClick={() => load(next)}>{busy ? "Загружаю…" : "Показать ещё"}</button>}
    </section>);
}
