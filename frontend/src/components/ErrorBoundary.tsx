import { Component, type ReactNode } from "react";
import { reportError } from "../errorReporter";
import { isModuleLoadError } from "../moduleRecovery";

/** D-117: ошибка отрисовки экрана не оставляет белую страницу — показывает, что делать, и отправляет ошибку администратору. */
export default class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean; moduleFailed: boolean }> {
  state = { failed: false, moduleFailed: false };
  static getDerivedStateFromError(error: Error) { return { failed: true, moduleFailed: isModuleLoadError(error) }; }
  componentDidCatch(error: Error) { reportError(error, isModuleLoadError(error) ? "загрузка модуля" : "экран"); }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="card" style={{ maxWidth: 640, margin: "60px auto" }}>
        <h2 style={{ marginTop: 0 }}>{this.state.moduleFailed ? "Не удалось загрузить раздел CRM" : "Экран не открылся из-за ошибки"}</h2>
        {this.state.moduleFailed ? <p>Возможно, CRM обновилась после открытия вкладки или соединение прервалось. Автоматический повтор не помог. Проверьте подключение и обновите страницу, чтобы получить текущую версию. Страница не перезагружается сама, чтобы не потерять несохранённые данные.</p>
          : <p>Система попыталась зарегистрировать ошибку. Обновите страницу. Если ошибка повторяется, откройте другой раздел и сообщите в поддержку, что делали перед ошибкой.</p>}
        <div className="row" style={{ gap: 8 }}>
          <button className="btn" onClick={() => window.location.reload()}>Обновить страницу</button>
          <button className="btn ghost" onClick={() => { window.location.href = "/"; }}>На рабочее место</button>
        </div>
      </div>);
  }
}
