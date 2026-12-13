"""«Персонал», этап 1: дела кадрового и расчётного участка.

Дело ведёт сотрудник по версионированному шаблону маршрута (TEMPLATES). Шаг закрывается только на сервере: по порядку,
с правом, с обязательным подтверждением (внешний номер, дата, файл или связанный документ CRM). Официальный расчёт — в ЗУП:
CRM фиксирует, что и когда сделано во внешней системе, и кто это подтвердил (confirm: manual — вручную, integration — интеграцией,
crm — по данным самой CRM). Интеграций с ЗУП, СБИС и ЭКДО на этапе 1 нет — поэтому все внешние подтверждения ручные.

Больничный: вид «Больничный», номер ЭЛН и маршрут видят только пользователи с правом hr_sick (бухгалтер по зарплате, ЗГД, ФД).
Остальным отсутствие отдаётся как «Отсутствие», без номера и источника; дела больничного им не видны вовсе (404).
Номера дел нейтральные: HR-О — отпуск и больничный, HR-В — ведомость; этап 2: HR-К — командировка, HR-А — авансовый отчёт, HR-Т — табель.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL
from ..core.roles import EDIT, READ
from ..models import (HrAbsence, HrCase, HrCaseEntry, HrCaseFile, HrCaseLink, HrEmployee, HrEmployment, HrPayrollSheet, HrPeriod,
                      HrSetting, HrVacationBalance, OfficeDoc, User)
from . import hr_core as hc

# ------------------------------------------------------------------ справочники

ABSENCE_KINDS = {"vacation": "Отпуск", "sick": "Больничный", "trip": "Командировка", "other": "Отсутствие"}
MASKED = "Отсутствие"
SHEET_KINDS = {"advance": "Аванс", "salary": "Зарплата", "bonus": "Премия", "vacation": "Отпускные", "sick": "Больничные"}
CONFIRM = {"crm": "в CRM", "manual": "подтверждено вручную", "integration": "подтверждено интеграцией"}
SIGNED = ("signed", "in_force", "closed")   # приказ Канцелярии подписан

# need: ext — внешний номер и дата; ext_or_file — номер с датой или файл; date — дата; order — подписанный приказ Канцелярии;
# balance — внесён остаток отпуска; review — результат проверки ведомости; handover — кому и когда передана
TEMPLATES: dict[str, dict] = {
    "vacation": {"version": 1, "title": "Отпуск", "prefix": "О", "steps": [
        {"code": "request", "title": "Заявление сотрудника", "need": "ext_or_file", "phase": "Заявление",
         "hint": "Номер и дата заявления (или скан). Если отпуск по графику — дата уведомления сотрудника"},
        {"code": "check", "title": "Проверка остатка и дат", "need": "balance", "phase": "Проверка",
         "hint": "Остаток из ЗУП на дату; пересечения с другими отсутствиями проверяет CRM"},
        {"code": "order", "title": "Приказ об отпуске", "need": "order", "phase": "Приказ",
         "hint": "Черновик приказа создаётся в Канцелярии; шаг закрывается, когда приказ подписан"},
        {"code": "ack", "title": "Ознакомление с приказом", "need": "ext_or_file", "phase": "Приказ",
         "hint": "Дата ознакомления в ЭКДО или на бумаге — подтверждается вручную"},
        {"code": "zup", "title": "Расчёт отпускных в ЗУП", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата документа «Отпуск» в ЗУП"},
        {"code": "pay", "title": "Выплата отпускных", "need": "date", "phase": "Выплата",
         "hint": "Дата выплаты; номер платёжного поручения или реестра — если есть"},
        {"code": "archive", "title": "Скан и архив", "need": "ext_or_file", "phase": "Архив",
         "hint": "Скан подписанных документов или место хранения оригинала"},
    ]},
    "sick": {"version": 1, "title": "Больничный", "prefix": "О", "steps": [
        {"code": "open", "title": "Открытие ЭЛН", "need": "date", "phase": "Заявление",
         "hint": "Дата открытия; номер ЭЛН хранится зашифрованно. Диагноз в CRM не вносится"},
        {"code": "close", "title": "Закрытие ЭЛН", "need": "close", "phase": "Проверка",
         "hint": "Последний день нетрудоспособности"},
        {"code": "zup", "title": "Расчёт больничного в ЗУП", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата документа «Больничный лист» в ЗУП"},
        {"code": "pay", "title": "Выплата пособия", "need": "date", "phase": "Выплата",
         "hint": "Дата выплаты за первые дни — с ближайшей зарплатой"},
        {"code": "archive", "title": "Архив", "need": "ext_or_file", "phase": "Архив",
         "hint": "Где хранится подтверждение (реестр СФР, ЗУП)"},
    ]},
    "payroll_sheet": {"version": 1, "title": "Ведомость", "prefix": "В", "steps": [
        {"code": "register", "title": "Регистрация ведомости", "need": "none", "phase": "Заявление",
         "hint": "Номер и дата ведомости из ЗУП, число сотрудников, сумма"},
        {"code": "review", "title": "Проверка ведомости", "need": "review", "phase": "Проверка",
         "hint": "Сверка с начислениями; замечания — блокируют передачу"},
        {"code": "handover", "title": "Передача на выплату", "need": "handover", "phase": "Расчёт",
         "hint": "Кому передана (финансы, банк) и когда"},
        {"code": "pay", "title": "Выплата", "need": "date", "phase": "Выплата",
         "hint": "Дата выплаты; номер реестра банка — если есть"},
        {"code": "archive", "title": "Архив", "need": "ext_or_file", "phase": "Архив",
         "hint": "Реестр банка или место хранения"},
    ]},
    # этап 2: командировка — даты в отсутствии (kind=trip); суммы — право hr_imprest; выплата подотчёта — обязательство в Финансах
    "trip": {"version": 1, "title": "Командировка", "prefix": "К", "steps": [
        {"code": "request", "title": "Заявление / служебная записка", "need": "ext_or_file", "phase": "Заявление",
         "hint": "Номер и дата служебной записки или скан. Пересечения с отпуском, больничным и другой командировкой CRM не допускает"},
        {"code": "approve", "title": "Согласование руководителем", "need": "approve", "phase": "Проверка",
         "hint": "Руководитель подразделения (из оргструктуры) или ЗГД согласует в CRM; за него — только с датой и номером записки"},
        {"code": "order", "title": "Приказ о командировке", "need": "order", "phase": "Приказ",
         "hint": "Черновик приказа создаётся в Канцелярии; шаг закрывается, когда приказ подписан"},
        {"code": "ack", "title": "Ознакомление с приказом", "need": "ext_or_file", "phase": "Приказ",
         "hint": "Дата ознакомления в ЭКДО или на бумаге — подтверждается вручную"},
        {"code": "zup", "title": "Даты командировки внесены в ЗУП", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата документа «Командировка» в ЗУП"},
        {"code": "advance", "title": "Выдача под отчёт", "need": "advance", "phase": "Выплата",
         "hint": "Сумма под отчёт и дата выдачи — обязательство «к оплате» появится в Финансах. Без подотчёта — причина в комментарии"},
        {"code": "return", "title": "Возвращение", "need": "return", "phase": "Архив",
         "hint": "Фактическая дата возвращения; авансовый отчёт создаётся автоматически, срок — от этой даты"},
    ]},
    "advance_report": {"version": 1, "title": "Авансовый отчёт", "prefix": "А", "steps": [
        {"code": "docs", "title": "Сбор документов", "need": "docs", "phase": "Заявление",
         "hint": "Отметьте полученные документы: билеты, посадочные, проживание, чеки. Ненужный — «не требуется» с причиной"},
        {"code": "check", "title": "Проверка документов", "need": "docs_check", "phase": "Проверка",
         "hint": "Каждый документ проверен; замечания — блокируют. Итог к возврату / доплате считает CRM"},
        {"code": "register", "title": "Регистрация в учётной системе", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата авансового отчёта в учётной системе — подтверждено вручную"},
        {"code": "settle", "title": "Возврат или доплата", "need": "settle", "phase": "Выплата",
         "hint": "Дата возврата остатка или доплаты; обязательство появится в Финансах"},
        {"code": "archive", "title": "Архив", "need": "ext_or_file", "phase": "Архив",
         "hint": "Скан отчёта с документами или место хранения оригиналов"},
    ]},
    "timesheet": {"version": 1, "title": "Табель", "prefix": "Т", "steps": [
        {"code": "receive", "title": "Получение табеля", "need": "file", "phase": "Заявление",
         "hint": "Файл табеля от ответственного; каждая новая версия файла — заново на проверку. Разбор файла — не в этом этапе"},
        {"code": "review", "title": "Сверка табеля", "need": "ts_review", "phase": "Проверка",
         "hint": "Сверка с отсутствиями и командировками в CRM; расхождения — блокируют, после исправления — новая версия файла"},
        {"code": "zup", "title": "Табель внесён в ЗУП", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата документа «Табель» в ЗУП"},
    ]},
    # этап 3: график отпусков (версия графика — hr_vacation_schedules), увольнение (кадровое событие terminate), требование СФР
    "vacation_schedule": {"version": 1, "title": "График отпусков", "prefix": "Г", "steps": [
        {"code": "wishes", "title": "Сбор пожеланий", "need": "vs_wishes", "phase": "Заявление",
         "hint": "Пожелания сотрудников по датам; кто не в графике (декрет, увольнение) — с причиной. Шаг закрывается, когда учтены все"},
        {"code": "draft", "title": "Проект графика", "need": "vs_draft", "phase": "Проверка",
         "hint": "Плановые даты каждому сотруднику; пересечения частей CRM не допускает; часть не менее 14 дней (ст. 125 ТК) — иначе основание"},
        {"code": "approve", "title": "Согласование руководителями", "need": "vs_approve", "phase": "Проверка",
         "hint": "Руководитель подразделения (из оргструктуры) или ЗГД согласует свои строки в CRM; за него — с номером и датой записки"},
        {"code": "order", "title": "Приказ об утверждении графика", "need": "order", "phase": "Приказ",
         "hint": "Черновик приказа — в Канцелярии, лист ознакомления назначается при подписании. Шаг закрывается, когда приказ подписан"},
        {"code": "ack", "title": "Ознакомление сотрудников с графиком", "need": "vs_ack", "phase": "Приказ",
         "hint": "У кого есть вход в CRM — по листу ознакомления Канцелярии; остальные — дата и способ (бумага, ЭКДО), подтверждено вручную"},
    ]},
    "termination": {"version": 1, "title": "Увольнение", "prefix": "У", "steps": [
        {"code": "basis", "title": "Основание увольнения", "need": "ext_or_file", "phase": "Заявление",
         "hint": "Заявление, соглашение сторон или иной документ — номер и дата или скан"},
        {"code": "order", "title": "Приказ об увольнении", "need": "term_order", "phase": "Приказ",
         "hint": "Приказ формируется на карточке сотрудника по событию увольнения и подписывается в Канцелярии — шаг закроется по нему"},
        {"code": "efs", "title": "ЕФС-1 в СФР (подраздел 1.1)", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата квитанции о приёме ЕФС-1. Срок — по настройке от даты приказа (рабочие дни)"},
        {"code": "balance", "title": "Остаток отпуска к компенсации", "need": "term_balance", "phase": "Расчёт",
         "hint": "Неиспользованные дни отпуска на день увольнения — из ЗУП, подтверждено вручную; компенсацию считает ЗУП"},
        {"code": "zup", "title": "Окончательный расчёт в ЗУП", "need": "ext", "phase": "Расчёт",
         "hint": "Номер и дата документа «Увольнение» в ЗУП (с компенсацией отпуска)"},
        {"code": "pay", "title": "Выплата в день увольнения", "need": "term_pay", "phase": "Выплата",
         "hint": "Дата выплаты окончательного расчёта (ст. 140 ТК — в день увольнения); сумма — с правом «Оплата труда», обязательство в Финансах"},
        {"code": "book", "title": "Трудовая книжка или СТД-Р", "need": "term_book", "phase": "Архив",
         "hint": "Что выдано и когда — в день увольнения (ст. 84.1 ТК); позже — с причиной"},
        {"code": "archive", "title": "Архив", "need": "ext_or_file", "phase": "Архив",
         "hint": "Скан подписанных документов или место хранения личного дела"},
    ]},
    "sfr_request": {"version": 1, "title": "Требование СФР", "prefix": "С", "steps": [
        {"code": "collect", "title": "Сбор документов", "need": "sfr_items", "phase": "Заявление",
         "hint": "По каждой позиции требования — ответственный и отметка «готово» (с файлом) или «не требуется» с причиной"},
        {"code": "answer", "title": "Ответ подготовлен", "need": "sfr_answer", "phase": "Проверка",
         "hint": "Приложите файл ответа. «Ответ готов» — ещё не «отправлено»"},
        {"code": "send", "title": "Отправлено в СФР", "need": "sfr_send", "phase": "Расчёт",
         "hint": "Дата и способ отправки (ТКС, почта, лично) — подтверждено вручную; позже срока — только с уведомлением или причиной"},
        {"code": "receipt", "title": "Квитанция о приёме", "need": "sfr_receipt", "phase": "Архив",
         "hint": "Номер и дата квитанции; если СФР не принял — причина, ответ готовится заново"},
    ]},
    # этап 4: НДФЛ за половину месяца (данные — hr_ndfl_periods). Налог считает ЗУП; CRM — сроки, подтверждения, обязательство в Финансах
    "ndfl": {"version": 1, "title": "НДФЛ", "prefix": "Н", "steps": [
        {"code": "withheld", "title": "НДФЛ удержан (по ЗУП)", "need": "ndfl_withheld", "phase": "Расчёт",
         "hint": "Номер и дата отчёта ЗУП об удержанном налоге за половину месяца; сумма — с правом «Оплата труда»"},
        {"code": "notice", "title": "Уведомление об исчисленном налоге", "need": "ndfl_notice", "phase": "Проверка",
         "hint": "Номер и дата квитанции о приёме уведомления ИФНС (п. 9 ст. 58 НК) — подтверждено вручную"},
        {"code": "pay", "title": "Уплата ЕНП", "need": "ndfl_pay", "phase": "Выплата",
         "hint": "Дата и номер платёжного поручения ЕНП (п. 6 ст. 226 НК); обязательство в Финансах отмечается оплаченным там"},
    ]},
    # этап 5: трудовой договор и допсоглашение (данные — hr_contracts). Условия оплаты — только с правом «Оплата труда»
    "contract": {"version": 1, "title": "Трудовой договор", "prefix": "Д", "steps": [
        {"code": "terms", "title": "Условия договора", "need": "ct_terms", "phase": "Заявление",
         "hint": "Должность и подразделение — из события приёма; режим работы, испытательный срок, срок договора. Оплата — с правом «Оплата труда»"},
        {"code": "legal", "title": "Проверка юристом", "need": "ct_legal", "phase": "Проверка",
         "hint": "Юристу ставится задача в «Задачах»; шаг закрывается файлом проверенного проекта или номером и датой заключения"},
        {"code": "approve", "title": "Согласование руководителем", "need": "ct_approve", "phase": "Проверка",
         "hint": "Руководитель подразделения (из оргструктуры) или ЗГД"},
        {"code": "sign", "title": "Подписание", "need": "ct_sign", "phase": "Приказ",
         "hint": "Номер и дата договора, даты подписи работодателем и сотрудником. Не позднее 3 рабочих дней со дня допуска к работе (ст. 67 ТК)"},
        {"code": "archive", "title": "Скан в архив", "need": "ct_archive", "phase": "Архив",
         "hint": "Скан подписанного экземпляра; экземпляр сотрудника — под подпись на экземпляре работодателя"},
    ]},
    "amendment": {"version": 1, "title": "Дополнительное соглашение", "prefix": "ДС", "steps": [
        {"code": "terms", "title": "Что меняется", "need": "ct_terms", "phase": "Заявление",
         "hint": "Связь с договором и кадровым событием; что меняется и с какой даты (ст. 72 ТК). Оплата — с правом «Оплата труда»"},
        {"code": "legal", "title": "Проверка юристом", "need": "ct_legal", "phase": "Проверка",
         "hint": "Задача юристу; шаг закрывается файлом проверенного проекта или номером и датой заключения"},
        {"code": "approve", "title": "Согласование руководителем", "need": "ct_approve", "phase": "Проверка",
         "hint": "Руководитель подразделения (из оргструктуры) или ЗГД"},
        {"code": "sign", "title": "Подписание", "need": "ct_sign", "phase": "Приказ",
         "hint": "Номер и дата соглашения, даты подписи сторон — до даты изменения"},
        {"code": "archive", "title": "Скан в архив", "need": "ct_archive", "phase": "Архив",
         "hint": "Скан подписанного соглашения"},
    ]},
}
STAGE3_KINDS = ("vacation_schedule", "termination", "sfr_request")
STAGE4_KINDS = ("ndfl",)
STAGE5_KINDS = ("contract", "amendment")
PHASES = ("Заявление", "Проверка", "Приказ", "Расчёт", "Выплата", "Архив")

# настройки сроков: ключ → (название, поля значения). Значений по умолчанию нет — без настройки срок «не настроен»
SETTINGS: dict[str, tuple[str, dict[str, str]]] = {
    "vacation_pay_days_before": ("Отпускные — не позднее чем за N календарных дней до начала отпуска", {"days": "дней"}),
    "vacation_order_days_before": ("Приказ об отпуске — не позднее чем за N календарных дней до начала", {"days": "дней"}),
    "sick_calc_days": ("Больничный — назначить пособие в течение N календарных дней после закрытия ЭЛН", {"days": "дней"}),
    "salary_pay_days": ("Дни выплаты: аванс и зарплата (число месяца; зарплата — следующего месяца)", {"advance_day": "аванс", "salary_day": "зарплата"}),
    "period_close_day": ("Закрытие расчётного месяца — до N-го числа следующего месяца", {"day": "число"}),
    "remind_days_before": ("Напоминать о сроке шага за N рабочих дней", {"days": "дней"}),
    # этап 2
    "advance_report_days": ("Авансовый отчёт — не позднее N рабочих дней после возвращения из командировки", {"days": "раб. дней"}),
    "per_diem_rub": ("Суточные — рублей за каждый день командировки (локальный акт работодателя)", {"rub": "руб."}),
    "timesheet_receive_day": ("Табель за месяц — получить до N-го числа следующего месяца", {"day": "число"}),
    "timesheet_sender": ("Кто присылает табель (по порядку работы)", {"rotation": "вахта", "shift": "сменный", "salary": "оклад"}),
    # этап 3
    "vacation_notice_days_before": ("Отпуск по графику — известить сотрудника под подпись не позднее чем за N календарных дней до начала",
                                    {"days": "дней"}),
    "vacation_schedule_days_before_year": ("График отпусков — утвердить не позднее чем за N календарных дней до нового года", {"days": "дней"}),
    "termination_efs_workdays": ("Увольнение — ЕФС-1 (подраздел 1.1) не позднее N рабочих дней после дня приказа", {"days": "раб. дней"}),
    "sfr_answer_workdays": ("Требование СФР — ответить в течение N рабочих дней со дня получения (по виду требования)",
                            {"docs": "документы", "efs_fix": "пояснения / исправления ЕФС-1", "sick": "пособия", "other": "другое"}),
    "sfr_notice_workdays": ("Требование СФР — уведомить о невозможности ответить в срок в течение N рабочих дней со дня получения", {"days": "раб. дней"}),
    # этап 4
    "ndfl_notice_day": ("НДФЛ — уведомление об исчисленном налоге: число месяца для 1–22 числа (тот же месяц) и для 23 – конца (следующий)",
                        {"h1": "1–22", "h2": "23 – конец"}),
    "ndfl_pay_day": ("НДФЛ — уплата ЕНП: число месяца для 1–22 числа (тот же месяц) и для 23 – конца (следующий); за 23–31 декабря — "
                     "последний рабочий день года", {"h1": "1–22", "h2": "23 – конец"}),
    "writ_transfer_days": ("Исполнительный документ — перечислить взыскателю в течение N дней со дня выплаты дохода", {"days": "дней"}),
    "writ_return_days": ("Исполнительный документ — вернуть при увольнении не позднее N дней после окончания исполнения", {"days": "дней"}),
    "writ_limit_pct": ("Предел удержания по исполнительным документам, % дохода после НДФЛ (ст. 99 229-ФЗ, ст. 138 ТК)",
                       {"general": "общий", "priority": "алименты, вред здоровью, преступление"}),
    "subsistence_min": ("Прожиточный минимум трудоспособного населения в регионе, руб. (сохраняется по постановлению пристава)",
                        {"rub": "руб."}),
    # этап 5: ЕФС-1, подраздел 1.1 (ст. 11 27-ФЗ); увольнение — termination_efs_workdays (этап 3)
    "efs_hire_workdays": ("Приём — ЕФС-1 (подраздел 1.1) не позднее N рабочих дней после дня приказа", {"days": "раб. дней"}),
    "efs_transfer_day": ("Перевод — ЕФС-1 (подраздел 1.1) не позднее N-го числа месяца, следующего за месяцем приказа", {"day": "число"}),
    "sfr_mail_workdays": ("Требование СФР заказным письмом — считается полученным на N-й рабочий день после отправки", {"days": "раб. дней"}),
}
# тип и предел значения поля (по умолчанию — целое 0..366); user — пользователь CRM (необязательно для всех полей)
SETTING_TYPES: dict[str, dict[str, tuple]] = {
    "per_diem_rub": {"rub": ("int", 0, 1_000_000)},
    "timesheet_receive_day": {"day": ("int", 1, 31)},
    "period_close_day": {"day": ("int", 1, 31)},
    "efs_transfer_day": {"day": ("int", 1, 31)},
    "ndfl_notice_day": {"h1": ("int", 1, 31), "h2": ("int", 1, 31)},
    "ndfl_pay_day": {"h1": ("int", 1, 31), "h2": ("int", 1, 31)},
    "writ_transfer_days": {"days": ("int", 0, 30)},
    "writ_return_days": {"days": ("int", 0, 30)},
    "writ_limit_pct": {"general": ("int", 1, 100), "priority": ("int", 1, 100)},
    "subsistence_min": {"rub": ("int", 0, 1_000_000)},
    "timesheet_sender": {"rotation": ("user",), "shift": ("user",), "salary": ("user",)},
}


def tpl(case: HrCase) -> dict:
    t = TEMPLATES[case.kind]
    if t["version"] != case.template_version:   # дело ведётся по той версии шаблона, по которой создано
        raise HTTPException(409, "Шаблон маршрута изменился — дело ведётся по прежней версии, обратитесь к администратору")
    return t


def step_def(case: HrCase, code: str) -> Optional[dict]:
    return next((s for s in tpl(case)["steps"] if s["code"] == code), None)


# ------------------------------------------------------------------ права и область

def can_sick(user) -> bool:
    return user.can("hr_sick", READ)


def need(user, group: str, level: int = READ, msg: str = "") -> None:
    if not user.can(group, level):
        raise HTTPException(403, msg or "Нет доступа к делам «Персонала»")


def scope(db: Session, user) -> Optional[set[str]]:
    return hc.allowed_employers(db, user)


def visible_case(db: Session, user, case_id: str) -> HrCase:
    """Чужой работодатель и больничный без права hr_sick неотличимы от несуществующего дела (404)."""
    need(user, "hr_cases")
    c = db.get(HrCase, case_id)
    if c is None or not hc.in_scope(scope(db, user), c.employer_id) or (c.sensitivity == "sick" and not can_sick(user)):
        raise HTTPException(404, "Дело не найдено")
    return c


def cases_query(db: Session, user):
    q = select(HrCase)
    sc = scope(db, user)
    if sc is not None:
        q = q.where(HrCase.employer_id.in_(sc or {"-"}))
    if not can_sick(user):
        q = q.where(HrCase.sensitivity != "sick")
    return q


def check_version(obj, version: Optional[int]) -> None:
    if version is None:
        raise HTTPException(428, "Нужна версия записи (version) — обновите страницу")
    if int(version) != int(obj.version):
        raise HTTPException(409, "Запись уже изменил другой пользователь — обновите страницу и повторите")


def bump(obj) -> None:
    obj.version = int(obj.version or 1) + 1


# ------------------------------------------------------------------ настройки сроков (версии)

def setting(db: Session, employer_id: Optional[str], key: str, on: date) -> Optional[HrSetting]:
    """Версия, действующая на дату: своя для работодателя приоритетнее общей."""
    rows = db.scalars(select(HrSetting).where(HrSetting.key == key, HrSetting.valid_from <= on,
                                              or_(HrSetting.valid_to.is_(None), HrSetting.valid_to >= on),
                                              or_(HrSetting.employer_id == employer_id, HrSetting.employer_id.is_(None)))
                      .order_by(HrSetting.valid_from.desc(), HrSetting.created_at.desc())).all()
    own = [r for r in rows if r.employer_id == employer_id]
    return (own or rows or [None])[0]


def setting_int(db: Session, employer_id: Optional[str], key: str, field: str, on: date) -> Optional[int]:
    s = setting(db, employer_id, key, on)
    try:
        return int((s.value or {}).get(field)) if s is not None else None
    except (TypeError, ValueError):
        return None


def add_setting(db: Session, user, employer_id: Optional[str], key: str, value: dict, valid_from: date, source: str,
                checked_on: Optional[date], comment: str) -> HrSetting:
    if key not in SETTINGS:
        raise HTTPException(422, "Неизвестная настройка")
    fields = SETTINGS[key][1]
    clean: dict = {}
    types = SETTING_TYPES.get(key, {})
    for f in fields:
        typ = types.get(f, ("int", 0, 366))
        if typ[0] == "user":
            v = value.get(f) or None
            if v is not None:
                u = db.get(User, v)
                if u is None or not u.is_active:
                    raise HTTPException(422, f"Пользователь не найден: {fields[f]}")
            clean[f] = v
            continue
        try:
            v = int(value.get(f))
        except (TypeError, ValueError):
            raise HTTPException(422, f"Укажите целое число: {fields[f]}")
        if not typ[1] <= v <= typ[2]:
            raise HTTPException(422, f"Недопустимое значение: {fields[f]} (от {typ[1]} до {typ[2]})")
        clean[f] = v
    if types and all(t[0] == "user" for t in types.values()) and not any(clean.values()):
        raise HTTPException(422, "Укажите хотя бы одного пользователя")
    if not source.strip():
        raise HTTPException(422, "Укажите источник (норма, локальный акт, решение)")
    prev = db.scalars(select(HrSetting).where(HrSetting.key == key, HrSetting.employer_id.is_(None) if employer_id is None
                                              else HrSetting.employer_id == employer_id, HrSetting.valid_to.is_(None))).all()
    for p in prev:
        if p.valid_from >= valid_from:
            raise HTTPException(409, f"Уже есть версия с {p.valid_from:%d.%m.%Y} — новая должна начинаться позже")
        p.valid_to = valid_from - timedelta(days=1)
    s = HrSetting(employer_id=employer_id, key=key, value=clean, valid_from=valid_from, source=source.strip()[:2000],
                  checked_on=checked_on, comment=comment.strip(), changed_by=user.id)
    db.add(s)
    db.flush()
    return s


# ------------------------------------------------------------------ период

def month_of(d: date) -> date:
    return d.replace(day=1)


def next_month(m: date) -> date:
    return (m.replace(day=28) + timedelta(days=4)).replace(day=1)


def months_between(a: date, b: Optional[date]) -> list[date]:
    out, m = [], month_of(a)
    end = month_of(b or a)
    while m <= end:
        out.append(m)
        m = next_month(m)
    return out


def is_closed(db: Session, employer_id: str, month: date) -> bool:
    p = db.scalar(select(HrPeriod).where(HrPeriod.employer_id == employer_id, HrPeriod.month == month_of(month)))
    return p is not None and p.state == "closed"


def guard_open(db: Session, employer_id: str, months: Iterable[date]) -> None:
    for m in months:
        if m and is_closed(db, employer_id, m):
            raise HTTPException(409, f"Расчётный месяц {m:%m.%Y} закрыт — изменения возможны после повторного открытия (с причиной)")


def case_months(db: Session, c: HrCase) -> list[date]:
    if c.kind in STAGE4_KINDS + STAGE5_KINDS:   # договор подписывают и после закрытия месяца; уведомление и уплата НДФЛ за 23–31 число — уже после закрытия месяца: закрытие их не запрещает
        return []
    if c.absence_id:
        a = db.get(HrAbsence, c.absence_id)
        return months_between(a.date_from, a.date_to) if a else []
    return [c.period] if c.period else []


# ------------------------------------------------------------------ сроки шагов

def step_due(db: Session, c: HrCase, code: str) -> Optional[date]:
    """Срок шага по действующей настройке. None — «срок не настроен» (честно, без выдуманной константы)."""
    if c.kind == "vacation":
        a = db.get(HrAbsence, c.absence_id)
        if code == "request" and a.by_schedule:   # по графику — известить под подпись (ст. 123 ТК); берётся более ранний срок
            ns = [x for x in (setting_int(db, c.employer_id, "vacation_order_days_before", "days", a.date_from),
                              setting_int(db, c.employer_id, "vacation_notice_days_before", "days", a.date_from)) if x is not None]
            n = max(ns) if ns else None
        elif code in ("request", "check", "order", "ack"):
            n = setting_int(db, c.employer_id, "vacation_order_days_before", "days", a.date_from)
        elif code in ("zup", "pay"):
            n = setting_int(db, c.employer_id, "vacation_pay_days_before", "days", a.date_from)
        else:
            return None
        return a.date_from - timedelta(days=n) if n is not None else None
    if c.kind == "sick":
        a = db.get(HrAbsence, c.absence_id)
        if code in ("zup", "pay") and a.date_to:
            n = setting_int(db, c.employer_id, "sick_calc_days", "days", a.date_to)
            return a.date_to + timedelta(days=n) if n is not None else None
        return None
    if c.kind == "payroll_sheet":
        sh = db.get(HrPayrollSheet, c.sheet_id)
        if code in ("review", "handover", "pay"):
            return sh.pay_due
        return None
    if c.kind in ("trip", "advance_report", "timesheet"):
        from . import hr_trips
        return hr_trips.step_due(db, c, code)
    if c.kind in STAGE3_KINDS:
        from . import hr_stage3
        return hr_stage3.step_due(db, c, code)
    if c.kind in STAGE4_KINDS:
        from . import hr_stage4
        return hr_stage4.step_due(db, c, code)
    if c.kind in STAGE5_KINDS:
        from . import hr_stage5
        return hr_stage5.step_due(db, c, code)
    return None


def sheet_pay_due(db: Session, employer_id: str, kind: str, period: date) -> Optional[date]:
    field = "advance_day" if kind == "advance" else "salary_day" if kind == "salary" else None
    if not field:
        return None
    d = setting_int(db, employer_id, "salary_pay_days", field, period)
    if d is None:
        return None
    m = period if kind == "advance" else next_month(period)
    nxt = next_month(m)
    day = min(d, (nxt - timedelta(days=1)).day)
    due = m.replace(day=day)
    while not CAL.is_workday(due):   # ст. 136 ТК: совпал с выходным — выплата накануне
        due -= timedelta(days=1)
    return due


def refresh_due(db: Session, c: HrCase) -> None:
    c.due_on = step_due(db, c, c.step) if c.status == "open" and c.step else None
    if c.first_due_on is None:
        c.first_due_on = c.due_on


# ------------------------------------------------------------------ вывод (с маскированием)

def _name(db: Session, uid: Optional[str], cache: dict) -> str:
    if not uid:
        return ""
    if uid not in cache:
        u = db.get(User, uid)
        cache[uid] = u.display_name if u else ""
    return cache[uid]


def absence_out(db: Session, user, a: HrAbsence, emp: Optional[HrEmployee] = None, names: Optional[dict] = None) -> dict:
    """Серверное маскирование: без права hr_sick больничный уходит как «Отсутствие» без номера, источника и дела."""
    names = names if names is not None else {}
    sick_ok = can_sick(user)
    masked = a.kind == "sick" and not sick_ok
    emp = emp or db.get(HrEmployee, a.employee_id)
    out = {"id": a.id, "employee_id": a.employee_id, "employee": hc.full_name(emp) if emp else "", "employment_id": a.employment_id,
           "employer_id": a.employer_id, "kind": "absence" if masked else a.kind, "kind_label": MASKED if masked else ABSENCE_KINDS[a.kind],
           "date_from": a.date_from, "date_to": a.date_to, "status": a.status, "version": a.version,
           "zup_posted": a.zup_posted_on is not None, "cancel_reason": a.cancel_reason}
    if not masked:
        out.update({"zup_posted_on": a.zup_posted_on, "zup_doc_no": a.zup_doc_no, "zup_confirm": a.zup_confirm,
                    "zup_confirm_label": CONFIRM.get(a.zup_confirm, ""), "case_id": a.case_id, "by_schedule": a.by_schedule})
        if a.kind == "sick":
            out["has_eln_no"] = bool(a.ext_no_enc)
    return out


def entry_out(db: Session, e: HrCaseEntry, names: dict) -> dict:
    return {"id": e.id, "action": e.action, "step": e.step, "confirm": e.confirm, "confirm_label": CONFIRM.get(e.confirm, ""),
            "ext_no": e.ext_no, "ext_date": e.ext_date, "data": e.data or {}, "comment": e.comment,
            "actor": _name(db, e.actor_id, names), "at": e.at}


def case_out(db: Session, user, c: HrCase, today: date, full: bool = False, names: Optional[dict] = None) -> dict:
    names = names if names is not None else {}
    t = TEMPLATES[c.kind]
    emp = db.get(HrEmployee, c.employee_id) if c.employee_id else None
    sd = step_def(c, c.step) if c.step else None
    done_steps = done_codes(db, c)
    out = {"id": c.id, "number": c.number, "kind": c.kind, "title": t["title"], "template_version": c.template_version,
           "employer_id": c.employer_id, "employee_id": c.employee_id, "employee": hc.full_name(emp) if emp else "",
           "period": c.period, "step": c.step, "step_title": sd["title"] if sd else "", "phase": sd["phase"] if sd else "Архив",
           "status": c.status, "due_on": c.due_on, "due_set": c.due_on is not None or not c.step or c.status != "open",
           "overdue": bool(c.status == "open" and c.due_on and c.due_on < today), "deferred_to": c.deferred_to,
           "owner_id": c.owner_id, "owner": _name(db, c.owner_id, names), "watcher_ids": c.watcher_ids or [],
           "priority": c.priority, "version": c.version, "absence_id": c.absence_id, "sheet_id": c.sheet_id,
           "steps": [{"code": s["code"], "title": s["title"], "phase": s["phase"], "need": s["need"], "hint": s["hint"],
                      "state": "done" if s["code"] in done_steps else "current" if s["code"] == c.step else "todo"}
                     for s in t["steps"]],
           "progress": [len(done_steps), len(t["steps"])]}
    if c.absence_id:
        out["absence"] = absence_out(db, user, db.get(HrAbsence, c.absence_id), emp, names)
    if c.sheet_id:
        out["sheet"] = sheet_out(db, user, db.get(HrPayrollSheet, c.sheet_id), names)
        from . import hr_stage4
        out["sheet"].update(hr_stage4.sheet_extra(db, user, c, full, names))
    if c.kind in ("trip", "advance_report", "timesheet"):
        from . import hr_trips
        out.update(hr_trips.extra_out(db, user, c, full, names))
    if c.kind in STAGE3_KINDS:
        from . import hr_stage3
        out.update(hr_stage3.extra_out(db, user, c, full, names))
    if c.kind in STAGE4_KINDS:
        from . import hr_stage4
        out.update(hr_stage4.extra_out(db, user, c, full, names))
    if c.kind in STAGE5_KINDS:
        from . import hr_stage5
        out.update(hr_stage5.extra_out(db, user, c, full, names))
    if full:
        out["history"] = [entry_out(db, e, names) for e in db.scalars(select(HrCaseEntry).where(HrCaseEntry.case_id == c.id)
                                                                       .order_by(HrCaseEntry.at, HrCaseEntry.id))]
        out["links"] = [link_out(db, ln) for ln in db.scalars(select(HrCaseLink).where(HrCaseLink.case_id == c.id))]
        out["files"] = [{"id": f.id, "step": f.step, "file_name": f.file_name, "size": f.size, "uploaded_at": f.uploaded_at,
                         "by": _name(db, f.uploaded_by, names), "archived": f.archived}
                        for f in db.scalars(select(HrCaseFile).where(HrCaseFile.case_id == c.id).order_by(HrCaseFile.uploaded_at))]
        if c.employee_id:
            out["balance"] = balance_out(db, c.employee_id, c.employment_id, names)
    return out


def link_out(db: Session, ln: HrCaseLink) -> dict:
    out = {"kind": ln.kind, "target_id": ln.target_id}
    if ln.kind == "office_doc":
        d = db.get(OfficeDoc, ln.target_id)
        out.update({"number": d.number if d else "", "status": d.status if d else "", "signed": bool(d and d.status in SIGNED),
                    "link": f"/office?doc={ln.target_id}"})
    elif ln.kind == "work_task":
        from ..models import WorkTask
        t = db.get(WorkTask, ln.target_id)
        out.update({"number": f"№ {t.seq}" if t else "", "status": t.status if t else "", "link": f"/tasks?task={ln.target_id}"})
    return out


def sheet_out(db: Session, user, s: HrPayrollSheet, names: Optional[dict] = None) -> dict:
    """Сумма не отдаётся в списках вовсе: только признак и отдельный запрос с записью в журнал (право hr_payroll)."""
    names = names if names is not None else {}
    return {"id": s.id, "employer_id": s.employer_id, "period": s.period, "kind": s.kind, "kind_label": SHEET_KINDS[s.kind],
            "ext_no": s.ext_no, "ext_date": s.ext_date, "headcount": s.headcount, "has_amount": bool(s.amount_enc),
            "amount_visible": user.can("hr_payroll", READ), "pay_due": s.pay_due, "review_status": s.review_status,
            "handover_status": s.handover_status, "handover_to": _name(db, s.handover_to, names), "handover_on": s.handover_on,
            "paid_status": s.paid_status, "paid_on": s.paid_on, "paid_confirm": s.paid_confirm,
            "paid_confirm_label": CONFIRM.get(s.paid_confirm, ""), "finance_obligation_id": s.finance_obligation_id,
            "case_id": s.case_id, "version": s.version}


def balance_out(db: Session, employee_id: str, employment_id: Optional[str], names: dict) -> Optional[dict]:
    q = select(HrVacationBalance).where(HrVacationBalance.employee_id == employee_id)
    if employment_id:
        q = q.where(HrVacationBalance.employment_id == employment_id)
    b = db.scalar(q.order_by(HrVacationBalance.recorded_at.desc()).limit(1))
    if b is None:
        return None
    return {"days": b.days, "as_of": b.as_of, "source": b.source, "source_label": "подтверждено вручную" if b.source == "manual" else CONFIRM.get(b.source, ""),
            "comment": b.comment, "recorded_by": _name(db, b.recorded_by, names), "recorded_at": b.recorded_at}


# ------------------------------------------------------------------ маршрут

def done_codes(db: Session, c: HrCase) -> set[str]:
    """Пройденные шаги — из истории (возврат шага — запись reopen отменяет предыдущее закрытие)."""
    done: set[str] = set()
    for e in db.scalars(select(HrCaseEntry).where(HrCaseEntry.case_id == c.id).order_by(HrCaseEntry.at, HrCaseEntry.id)):
        if e.action == "step":
            done.add(e.step)
        elif e.action == "reopen":
            done.discard(e.step)
    return done


def entry(db: Session, c: HrCase, user, action: str, step: str = "", confirm: str = "", ext_no: str = "", ext_date: Optional[date] = None,
          data: Optional[dict] = None, comment: str = "", idem_key: Optional[str] = None) -> HrCaseEntry:
    e = HrCaseEntry(case_id=c.id, action=action, step=step, confirm=confirm, ext_no=(ext_no or "")[:64], ext_date=ext_date,
                    data=data or {}, comment=(comment or "").strip(), idem_key=idem_key, actor_id=user.id if user else None,
                    at=datetime.now(timezone.utc))   # время записи, а не начала транзакции: порядок записей одного запроса сохраняется
    db.add(e)
    db.flush()
    return e


def _create_case(db: Session, user, kind: str, employer_id: str, idem_key: Optional[str], **kw) -> HrCase:
    from .numbering import next_seq
    t = TEMPLATES[kind]
    seq = next_seq(db, f"hr_case_{t['prefix']}", 0, 1)
    c = HrCase(number=f"HR-{t['prefix']}-{seq:04d}", employer_id=employer_id, kind=kind, template_version=t["version"],
               sensitivity="sick" if kind == "sick" else "normal", step=t["steps"][0]["code"], status="open",
               owner_id=kw.pop("owner_id", None) or (user.id if user else None), idem_key=idem_key, created_by=user.id if user else None, **kw)
    db.add(c)
    db.flush()
    entry(db, c, user, "create", data={"template": kind, "version": t["version"]})
    return c


def existing(db: Session, idem_key: Optional[str]) -> Optional[HrCase]:
    return db.scalar(select(HrCase).where(HrCase.idem_key == idem_key)) if idem_key else None


def employment_in_scope(db: Session, user, employment_id: str) -> tuple[HrEmployment, HrEmployee]:
    m = db.get(HrEmployment, employment_id)
    if m is None or not hc.in_scope(scope(db, user), m.employer_id):
        raise HTTPException(404, "Трудовые отношения не найдены")
    return m, db.get(HrEmployee, m.employee_id)


def overlapping(db: Session, employee_id: str, d1: date, d2: Optional[date], skip_id: str = "") -> list[HrAbsence]:
    end = d2 or date(9999, 12, 31)
    rows = db.scalars(select(HrAbsence).where(HrAbsence.employee_id == employee_id, HrAbsence.status != "cancelled",
                                              HrAbsence.date_from <= end,
                                              or_(HrAbsence.date_to.is_(None), HrAbsence.date_to >= d1))).all()
    return [r for r in rows if r.id != skip_id]


def open_absence_case(db: Session, user, kind: str, employment_id: str, date_from: date, date_to: Optional[date],
                      eln_no: str = "", by_schedule: bool = True, owner_id: Optional[str] = None, idem_key: Optional[str] = None,
                      comment: str = "") -> HrCase:
    from . import hr_crypto
    if (c := existing(db, idem_key)) is not None:
        return c
    need(user, "hr_cases", EDIT, "Дела ведут сотрудники с правом «Дела и процессы: правка»")
    if kind == "sick":
        need(user, "hr_sick", EDIT, "Больничный оформляет бухгалтер по заработной плате")
    m, emp = employment_in_scope(db, user, employment_id)
    if date_to and date_to < date_from:
        raise HTTPException(422, "Дата окончания раньше даты начала")
    if kind == "vacation" and not date_to:
        raise HTTPException(422, "Укажите даты отпуска")
    if date_from < m.start_date or (m.end_date and (date_to or date_from) > m.end_date):
        raise HTTPException(422, "Даты вне периода трудовых отношений")
    guard_open(db, m.employer_id, months_between(date_from, date_to))
    if overlapping(db, emp.id, date_from, date_to):
        raise HTTPException(409, "Пересекается с другим отсутствием сотрудника — проверьте даты")
    a = HrAbsence(employer_id=m.employer_id, employee_id=emp.id, employment_id=m.id, kind=kind, date_from=date_from, date_to=date_to,
                  status="planned", by_schedule=by_schedule, created_by=user.id)
    db.add(a)
    db.flush()
    if eln_no.strip():
        a.ext_no_enc, a.kid = hr_crypto.seal(eln_no.strip()[:64], f"absence|{a.id}")
    c = _create_case(db, user, kind, m.employer_id, idem_key, employee_id=emp.id, employment_id=m.id, absence_id=a.id,
                     period=month_of(date_from), owner_id=owner_id)
    a.case_id = c.id
    if comment.strip():
        entry(db, c, user, "comment", comment=comment)
    refresh_due(db, c)
    return c


def create_sheet_case(db: Session, user, employer_id: str, period: date, kind: str, ext_no: str, ext_date: Optional[date],
                      headcount: Optional[int], amount: Optional[float], pay_due: Optional[date], owner_id: Optional[str],
                      idem_key: Optional[str]) -> HrCase:
    from . import hr_crypto
    if (c := existing(db, idem_key)) is not None:
        return c
    need(user, "hr_cases", EDIT, "Ведомости регистрируют сотрудники с правом «Дела и процессы: правка»")
    if kind not in SHEET_KINDS:
        raise HTTPException(422, "Вид ведомости — из списка")
    if not hc.in_scope(scope(db, user), employer_id):
        raise HTTPException(404, "Работодатель не найден")
    if not ext_no.strip() or not ext_date:
        raise HTTPException(422, "Укажите номер и дату ведомости из ЗУП")
    if amount is not None and not user.can("hr_payroll", EDIT):
        raise HTTPException(403, "Сумму ведомости вносит сотрудник с правом «Оплата труда: правка»")
    period = month_of(period)
    guard_open(db, employer_id, [period])
    dup = db.scalar(select(HrPayrollSheet.id).where(HrPayrollSheet.employer_id == employer_id, HrPayrollSheet.period == period,
                                                    HrPayrollSheet.kind == kind, HrPayrollSheet.ext_no == ext_no.strip()))
    if dup:
        raise HTTPException(409, "Ведомость с таким номером за этот месяц уже зарегистрирована")
    s = HrPayrollSheet(employer_id=employer_id, period=period, kind=kind, ext_no=ext_no.strip()[:64], ext_date=ext_date,
                       headcount=headcount, pay_due=pay_due or sheet_pay_due(db, employer_id, kind, period), created_by=user.id)
    db.add(s)
    db.flush()
    if amount is not None:
        s.amount_enc, s.kid = hr_crypto.seal(round(float(amount), 2), f"sheet|{s.id}")
    c = _create_case(db, user, "payroll_sheet", employer_id, idem_key, sheet_id=s.id, period=period, owner_id=owner_id)
    s.case_id = c.id
    entry(db, c, user, "step", step="register", confirm="manual", ext_no=s.ext_no, ext_date=ext_date,
          data={"fields": ["ext_no", "ext_date", "headcount"] + (["amount"] if amount is not None else [])})
    c.step = "review"
    refresh_due(db, c)
    return c


def _linked_signed_order(db: Session, c: HrCase) -> Optional[OfficeDoc]:
    for ln in db.scalars(select(HrCaseLink).where(HrCaseLink.case_id == c.id, HrCaseLink.kind == "office_doc")):
        d = db.get(OfficeDoc, ln.target_id)
        if d is not None and d.status in SIGNED:
            return d
    return None


def complete_step(db: Session, user, c: HrCase, code: str, version: Optional[int], ext_no: str = "", ext_date: Optional[date] = None,
                  comment: str = "", data: Optional[dict] = None, idem_key: Optional[str] = None) -> HrCase:
    """Закрыть текущий шаг. Все проверки — на сервере: прямой вызов API не обходит ни порядок, ни право, ни подтверждение."""
    from . import hr_crypto
    data = data or {}
    if idem_key and db.scalar(select(HrCaseEntry.id).where(HrCaseEntry.idem_key == idem_key)):
        return c   # повтор того же запроса: шаг уже закрыт
    need(user, "hr_cases", EDIT, "Шаги дела закрывают сотрудники с правом «Дела и процессы: правка»")
    if c.sensitivity == "sick":
        need(user, "hr_sick", EDIT, "Шаги больничного ведёт бухгалтер по заработной плате")
    check_version(c, version)
    if c.status != "open":
        raise HTTPException(409, "Дело уже закрыто или отменено")
    if code != c.step:
        raise HTTPException(409, "Шаги закрываются по порядку — сначала текущий шаг")
    sd = step_def(c, code)
    guard_open(db, c.employer_id, case_months(db, c))
    files = db.scalar(select(HrCaseFile.id).where(HrCaseFile.case_id == c.id, HrCaseFile.step == code, HrCaseFile.archived.is_(False)).limit(1))
    ext_no = (ext_no or "").strip()
    need_ = sd["need"]
    confirm = "manual"
    fields: list[str] = []
    a = db.get(HrAbsence, c.absence_id) if c.absence_id else None
    sh = db.get(HrPayrollSheet, c.sheet_id) if c.sheet_id else None
    if need_ == "ext" and (not ext_no or not ext_date):
        raise HTTPException(422, "Укажите номер и дату документа во внешней системе")
    if need_ == "ext_or_file" and not files and not (ext_no and ext_date):
        raise HTTPException(422, "Нужно подтверждение: номер с датой или приложенный файл")
    if need_ == "date" and not ext_date:
        raise HTTPException(422, "Укажите дату")
    if need_ == "balance":
        b = balance_out(db, c.employee_id, c.employment_id, {})
        if b is None:
            raise HTTPException(422, "Внесите остаток отпуска из ЗУП (с датой, на которую он посчитан)")
        days = (a.date_to - a.date_from).days + 1 if a and a.date_to else 0
        if days > b["days"] and not comment.strip():
            raise HTTPException(422, f"Отпуск {days} дн. больше остатка {b['days']:g} дн. — укажите основание в комментарии")
        if overlapping(db, c.employee_id, a.date_from, a.date_to, skip_id=a.id):
            raise HTTPException(409, "Даты пересекаются с другим отсутствием сотрудника")
        confirm = "crm"
        data = {**data, "balance_days": b["days"], "balance_as_of": str(b["as_of"]), "absence_days": days}
        from . import hr_stage3   # этап 3: сверка с утверждённым графиком; отклонение — только с согласованием руководителя
        confirm, data = hr_stage3.vacation_schedule_check(db, user, c, a, ext_no, ext_date, bool(files), confirm, data)
    if need_ == "order":
        d = _linked_signed_order(db, c)
        if d is None:
            raise HTTPException(409, "Приказ в Канцелярии ещё не подписан — шаг закроется после подписания")
        confirm, ext_no, ext_date = "crm", d.number or "", d.signed_on or d.reg_date
        data = {**data, "office_doc_id": d.id}
    if need_ == "close":
        if not ext_date:
            raise HTTPException(422, "Укажите последний день нетрудоспособности")
        if ext_date < a.date_from:
            raise HTTPException(422, "Дата закрытия раньше даты открытия")
        if overlapping(db, a.employee_id, a.date_from, ext_date, skip_id=a.id):
            raise HTTPException(409, "Период пересекается с другим отсутствием сотрудника")
        guard_open(db, c.employer_id, months_between(a.date_from, ext_date))
        a.date_to = ext_date
        bump(a)
        fields.append("date_to")
    if need_ == "review":
        res = data.get("result")
        if res not in ("ok", "issues"):
            raise HTTPException(422, "Укажите результат проверки: без замечаний или есть замечания")
        if res == "issues":
            if not comment.strip():
                raise HTTPException(422, "Опишите замечания")
            sh.review_status = "issues"
            bump(sh)
            entry(db, c, user, "comment", step=code, comment=comment, data={"review": "issues"}, idem_key=idem_key)
            bump(c)
            return c   # замечания не закрывают шаг: после исправления — повторная проверка
        sh.review_status = "ok"
        bump(sh)
        confirm = "crm"
    if need_ == "handover":
        to = data.get("handover_to")
        if not to or not db.get(User, to) or not ext_date:
            raise HTTPException(422, "Укажите, кому и когда передана ведомость")
        sh.handover_status, sh.handover_to, sh.handover_on = "done", to, ext_date
        bump(sh)
        confirm = "crm"
    from . import hr_trips
    if need_ in hr_trips.NEEDS:
        confirm, ext_no, ext_date, data, more, stop = hr_trips.on_step(db, user, c, code, need_, ext_no, ext_date, comment, data,
                                                                       bool(files), idem_key)
        fields += more
        if stop:
            return c   # расхождения не закрывают шаг
    from . import hr_stage3
    if need_ in hr_stage3.NEEDS:
        confirm, ext_no, ext_date, data, more, stop = hr_stage3.on_step(db, user, c, code, need_, ext_no, ext_date, comment, data,
                                                                        bool(files), idem_key)
        fields += more
        if stop:
            return c
    from . import hr_stage4
    if need_ in hr_stage4.NEEDS:
        confirm, ext_no, ext_date, data, more, stop = hr_stage4.on_step(db, user, c, code, need_, ext_no, ext_date, comment, data,
                                                                        bool(files), idem_key)
        fields += more
        if stop:
            return c
    from . import hr_stage5
    if need_ in hr_stage5.NEEDS:
        confirm, ext_no, ext_date, data, more, stop = hr_stage5.on_step(db, user, c, code, need_, ext_no, ext_date, comment, data,
                                                                        bool(files), idem_key)
        fields += more
        if stop:
            return c
    if need_ == "handover" and sh is not None:
        hr_stage4.before_handover(db, c, sh)
    if need_ == "order" and c.kind == "vacation_schedule":
        hr_stage3.schedule_approved(db, user, c, data.get("office_doc_id"), ext_date)
    # побочные эффекты шагов
    if code == "open" and c.kind == "sick":
        if data.get("eln_no"):
            a.ext_no_enc, a.kid = hr_crypto.seal(str(data["eln_no"]).strip()[:64], f"absence|{a.id}")
            fields.append("eln_no")
        data.pop("eln_no", None)
        a.status = "confirmed"
        a.date_from = ext_date if ext_date and ext_date <= (a.date_to or ext_date) else a.date_from
        ext_no = ""   # номер ЭЛН — только в зашифрованном поле отсутствия, не в истории
    if code == "zup" and a is not None:
        a.zup_posted_on, a.zup_doc_no, a.zup_confirm = ext_date, ext_no, "manual"
        a.status = "confirmed"
        bump(a)
    if code == "pay" and sh is not None:
        sh.paid_status, sh.paid_on, sh.paid_confirm = "confirmed", ext_date, "manual"
        bump(sh)
        hr_stage4.on_sheet_paid(db, user, sh)   # этап 4: выплата → дело НДФЛ за половину месяца выплаты
    data = {k: v for k, v in data.items() if k not in ("amount",)}
    if fields:
        data["fields"] = fields
    entry(db, c, user, "step", step=code, confirm=confirm, ext_no=ext_no, ext_date=ext_date, data=data, comment=comment, idem_key=idem_key)
    hr_stage4.after_step(db, user, c, code, ext_date)
    hr_stage5.after_step(db, user, c, code, ext_no, ext_date)
    return advance(db, user, c)


def advance(db: Session, user, c: HrCase) -> HrCase:
    """После записи о закрытии шага: следующий непройденный шаг или завершение дела."""
    steps = [s["code"] for s in tpl(c)["steps"]]
    done = done_codes(db, c)
    nxt = next((s for s in steps if s not in done), None)
    c.step = nxt or ""
    if nxt is None:
        c.status, c.closed_at = "done", datetime.now(timezone.utc)
        entry(db, c, user, "done")
    refresh_due(db, c)
    bump(c)
    return c


def cancel_case(db: Session, user, c: HrCase, version: Optional[int], reason: str) -> HrCase:
    need(user, "hr_cases", EDIT)
    if c.sensitivity == "sick":
        need(user, "hr_sick", EDIT, "Больничный ведёт бухгалтер по заработной плате")
    check_version(c, version)
    if c.status != "open":
        raise HTTPException(409, "Дело уже закрыто или отменено")
    if not reason.strip():
        raise HTTPException(422, "Укажите причину отмены")
    guard_open(db, c.employer_id, case_months(db, c))
    if c.absence_id:
        a = db.get(HrAbsence, c.absence_id)
        if a.zup_posted_on:
            raise HTTPException(409, "Отсутствие уже проведено в ЗУП — сначала сторнируйте документ в ЗУП, затем отмените дело с причиной")
        a.status, a.cancel_reason = "cancelled", reason.strip()
        bump(a)
    from . import hr_trips
    hr_trips.on_cancel(db, user, c)
    from . import hr_stage3
    hr_stage3.on_cancel(db, user, c)
    from . import hr_stage4
    hr_stage4.on_cancel(db, user, c)
    from . import hr_stage5
    hr_stage5.on_cancel(db, user, c)
    c.status, c.step, c.due_on, c.closed_at = "cancelled", "", None, datetime.now(timezone.utc)
    entry(db, c, user, "cancel", comment=reason)
    bump(c)
    return c


def defer_case(db: Session, user, c: HrCase, version: Optional[int], to: date, reason: str) -> HrCase:
    """Осознанный перенос на следующий период: с причиной и новой датой — тогда дело не блокирует закрытие месяца."""
    need(user, "hr_cases", EDIT)
    check_version(c, version)
    if c.status != "open":
        raise HTTPException(409, "Дело уже закрыто или отменено")
    if not reason.strip():
        raise HTTPException(422, "Укажите причину переноса")
    if c.period and to < next_month(c.period):
        raise HTTPException(422, "Новая дата — в следующем периоде или позже")
    c.deferred_to = to
    entry(db, c, user, "defer", ext_date=to, comment=reason)
    bump(c)
    return c


def assign_case(db: Session, user, c: HrCase, version: Optional[int], owner_id: Optional[str], watcher_ids: Optional[list[str]]) -> HrCase:
    from .access_service import perms_for
    need(user, "hr_cases", EDIT)
    check_version(c, version)
    grp = "hr_sick" if c.sensitivity == "sick" else "hr_cases"
    for uid in ([owner_id] if owner_id else []) + list(watcher_ids or []):
        u = db.get(User, uid)
        if u is None or not u.is_active or perms_for(db, u).get(grp, 0) < READ:
            raise HTTPException(422, "Ответственный и наблюдатели — из сотрудников с доступом к делам «Персонала»")
    if owner_id:
        c.owner_id = owner_id
    if watcher_ids is not None:
        c.watcher_ids = list(dict.fromkeys(watcher_ids))
    entry(db, c, user, "assign", data={"owner": bool(owner_id), "watchers": len(c.watcher_ids or [])})
    bump(c)
    return c


def make_order_draft(db: Session, user, c: HrCase) -> OfficeDoc:
    """Черновик приказа об отпуске в Канцелярии (как приказы «Персонала»): регистрирует и подписывает Канцелярия."""
    from . import office as office_svc
    from .deal_service import audit, notify
    need(user, "hr_cases", EDIT)
    if c.kind not in ("vacation", "trip", "vacation_schedule") or c.step != "order":
        raise HTTPException(409, "Черновик приказа создаётся на шаге «Приказ»")
    for ln in db.scalars(select(HrCaseLink).where(HrCaseLink.case_id == c.id, HrCaseLink.kind == "office_doc")):
        d = db.get(OfficeDoc, ln.target_id)
        if d is not None and d.status != "cancelled":
            raise HTTPException(409, f"Приказ уже есть: {d.number or 'черновик'} — откройте его в Канцелярии")
    if c.kind == "vacation_schedule":
        from . import hr_stage3
        return hr_stage3.schedule_order_draft(db, user, c)
    a = db.get(HrAbsence, c.absence_id)
    e = db.get(HrEmployee, c.employee_id)
    ini = "".join(f"{x[0]}." for x in (e.first_name, e.middle_name) if x)
    days = (a.date_to - a.date_from).days + 1
    if c.kind == "trip":
        from .hr_trips import trip_of
        t = trip_of(db, c)
        subject = f"О направлении работника в командировку: {e.last_name} {ini}".strip()
        body = (f"Направить {hc.full_name(e)} в командировку: {t.destination}, на {days} календарных дней "
                f"с {a.date_from:%d.%m.%Y} по {a.date_to:%d.%m.%Y}.\nЦель: {t.purpose}.\nОснование: служебная записка.")
    else:
        subject = f"О предоставлении ежегодного оплачиваемого отпуска: {e.last_name} {ini}".strip()
        body = (f"Предоставить {hc.full_name(e)} ежегодный оплачиваемый отпуск на {days} календарных дней "
                f"с {a.date_from:%d.%m.%Y} по {a.date_to:%d.%m.%Y}.\nОснование: {'график отпусков' if a.by_schedule else 'заявление работника'}.")
    doc = OfficeDoc(entity_id=c.employer_id, kind="order", category="hr", subject=subject[:512],
                    summary=f"Сформирован в «Персонале» по делу {c.number}", body=body, effective_on=a.date_from, status="draft",
                    created_by=user.id, files=[], history=[], comments=[], pay_restricted=False, viewer_ids=[], planned_acks=[])
    db.add(doc)
    db.flush()
    office_svc.hist(doc, user.id, "created", f"из «Персонала», дело {c.number}")
    db.add(HrCaseLink(case_id=c.id, kind="office_doc", target_id=doc.id, created_by=user.id))
    entry(db, c, user, "link", step="order", confirm="crm", data={"office_doc_id": doc.id})
    audit(db, user.id, None, "hr_case", c.id, "order_draft", after={"office_doc_id": doc.id})
    from ..api.hr_orders import _office_hr_editors
    for uid in _office_hr_editors(db, exclude=user.id):
        notify(db, None, uid, "office_hr_order", None, f"Приказ по личному составу на регистрацию: {subject}", f"/office?doc={doc.id}")
    bump(c)
    return doc


def make_task(db: Session, user, c: HrCase, assignee_id: str, due_on: Optional[date]) -> Any:
    """Поручение по делу — обычная задача CRM со ссылкой на дело. Название нейтральное: для больничного — «Отсутствие»."""
    from . import work_tasks as wt
    from .access_service import perms_for
    need(user, "hr_cases", EDIT)
    u = db.get(User, assignee_id)
    grp = "hr_sick" if c.sensitivity == "sick" else "hr_cases"
    if u is None or not u.is_active or perms_for(db, u).get(grp, 0) < READ:
        raise HTTPException(422, "Исполнитель — из сотрудников с доступом к делу")
    sd = step_def(c, c.step) if c.step else None
    what = "отсутствие" if c.sensitivity == "sick" else (sd["title"].lower() if sd else TEMPLATES[c.kind]["title"].lower())
    t = wt.create(db, user, {"title": f"Дело {c.number}: {what}", "details": f"Открыть дело: /hr?tab=cases&case={c.id}",
                             "assignee_ids": [assignee_id], "due_on": due_on or c.due_on, "project": "Персонал"})
    t.hr_case_id = c.id
    db.add(HrCaseLink(case_id=c.id, kind="work_task", target_id=t.id, created_by=user.id))
    entry(db, c, user, "link", data={"work_task_id": t.id})
    bump(c)
    return t
