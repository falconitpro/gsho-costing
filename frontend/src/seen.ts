/** D-225: «что изменилось с прошлого визита» — отметка времени и состояния экрана в браузере сотрудника (только новый вид).
 *  Первое посещение ничего не подсвечивает. Данные о сделках не хранятся — только время визита и этапы по номерам строк. */
const P = "gsho.seen.";

export function readSeen<T>(key: string): T | null {
  try { const v = localStorage.getItem(P + key); return v ? (JSON.parse(v) as T) : null; } catch { return null; }
}

export function writeSeen(key: string, v: unknown): void {
  try { localStorage.setItem(P + key, JSON.stringify(v)); } catch { /* приватный режим — без подсветки */ }
}

/** Изменилось ли после прошлого визита (since — ISO-время прошлого визита). */
export function changedSince(updatedAt: string | null | undefined, since: string | null): boolean {
  if (!since || !updatedAt) return false;
  const a = Date.parse(updatedAt), b = Date.parse(since);
  return Number.isFinite(a) && Number.isFinite(b) && a > b;
}
