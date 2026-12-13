"""Подсказки без записи, передачи документов или автоматического согласования."""


def recommend(rows, candidate, untranslated):
    from .technical_case import needs_follow_up

    fields = [r for r in rows if not r.get("internal")]
    pending = [r for r in fields if not r["offer"]]
    open_rows = [r for r in pending if not r.get("decision")]
    manager, director = "Менеджер", "КД / ЗГД"
    tasks = []

    def add(code, owner, title, reason, subset=()):
        if subset is not None and not subset:
            return
        tasks.append(
            dict(
                code=code,
                owner=owner,
                title=title,
                reason=reason,
                keys=[
                    r["key"]
                    for r in sorted(subset or (), key=lambda r: not r.get("critical"))
                ],
            )
        )

    add(
        "requirements",
        manager,
        "Проверить профиль",
        "Есть параметры, несовместимые с исполнением машины.",
        [r for r in fields if r.get("blocked")],
    )
    add(
        "warning",
        manager,
        "Сверить с оригиналом",
        "В ТЗ есть спорные значения. Выгрузка приостановлена.",
        [r for r in fields if r.get("warning")],
    )
    add(
        "translation",
        director,
        "Сверить перевод",
        "До решения перевод не попадёт в опросник.",
        [r for r in fields if r.get("translation")],
    )
    add(
        "consistency",
        manager,
        "Сопоставить ответы",
        "Связанные значения завода расходятся. Сверьте единицы и исполнение по оригиналу.",
        [r for r in fields if r.get("cross")]
        if any(r.get("cross") for r in open_rows)
        else [],
    )
    if candidate:
        add(
            "site",
            "ЗГД",
            "Проверить площадку",
            "Завод указал другую страну или адрес. Карточка ещё не изменена.",
            None,
        )
    if not any(r.get("requirement") for r in fields):
        add(
            "requirements",
            manager,
            "Добавить требования",
            "В карте пока нет требований клиента.",
            None,
        )
    if not any(r.get("answer") or r.get("decision") for r in fields):
        add(
            "request",
            manager,
            "Подготовить запрос",
            f"Без перевода: {untranslated}. Проверьте перед выгрузкой."
            if untranslated
            else "Ответов ещё нет. Проверьте адресата и состав файла.",
            None,
        )
        return tasks
    add(
        "verify",
        manager,
        "Сверить с ответом",
        "Есть значения без подтверждения. Сначала проверьте оригинал.",
        [
            r
            for r in open_rows
            if r["state"] == "verify" and r["answer"].get("confirmation") != "Нет / 否"
        ],
    )
    add(
        "diff",
        director,
        "Решить отклонения",
        "Можно предложить отклонение только для КП или запросить альтернативу.",
        [r for r in open_rows if r["state"] == "diff"],
    )
    add(
        "follow",
        manager,
        "Подготовить дозапрос",
        "Только вопросы без окончательного ответа. Ничего не отправляется автоматически.",
        [r for r in pending if needs_follow_up(r)],
    )
    add(
        "review",
        director,
        "Оценить соответствие",
        "Ответ есть, но автоматически сравнить его с ТЗ нельзя.",
        [r for r in open_rows if r["state"] == "review"],
    )
    add(
        "match",
        manager,
        "Проверить совпадения",
        "Завод подтвердил значения в пределах ТЗ. Можно принять группой.",
        [r for r in open_rows if r["state"] == "match" and not r.get("cross")],
    )
    add(
        "fact",
        manager,
        "Проверить характеристики",
        "Завод указал данные, для которых в ТЗ нет ограничения.",
        [r for r in open_rows if r["state"] == "fact"],
    )
    add(
        "local",
        director,
        "Проверить дооснащение",
        "Нужна согласованная опция и итоговая характеристика.",
        [r for r in pending if r.get("decision", {}).get("kind") == "local"],
    )
    add(
        "reject",
        director,
        "Рассмотреть замену",
        "Невыполнимые условия не попадут в выпуск автоматически.",
        [r for r in pending if r.get("decision", {}).get("kind") == "reject"],
    )
    if not pending:
        add(
            "release",
            director,
            "Проверить выпуск",
            "По части строк разрешено только КП."
            if any(not r["contract"] for r in fields)
            else "По характеристикам решения приняты. Проверьте остальные условия выпуска.",
            None,
        )
    return tasks
