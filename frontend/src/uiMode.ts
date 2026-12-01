import { useEffect, useState } from "react";

/** D-159…D-219: «Новый вид» был переключателем; с 05.12.2026 прежнего вида нет (D-234) — у всех новый вид.
 *  Функции оставлены для совместимости экранов: всегда «новый вид». Класс body.ui-new ставится всегда — стили нового вида его используют. */
try { localStorage.removeItem("gsho.newUi"); localStorage.removeItem("gsho.uiReset"); } catch { /* приватный режим */ }

export const isNewUi = (): boolean => true;
export const useNewUiFlag = (): boolean => true;

export function useNewUi(): boolean {
  useEffect(() => { document.body.classList.add("ui-new"); }, []);
  return true;
}

const SIDE = "gsho.sideCollapsed";
export function useSideCollapsed(): [boolean, (v: boolean) => void] {
  // нет выбора сотрудника — на экранах уже 1400 px панель свёрнута до иконок: таблицам нужна ширина
  const [v, setV] = useState(() => {
    try { const x = localStorage.getItem(SIDE); return x === null ? window.innerWidth < 1400 : x === "1"; } catch { return false; }
  });
  const set = (x: boolean) => { setV(x); try { localStorage.setItem(SIDE, x ? "1" : "0"); } catch { /* — */ } };
  return [v, set];
}
