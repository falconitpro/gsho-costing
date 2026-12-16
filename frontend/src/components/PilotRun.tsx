import { useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import type { Analysis } from "./TechnicalPilot";
import type { Position } from "./TechnicalFlow";
import { coverage } from "./techTasks";

export const unavailable: Analysis = {
  state: "unavailable", mode: "", version: "", aliases: 0,
};

export function runStatus(a?: Analysis) {
  if (!a) return "Проверяем статус…";
  if (a.state === "unavailable") return "Статус разбора недоступен";
  if (a.state === "pending") return "Идёт разбор…";
  if (a.state === "skipped") return "Пропущено: проверьте режим и права";
  if (a.state === "error") return a.continuation ? "Разбор прерван · можно продолжить" : "Не удалось завершить разбор";
  if (a.state !== "done") return "Карта ещё не разобрана";
  const detail=coverage(a);
  if(detail) return (a.failed?"Не завершено · ":"")+detail;
  if (a.failed && !a.ai && !a.semanticStats?.accepted)
    return a.aiTrace?.codes?.replies
      ? "Ответ ИИ не принят · только локальные правила"
      : "Только локальные правила · проверка ИИ не завершена";
  if (a.failed) return "Часть проверки ИИ не завершена";
  if (a.ai || a.semanticStats?.accepted) return "Разбор готов · есть оценки ИИ";
  return "Разбор готов · локальные правила";
}

export default function PilotRun({
  base,
  p,
  result,
  blocked,
  started,
  retry,
  fail,
}: {
  base: string;
  p: Position;
  result?: Analysis;
  blocked: boolean;
  started: () => void;
  retry: () => void;
  fail: (s: string) => void;
}) {
  const [busy, set] = useState(false);
  if (result?.state === "unavailable")
    return <button type="button" className="tpRun" disabled={blocked}
      title={runStatus(result)} onClick={retry}>Обновить статус</button>;
  const pending = result?.state === "pending";
  const resume = result?.continuation;
  const label = pending
    ? "Идёт разбор…"
    : busy
      ? "Запуск…"
      : !result
        ? "Проверяем…"
        : resume ? "Продолжить разбор" : result.state === "idle"
          ? "Разобрать карту"
          : "Повторить разбор";
  async function launch() {
    if (!result || blocked || busy || pending || p.stale || !p.data) return;
    const code = p.data.rows.find((r) => r.key === "common.model")?.answer
      ?.value;
    const name = [p.model, code].filter(Boolean).join(" · ");
    set(true);
    if (
      !(await askConfirm(
        name +
          (resume ? "\nСохранённые оценки не запрашиваются повторно. Проверим недостающие группы, до 128 смысловых групп за запуск." : "") +
          "\nОбновятся только результаты анализа. Ответы завода, значения КП, согласования и расчёт не изменятся." +
          (["ai", "semantic"].includes(result.mode)
            ? "\nВключён ИИ: только коды и разрешённые термины."
            : ""),
        {
          title: "Разбор выбранной машины",
          ok: resume ? "Продолжить" : "Запустить разбор",
          danger: false,
        },
      ))
    ) {
      set(false);
      return;
    }
    fail("");
    try {
      await api.post(base + "/" + p.id + "/pilot", { revision: p.revision, ...(resume?{continuation:resume}:{}) });
      started();
    } catch (e) {
      fail(e instanceof Error ? e.message : "Не удалось запустить разбор");
    } finally {
      set(false);
    }
  }
  return (
    <button
      type="button"
      className="bhmain tpRun"
      title={blocked ? "Завершите текущую операцию" : runStatus(result)}
      disabled={blocked || busy || pending || !result}
      onClick={() => void launch()}
    >
      {label}
      {result?.state==="done" && coverage(result) && <small className="tpCoverage">{coverage(result, true)}</small>}
    </button>
  );
}
