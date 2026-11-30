import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { confirmLeave } from "../unsaved";
import Ico from "./Ico";

/** D-214: общий поиск (Ctrl+K / ⌘K или кнопка в шапке нового вида). Права проверяет сервер — здесь только показ и переход. */
type Item = { id: string; title: string; sub: string; url: string };
type Group = { key: string; title: string; items: Item[] };

export default function GlobalSearch() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [groups, setGroups] = useState<Group[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [cur, setCur] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const back = useRef<HTMLElement | null>(null);
  const nav = useNavigate();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // по коду клавиши — работает и на русской раскладке (там на этой клавише «л»)
      if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.code === "KeyK" || e.key.toLowerCase() === "k")) {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (open) {
      back.current = document.activeElement as HTMLElement | null;
      setTimeout(() => input.current?.focus(), 0);
    } else {
      back.current?.focus?.();
    }
  }, [open]);

  useEffect(() => {
    const s = q.trim();
    if (!open || s.length < 2) { setGroups([]); setErr(""); setBusy(false); return; }
    let live = true;
    setBusy(true);
    const t = setTimeout(() => {
      api.get<{ groups: Group[] }>(`/api/search?q=${encodeURIComponent(s)}`)
        .then((r) => { if (live) { setGroups(r.groups); setCur(0); setErr(""); } })
        .catch(() => { if (live) setErr("Поиск сейчас недоступен — попробуйте ещё раз"); })
        .finally(() => { if (live) setBusy(false); });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [q, open]);

  const flat = groups.flatMap((g) => g.items);
  const close = () => { setOpen(false); setQ(""); setGroups([]); };
  const go = async (it: Item) => { close(); if (await confirmLeave()) nav(it.url); };   // D-215: несохранённые правки

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); setCur((c) => Math.min(c + 1, flat.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setCur((c) => Math.max(c - 1, 0)); }
    else if (e.key === "Enter" && flat[cur]) { e.preventDefault(); go(flat[cur]); }
  };

  const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
  let n = -1;
  return (
    <>
      <button type="button" className="gs-open" onClick={() => setOpen(true)} aria-label="Поиск по системе" title="Поиск по системе">
        <Ico name="search" size={16} /><span className="gs-open-text">Поиск</span><kbd className="gs-kbd">{isMac ? "⌘K" : "Ctrl K"}</kbd>
      </button>
      {open && (
        <div className="gs-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
          <div className="gs-panel" role="dialog" aria-modal="true" aria-label="Поиск по системе" onKeyDown={onKey}>
            <div className="gs-head">
            <input ref={input} className="gs-input" value={q} onChange={(e) => setQ(e.target.value)} role="combobox" aria-expanded={flat.length > 0}
                   aria-controls="gs-list" aria-activedescendant={flat[cur] ? `gs-${cur}` : undefined}
                   placeholder="Номер сделки, клиент, ИНН, зав. №, артикул, наряд, приказ, сотрудник…" aria-label="Что найти" />
              <button type="button" className="gs-close" onClick={close} aria-label="Закрыть поиск">✕</button>
            </div>
            <div className="gs-body" id="gs-list" role="listbox" aria-label="Найдено">
              {q.trim().length < 2 && <div className="gs-hint">Введите хотя бы два символа. ↑ ↓ — выбор, Enter — открыть, Esc — закрыть.</div>}
              {q.trim().length >= 2 && busy && flat.length === 0 && <div className="gs-hint">Ищу…</div>}
              {err && <div className="gs-hint gs-err" role="alert">{err}</div>}
              {q.trim().length >= 2 && !busy && !err && flat.length === 0 && <div className="gs-hint">Ничего не найдено среди доступных вам разделов.</div>}
              {groups.map((g) => (
                <div key={g.key} className="gs-group" role="group" aria-label={g.title}>
                  <div className="gs-group-title">{g.title}</div>
                  {g.items.map((it) => {
                    n += 1;
                    const i = n;
                    return (
                      <div key={`${g.key}-${it.id}`} id={`gs-${i}`} role="option" aria-selected={i === cur}
                           className={`gs-item${i === cur ? " active" : ""}`} onMouseEnter={() => setCur(i)} onMouseDown={(e) => { e.preventDefault(); go(it); }}>
                        <span className="gs-item-title">{it.title}</span>
                        {it.sub && <span className="gs-item-sub">{it.sub}</span>}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
