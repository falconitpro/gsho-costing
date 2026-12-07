import { Link } from "react-router-dom";

// D-300: один раздел «Задачи» — лёгкие задачи (перенесённый задачник), поручения с контролем исполнения и задачи по сделкам.
// Логика поручений и задач не меняется: это вкладки одного пункта меню.
export default function TasksTabs({ cur }: { cur: "all" | "work" | "asg" | "deals" }) {
  return (
    <nav className="tabs wt-tabs" aria-label="Задачи">
      <Link to="/tasks?s=all" className={cur === "all" ? "active" : ""} aria-current={cur === "all" ? "page" : undefined}>Все мои</Link>
      <Link to="/tasks" className={cur === "work" ? "active" : ""} aria-current={cur === "work" ? "page" : undefined}>Задачи</Link>
      <Link to="/assignments" className={cur === "asg" ? "active" : ""} aria-current={cur === "asg" ? "page" : undefined}>Поручения</Link>
      <Link to="/tasks?s=deals" className={cur === "deals" ? "active" : ""} aria-current={cur === "deals" ? "page" : undefined}>По сделкам</Link>
    </nav>);
}
