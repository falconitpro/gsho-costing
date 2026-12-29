import { useEffect, useState } from "react";
import { api } from "../api";
export type RefItem = { kind: string; id: string; label: string; entity?: string };
export const names: Record<string, string> = {
  contract: "Договор",
  client: "Клиент",
  factory: "Завод",
  deal: "Сделка",
  claim: "Претензия",
};
export const base = "/api/office/work/lookup?";
const key = (r: RefItem) => r.kind + ":" + r.id;
export function LinkText({ r }: { r: RefItem }) {
  const urls: Record<string, string> = {
    contract: "/legal?tab=contracts&open=",
    claim: "/legal?tab=claims&open=",
    deal: "/deals/",
    client: "/legal?tab=counterparties&type=clients&client=",
  };
  return (
    <span>
      {names[r.kind]}:{" "}
      {urls[r.kind] ? (
        <a href={urls[r.kind] + r.id} target="_blank" rel="noreferrer">
          {r.label}
        </a>
      ) : (
        r.label
      )}
    </span>
  );
}
type Props = {
  links: RefItem[];
  change: (v: RefItem[]) => void;
  org: (id: string) => void;
  source: string;
  locked: boolean;
};
export function LinkEditor({ links, change, org, source, locked }: Props) {
  const [kind, setKind] = useState("contract");
  const [q, query] = useState("");
  const [rows, setRows] = useState<RefItem[]>([]);
  const [choices, options] = useState<RefItem[]>([]);
  const [err, note] = useState("");
  const [all, expand] = useState(false);
  const client = links.find((x) => x.kind === "client")?.id || "";
  const [pending, wait] = useState(false);
  const add = (a: RefItem[]) => change([...links, ...a.filter((x) => !links.some((y) => key(x) === key(y)))]);
  async function select(k: string, id: string) {
    wait(true);
    note("");
    try {
      const x = await api.get<{ links: RefItem[]; choices: RefItem[] }>(
        base + new URLSearchParams({ kind: k, oid: id }),
      );
      const entity = x.links[0]?.entity;
      if (entity && !locked && !links.some((l) => l.kind === "contract")) org(entity);
      add(x.links);
      options(x.choices);
      setRows([]);
      query("");
    } catch (e) {
      note(String(e));
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    if (source) {
      const [k, id] = source.split(":");
      void select(k, id);
    }
  }, [source]); // eslint-disable-line react-hooks/exhaustive-deps
  const search = () =>
    api
      .get<RefItem[]>(base + new URLSearchParams({ kind, q, client: all ? "" : client }))
      .then((items) => {
        setRows(items);
        note(items.length ? "" : "Ничего не найдено");
      })
      .catch((e) => note(e.message));
  return (
    <div className="office-box">
      <b>Связанные объекты</b> <span className="muted">Первый объект каждого вида считается основным</span>
      {links.map((r) => (
        <div className="row" key={key(r)}>
          <LinkText r={r} />
          {links.find((x) => x.kind === r.kind) !== r && (
            <button className="btn ghost" type="button" onClick={() => change([r, ...links.filter((x) => x !== r)])}>
              Основной
            </button>
          )}
          <button className="btn ghost" type="button" onClick={() => change(links.filter((x) => x !== r))}>
            Убрать
          </button>
        </div>
      ))}
      {choices
        .filter((r) => !links.some((x) => key(x) === key(r)))
        .map((r) => (
          <button key={key(r)} type="button" className="btn ghost" onClick={() => add([r])}>
            + {names[r.kind]}: {r.label}
          </button>
        ))}
      <div className="row">
        <select
          aria-label="Вид связи"
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setRows([]);
          }}
        >
          {Object.entries(names).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <input
          placeholder="Номер или название"
          value={q}
          onChange={(e) => query(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void search();
            }
          }}
        />
        {client && ["contract", "deal"].includes(kind) && (
          <label>
            <input type="checkbox" checked={all} onChange={(e) => expand(e.target.checked)} />
            Все клиенты
          </label>
        )}
        <button className="btn ghost" type="button" disabled={pending} onClick={search}>
          Найти
        </button>
      </div>
      {rows.map((r) => (
        <div key={key(r)}>
          <button type="button" disabled={pending} className="btn ghost" onClick={() => select(r.kind, r.id)}>
            + {r.label}
          </button>
        </div>
      ))}
      {err && <div role="alert">{err}</div>}
    </div>
  );
}
