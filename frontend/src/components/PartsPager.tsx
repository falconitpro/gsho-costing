/** D-327: листалка подбора запчастей к машине (у машин PAUS — до 2000 позиций). */
export type PartsPage<T> = { items: T[]; total: number; offset: number; limit: number; by_status?: Record<string, number> };

export const PARTS_PAGE = 100;

export function PartsPager({ total, offset, limit, onPage }: { total: number; offset: number; limit: number; onPage: (offset: number) => void }) {
  if (total <= limit) return null;
  const pages = Math.ceil(total / limit);
  const cur = Math.floor(offset / limit);
  return (
    <div className="row pc-pager" role="navigation" aria-label="Страницы запчастей">
      <span className="muted">{`${offset + 1}–${Math.min(offset + limit, total)} из ${total}`}</span>
      <button type="button" className="btn ghost" disabled={cur === 0} onClick={() => onPage(0)}>« первая</button>
      <button type="button" className="btn ghost" disabled={cur === 0} onClick={() => onPage((cur - 1) * limit)}>← назад</button>
      <span className="muted">{`стр. ${cur + 1} из ${pages}`}</span>
      <button type="button" className="btn ghost" disabled={cur + 1 >= pages} onClick={() => onPage((cur + 1) * limit)}>вперёд →</button>
      <button type="button" className="btn ghost" disabled={cur + 1 >= pages} onClick={() => onPage((pages - 1) * limit)}>последняя »</button>
    </div>);
}
