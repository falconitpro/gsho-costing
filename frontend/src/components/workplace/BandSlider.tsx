import { Children, useCallback, useEffect, useRef, useState, type ReactNode } from "react";

/** D-311: лента «Решить сегодня» — карточки листаются: на компьютере стрелками ‹ › и клавишами ←/→, на телефоне свайпом
 * (прокрутка с привязкой к карточке). Стрелки и счётчик появляются, только если карточки не помещаются. */
export default function BandSlider({ children, label, head }: { children: ReactNode; label: string; head: ReactNode }) {
  const track = useRef<HTMLDivElement>(null);
  const items = Children.toArray(children);
  const total = items.length;
  const [view, setView] = useState({ first: 1, last: total, start: true, end: true });

  const measure = useCallback(() => {
    const el = track.current;
    if (!el) return;
    const cards = Array.from(el.children) as HTMLElement[];
    const left = el.scrollLeft, right = left + el.clientWidth;
    let first = 0, last = 0;
    cards.forEach((c, i) => {
      const a = c.offsetLeft, b = a + c.offsetWidth;
      if (a >= left - 2 && b <= right + 2) { if (!first) first = i + 1; last = i + 1; }
    });
    if (!first) { first = 1; last = 1; }
    setView({ first, last, start: left <= 2, end: left + el.clientWidth >= el.scrollWidth - 2 });
  }, []);

  useEffect(() => {
    measure();
    const el = track.current;
    if (!el) return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [measure, total]);

  const go = (dir: 1 | -1) => {
    const el = track.current;
    if (!el) return;
    const card = el.children[0] as HTMLElement | undefined;
    const gap = parseFloat(getComputedStyle(el).columnGap || "0") || 0;
    el.scrollBy({ left: dir * ((card?.offsetWidth || el.clientWidth) + gap), behavior: "smooth" });
  };

  const fits = view.start && view.end;
  return (
    <>
      <div className="wpx-band-h">{head}
      {!fits && (
        <div className="wpx-slider-nav">
          <span className="wpx-slider-pos" aria-live="polite">{view.first === view.last ? view.first : `${view.first}–${view.last}`} из {total}</span>
          <button type="button" className="wpx-slider-btn" onClick={() => go(-1)} disabled={view.start} aria-label="Предыдущие">‹</button>
          <button type="button" className="wpx-slider-btn" onClick={() => go(1)} disabled={view.end} aria-label="Следующие">›</button>
        </div>)}
      </div>
      <div ref={track} className="wpx-slider-track" role="region" aria-roledescription="лента" aria-label={label} tabIndex={0}
        onScroll={measure}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === "ArrowRight") { e.preventDefault(); go(1); }
          if (e.key === "ArrowLeft") { e.preventDefault(); go(-1); }
        }}>
        {items}
      </div>
    </>);
}
