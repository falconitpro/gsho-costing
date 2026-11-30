import { isNewUi } from "./uiMode";

/** D-224: короткие сообщения об итоге действия («Сохранено», «Скрыто» + «Отменить») — только в новом виде.
 *  Модуль без React: любой экран вызывает toast(...), показывает их <Toaster/> в оболочке нового вида. */
export type Toast = { id: number; text: string; undo?: () => Promise<unknown> | void; tone?: "ok" | "err" };
type Listener = (list: Toast[]) => void;

let seq = 0;
let list: Toast[] = [];
const listeners = new Set<Listener>();
const emit = () => listeners.forEach((l) => l(list));

export function dismissToast(id: number) {
  list = list.filter((t) => t.id !== id);
  emit();
}

/** Показать сообщение. С undo живёт 7 с, без — 3,5 с; одновременно не больше трёх. */
export function toast(text: string, opts: { undo?: Toast["undo"]; tone?: Toast["tone"] } = {}): number {
  const t: Toast = { id: ++seq, text, ...opts };
  list = [...list.slice(-2), t];
  emit();
  setTimeout(() => dismissToast(t.id), opts.undo ? 7000 : 3500);
  return t.id;
}

export function subscribeToasts(l: Listener): () => void {
  listeners.add(l);
  l(list);
  return () => { listeners.delete(l); };
}

/** Итог сохранения: в новом виде — всплывающее сообщение, в прежнем — как было (строка сообщения экрана). */
export function notifySaved(fallback: (text: string) => void, text = "Сохранено") {
  if (isNewUi()) toast(text); else fallback(text);
}
