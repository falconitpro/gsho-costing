import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate } from "../api";

// D-336: переписка клиента из канцелярии — входящие и ответы (только письма, которые пользователь видит)
type Letter = { id: string; kind: "in" | "out"; number: string; reg_date: string | null; status: string; status_title: string; subject: string;
  sender_number: string; sender_date: string | null; contact: string; reply_to_id: string | null; reply_to_number: string; overdue: boolean };

const plural = (n: number) => n % 10 === 1 && n % 100 !== 11 ? "письмо" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "письма" : "писем";

export default function ClientLetters({ clientId }: { clientId: string }) {
  const [items, setItems] = useState<Letter[] | null>(null);
  useEffect(() => {
    setItems(null);
    api.get<{ items: Letter[] }>(`/api/office/clients/${clientId}/docs`).then((r) => setItems(r.items)).catch(() => setItems([]));
  }, [clientId]);
  if (!items || !items.length) return null;
  const open = items.filter((x) => x.kind === "in" && ["registered", "review", "assigned", "in_work"].includes(x.status)).length;
  return (
    <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: "pointer", fontWeight: 600 }}>Переписка <span className="muted" style={{ fontWeight: 400, fontSize: 12 }}>· {items.length} {plural(items.length)}{open ? `, в работе ${open}` : ""}</span></summary>
      <table style={{ fontSize: 13, marginTop: 6 }}><thead><tr><th>Дата</th><th>Номер</th><th>Тема</th><th>Контакт</th><th>Статус</th></tr></thead>
        <tbody>{items.map((x) => (
          <tr key={x.id}>
            <td>{x.reg_date ? fmtDate(x.reg_date) : "—"}</td>
            <td><Link to={`/office?t=${x.kind}&doc=${x.id}`}>{x.number || "черновик"}</Link> <span className="muted">{x.kind === "in" ? "вх." : "исх."}</span>
              {x.kind === "in" && x.sender_number && <div className="muted">их № {x.sender_number}{x.sender_date ? ` от ${fmtDate(x.sender_date)}` : ""}</div>}
              {x.reply_to_number && <div className="muted">ответ на {x.reply_to_number}</div>}</td>
            <td>{x.subject}</td>
            <td>{x.contact}</td>
            <td className={x.overdue ? "txt-bad" : ""}>{x.status_title}{x.overdue ? " · просрочено" : ""}</td>
          </tr>))}</tbody></table>
    </details>
  );
}
