import { useEffect, useId, useRef } from "react";
import { askConfirm } from "./components/Dialogs";
import { isNewUi } from "./uiMode";

/** D-215: предупреждение о несохранённых изменениях (новый вид).
 *  Форма сообщает «есть правки» через useUnsaved / useFormGuard. Пока правки есть:
 *  - закрытие вкладки, обновление страницы, переход на другой сайт — вопрос браузера «Покинуть сайт?»;
 *  - переход по ссылке внутри CRM (меню, хлебные крошки, ссылки в карточках) — окно CRM «Уйти без сохранения?»;
 *  - переход из кода (общий поиск и т. п.) — через confirmLeave().
 *  Кнопки «Назад» браузера внутри CRM это не касается: BrowserRouter не умеет её останавливать.
 *  Сохранение формы и её закрытие снимают отметку сами (форма размонтируется или dirty становится false). */

const dirty = new Map<string, string>();
let bypass = false;

function what(): string {
  const names = [...new Set(dirty.values())].filter(Boolean);
  return names.length ? names.join(", ") : "форма";
}

/** Спросить перед уходом с экрана. true — можно уходить (правок нет или пользователь согласился). */
export async function confirmLeave(): Promise<boolean> {
  if (!dirty.size || !isNewUi()) return true;
  const ok = await askConfirm(`Есть несохранённые изменения: ${what()}. Уйти без сохранения? Введённое пропадёт.`,
    { title: "Несохранённые изменения", ok: "Уйти без сохранения", cancel: "Остаться", danger: true });
  if (ok) dirty.clear();
  return ok;
}

function onBeforeUnload(e: BeforeUnloadEvent) {
  if (dirty.size && isNewUi()) { e.preventDefault(); e.returnValue = ""; }
}

function onClick(e: MouseEvent) {
  if (bypass || !dirty.size || !isNewUi()) return;
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;   // новая вкладка — правки не пропадут
  const a = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
  if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
  const url = new URL(a.href, window.location.href);
  if (url.origin !== window.location.origin) return;   // внешний сайт — сработает beforeunload
  if (url.pathname.startsWith("/api/")) return;         // скачивание файла
  if (url.pathname === window.location.pathname && url.search === window.location.search) return;   // якорь на этой же странице
  e.preventDefault();
  e.stopPropagation();
  void confirmLeave().then((ok) => {
    if (!ok) return;
    bypass = true;
    try { a.click(); } finally { bypass = false; }
  });
}

let installed = false;
function install() {
  if (installed) return;
  installed = true;
  window.addEventListener("beforeunload", onBeforeUnload);
  document.addEventListener("click", onClick, true);   // фаза перехвата — раньше обработчика ссылок React Router
}

/** Форма с правками: пока on = true, уход со страницы требует подтверждения. label — что теряется («реквизиты», «приказ»). */
export function useUnsaved(on: unknown, label = "") {
  const id = useId();
  useEffect(() => {
    install();
    if (on) dirty.set(id, label);
    else dirty.delete(id);
    return () => { dirty.delete(id); };
  }, [id, !!on, label]);
}

/** Для формы, у которой есть состояние f: правки — если f отличается от того, каким было при открытии.
 *  f = null — форма закрыта (правок нет; следующее открытие — новая точка отсчёта). */
export function useFormGuard(f: unknown, label = "") {
  const base = useRef<string | null>(null);
  const cur = f == null ? null : JSON.stringify(f);
  useEffect(() => {
    if (cur === null) base.current = null;
    else if (base.current === null) base.current = cur;
  }, [cur]);
  useUnsaved(cur !== null && base.current !== null && cur !== base.current, label);
}

/** Только для тестов. */
export const _dirtyCount = () => dirty.size;
