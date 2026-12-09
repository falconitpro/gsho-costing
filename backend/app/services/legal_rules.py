"""Юридический анализ договора заказчика (юридический блок, этап 4): версионируемые правила «БЕРГ-ХАУС — продавец», разбор договора
на пункты, замечания с критичностью и предлагаемой редакцией; опционально — дополнение внешним ИИ (адаптер adapters/llm.py).

Протокол разногласий — всегда черновик «проверить юристу». Внутренние поля замечаний (риск, обоснование, правило, версия правил)
в протокол не попадают — только пункт, редакция заказчика, редакция БЕРГ-ХАУС и комментарий.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from docx import Document

RULES_VERSION = "2026.11-seller-1"
SEVERITY = {"critical": "критический", "major": "существенный", "minor": "технический"}
GROUPS = {"subject": "Предмет и состав поставки", "price": "Цена, валюта и НДС", "payment": "Порядок оплаты", "advance": "Предоплата и возврат аванса", "delivery": "Сроки поставки",
          "risk": "Переход рисков и права собственности", "acceptance": "Порядок приёмки", "nonconformity": "Технические несоответствия", "warranty": "Гарантия",
          "penalty": "Неустойки и ограничение ответственности", "force": "Форс-мажор", "law": "Применимое право и арбитраж", "language": "Языковые версии",
          "authority": "Полномочия подписантов", "bank": "Порядок изменения банковских реквизитов", "appendix": "Соответствие приложений основному договору"}

CLAUSE_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(.*)$")


@dataclass
class Clause:
    no: str
    text: str
    index: int            # порядковый номер абзаца в документе (для подстановки)
    section: str = ""     # ближайший заголовок раздела


@dataclass
class Finding:
    rule: str
    group: str
    severity: str
    clause: str
    client_text: str
    our_text: str
    comment: str = ""
    risk: str = ""        # служебно (внутреннее)
    rationale: str = ""   # служебно
    source: str = "rules" # rules | ai
    rules_version: str = RULES_VERSION


# ------------------------------------------------------------------ правила продавца (профиль «БЕРГ-ХАУС — продавец»)
# topic — regex для поиска пункта по теме; bad — regex, при совпадении в найденном пункте замечание ставится;
# missing — если пунктов по теме нет вовсе, замечание «положение отсутствует» с предлагаемой редакцией.
RULES: list[dict[str, Any]] = [
    {"code": "PAY-POSTPAY", "group": "payment", "severity": "critical", "topic": r"оплат|платеж|платёж|расч[её]т", "bad": r"(100\s?%|полн\w+ оплат\w+|оплат\w+ в течение \d+ .{0,20}(после|с момента|с даты) (поставк|получен|подписани\w+ (акта|товарн)|приемк|приёмк))",
     "our": "Оплата производится в следующем порядке: аванс 30 % от стоимости Оборудования — в течение 5 (пяти) банковских дней с даты подписания Договора; 70 % — безотзывным покрытым аккредитивом, раскрываемым против отгрузочных документов, либо в течение 5 банковских дней с даты уведомления о готовности Оборудования к отгрузке.",
     "risk": "Постоплата перекладывает на продавца финансирование производства и валютный риск до получения средств.", "rationale": "Поставщику уплачивается аванс до начала производства; без аванса клиента кассовый разрыв ложится на БЕРГ-ХАУС."},
    {"code": "ADV-RETURN", "group": "advance", "severity": "major", "topic": r"аванс|предоплат", "bad": r"возвра\w+ аванс\w* .{0,40}(в течение \d+|по первому требованию|безусловн)",
     "our": "Возврат аванса производится только при расторжении Договора по вине Поставщика, за вычетом документально подтверждённых затрат Поставщика на изготовление и доставку Оборудования, в течение 30 банковских дней с даты получения оплаты от завода-изготовителя.",
     "risk": "Безусловный возврат аванса невозможен — аванс уже перечислен заводу.", "rationale": "Аванс клиента направляется на предоплату заводу; его возврат по первому требованию не обеспечен."},
    {"code": "PRICE-FX", "group": "price", "severity": "major", "topic": r"цен[аы]|стоимост", "bad": r"(твёрд|тверд)\w+ и (не подлежит|не может быть) изменен|цена .{0,30}(фиксирован|неизменн)",
     "our": "Цена Договора определена исходя из курса валюты закупки к рублю на дату подписания Договора. При изменении курса более чем на 3 % на дату платежа цена соответствующей части пересчитывается пропорционально изменению курса, что оформляется дополнительным соглашением.",
     "risk": "Твёрдая рублёвая цена при закупке в валюте — курсовой риск целиком на продавце.", "rationale": "Оборудование закупается в CNY/USD; валютная оговорка защищает маржу."},
    {"code": "VAT", "group": "price", "severity": "minor", "topic": r"НДС|налог на добавленную", "bad": r"без НДС|НДС не облагается", "missing": True,
     "our": "Цена Договора включает НДС по ставке, установленной законодательством Российской Федерации на дату отгрузки.",
     "risk": "Неверное указание НДС ведёт к спорам о сумме к оплате.", "rationale": "Продажа в РФ облагается НДС 20 %."},
    {"code": "DELIV-FIXED", "group": "delivery", "severity": "major", "topic": r"срок\w* поставк|поставк\w+ .{0,30}в течение|срок\w* передач", "bad": r"(календарн|рабоч)\w+ дн\w+ с (даты|момента) (подписани|заключени)\w+ (настоящего )?договора",
     "our": "Срок поставки — {{delivery_days}} календарных дней с даты получения Поставщиком аванса (открытия аккредитива). Срок продлевается соразмерно просрочке Покупателя по оплате и предоставлению сведений, необходимых для изготовления Оборудования.",
     "risk": "Отсчёт срока от подписания, а не от аванса: просрочка оплаты клиентом превращается в просрочку поставки продавца.", "rationale": "Производство на заводе начинается после аванса."},
    {"code": "RISK-TRANSFER", "group": "risk", "severity": "major", "topic": r"риск\w* (случайн|гибел|утрат)|право собственност|переход\w+ (права|риск)", "bad": r"(с момента|с даты) (ввода в эксплуатаци|подписани\w+ акта (ввода|приемки|приёмки)|монтаж|пуско)",
     "our": "Право собственности на Оборудование и риск его случайной гибели или повреждения переходят к Покупателю с момента передачи Оборудования перевозчику (первому перевозчику) на складе Поставщика либо в ином согласованном пункте, что подтверждается транспортной накладной.",
     "risk": "Риски до ввода в эксплуатацию означают ответственность за хранение и монтаж на площадке клиента.", "rationale": "Продавец не контролирует Оборудование после передачи перевозчику."},
    {"code": "ACCEPT-TERM", "group": "acceptance", "severity": "major", "topic": r"при[её]мк|акт\w* при[её]м", "bad": r"в течение (\d{2,3}) (календарн|рабоч)\w+ дн", "threshold_days": 10,
     "our": "Приёмка Оборудования по количеству и внешнему виду производится в момент передачи, по качеству — при вводе в эксплуатацию, но не позднее 10 (десяти) рабочих дней с даты поставки. При неподписании акта и непредоставлении мотивированного отказа в указанный срок Оборудование считается принятым.",
     "risk": "Длительная приёмка задерживает платёж и переход рисков; отсутствие «молчаливой приёмки» позволяет не подписывать акт бесконечно.", "rationale": "Платёж по факту приёмки должен иметь предельный срок."},
    {"code": "NONCONF", "group": "nonconformity", "severity": "major", "topic": r"несоответств|недостат\w+ (оборудован|товар)|отступлен", "bad": r"(отказ\w+ от (договора|оборудования|товара)|замен\w+ оборудован\w+ (целиком|полностью)).{0,60}(любом|любых|незначительн)", "missing": True,
     "our": "При выявлении несоответствий технической спецификации Стороны составляют акт; Поставщик устраняет несоответствия за свой счёт в согласованный срок, не превышающий 60 дней. Несущественные отступления, не влияющие на эксплуатационные характеристики, не являются основанием для отказа от приёмки.",
     "risk": "Право отказа от всего Оборудования при любом несоответствии несоразмерно.", "rationale": "Импортное оборудование: устранение, а не отказ."},
    {"code": "WARRANTY", "group": "warranty", "severity": "major", "topic": r"гарант\w+ (срок|обязател|период)|гарантийн", "bad": r"(\d{2}) месяц\w+", "min_months": 12, "max_months": 12,
     "our": "Гарантийный срок — 12 месяцев с даты ввода Оборудования в эксплуатацию, но не более 18 месяцев с даты поставки и не более {{warranty_hours}} моточасов наработки, что наступит ранее. Гарантия не распространяется на расходные материалы, быстроизнашивающиеся детали и последствия нарушения правил эксплуатации.",
     "risk": "Гарантия клиенту длиннее гарантии завода — разрыв покрывает продавец.", "rationale": "Гарантия завода 12 месяцев / наработка."},
    {"code": "PENALTY-CAP", "group": "penalty", "severity": "critical", "topic": r"неустойк|пен[яи]\b|штраф", "bad": r"(\d[,.]?\d*)\s?%.{0,40}(за каждый день|ежедневно)", "max_daily_pct": 0.1,
     "our": "За просрочку поставки Поставщик уплачивает неустойку 0,1 % стоимости не поставленного в срок Оборудования за каждый день просрочки, но не более 5 % его стоимости. Общая ответственность Поставщика по Договору ограничена 10 % цены Договора; упущенная выгода возмещению не подлежит.",
     "risk": "Неограниченная неустойка и упущенная выгода превышают маржу сделки.", "rationale": "Ограничение ответственности — обязательное условие продавца."},
    {"code": "PENALTY-MISSING-BUYER", "group": "penalty", "severity": "major", "topic": r"неустойк\w+ .{0,40}покупател|просрочк\w+ оплат|за просрочку платеж", "missing": True,
     "our": "За просрочку оплаты Покупатель уплачивает неустойку 0,1 % неоплаченной суммы за каждый день просрочки. Поставщик вправе приостановить исполнение до погашения задолженности; сроки поставки продлеваются соразмерно.",
     "risk": "Ответственность только продавца — несимметричные условия.", "rationale": "Зеркальная ответственность сторон."},
    {"code": "FORCE", "group": "force", "severity": "minor", "topic": r"непреодолим|форс-?мажор", "missing": True,
     "our": "Стороны освобождаются от ответственности за неисполнение обязательств вследствие обстоятельств непреодолимой силы, включая запреты и ограничения экспорта/импорта, санкционные ограничения, действия государственных органов и банков, препятствующие расчётам и поставке; сроки продлеваются на период действия таких обстоятельств.",
     "risk": "Без санкционной оговорки продавец отвечает за внешние ограничения поставки и платежей.", "rationale": "Импорт из КНР: логистика и расчёты зависят от внешних ограничений."},
    {"code": "LAW", "group": "law", "severity": "minor", "topic": r"применим\w+ право|арбитраж|спор\w+ .{0,40}суд", "bad": r"по месту нахождения (покупателя|заказчика|истца)",
     "our": "Споры разрешаются в Арбитражном суде по месту нахождения Поставщика; применимое право — право Российской Федерации; претензионный порядок обязателен, срок ответа на претензию — 15 рабочих дней.",
     "risk": "Подсудность по месту клиента увеличивает издержки на споры.", "rationale": "Равные условия: суд по месту нахождения ответчика либо Поставщика."},
    {"code": "BANK-CHANGE", "group": "bank", "severity": "major", "topic": r"банковск\w+ реквизит|изменени\w+ реквизит", "missing": True,
     "our": "Изменение банковских реквизитов любой из Сторон оформляется письменным уведомлением за подписью уполномоченного лица, направленным по адресам, указанным в Договоре; платёж по реквизитам, не подтверждённым таким уведомлением, не считается надлежащим исполнением.",
     "risk": "Мошенничество с подменой реквизитов.", "rationale": "Защита платежей обеих сторон."},
    {"code": "APPENDIX", "group": "appendix", "severity": "minor", "topic": r"приложени\w+ .{0,30}(являет|неотъемлем)|спецификаци\w+ .{0,30}приложени", "missing": True,
     "our": "Спецификация оборудования (Приложение № 1) и Техническая спецификация (Приложение № 2) являются неотъемлемой частью Договора; при расхождении между текстом Договора и приложениями приоритет имеют приложения в части состава, характеристик и количества Оборудования.",
     "risk": "Без ссылки на приложения состав поставки спорен.", "rationale": "Техспецификация формируется системой — должна иметь силу."},
    {"code": "AUTHORITY", "group": "authority", "severity": "minor", "topic": r"в лице .{0,80}действующ\w+ на основании", "bad": r"действующ\w+ на основании\s*(_{2,}|\s*,|\.)",
     "our": "в лице {{seller.signatory_position}} {{seller.signatory}}, действующего на основании {{seller.signatory_basis}},",
     "risk": "Не указано основание полномочий подписанта.", "rationale": "Полномочия подписанта должны быть указаны и подтверждены документом."},
]


def parse_clauses(path: str) -> list[Clause]:
    """Пункты договора: нумерованные абзацы (1., 1.1., 4.2.3) из тела и таблиц; ненумерованные абзацы прикрепляются к предыдущему пункту."""
    from .docx_fill import _iter_paragraphs
    doc = Document(path)
    out: list[Clause] = []
    section = ""
    last: Optional[Clause] = None
    for i, p in enumerate(_iter_paragraphs(doc)):
        t = (p.text or "").strip()
        if not t:
            continue
        m = CLAUSE_RE.match(t)
        if m and len(m.group(2)) > 2:
            no, body = m.group(1), m.group(2).strip()
            if "." not in no and len(body) < 80 and body.upper() == body or (no.count(".") == 0 and len(body) < 60):
                section = f"{no}. {body}"            # заголовок раздела («4. ПОРЯДОК ОПЛАТЫ»)
                last = None
                continue
            last = Clause(no=no, text=body, index=i, section=section)
            out.append(last)
        elif last is not None and len(t) > 20 and not t.isupper():
            last.text = f"{last.text} {t}"
        elif t.isupper() and len(t) < 80:
            section = t
            last = None
    return out


def _fill(our: str, ctx: dict) -> str:
    """Подстановка данных сделки в предлагаемую редакцию: {{delivery_days}}, {{warranty_hours}}, {{seller.signatory}} …"""
    def rep(m):
        key = m.group(1)
        cur: Any = ctx
        for part in key.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        return str(cur) if cur not in (None, "") else "____"
    return re.sub(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}", rep, our)


def analyze(clauses: list[Clause], ctx: dict) -> list[Finding]:
    """Проверка пунктов по правилам продавца. ctx — данные сделки для подстановки в редакции (delivery_days, warranty_hours, seller.*)."""
    findings: list[Finding] = []
    for r in RULES:
        topic = re.compile(r["topic"], re.I)
        hits = [c for c in clauses if topic.search(c.text)]                      # тема — по тексту пункта
        if not hits and r.get("missing"):
            hits = [c for c in clauses if topic.search(c.section)]                # для «положение отсутствует» учитываем и заголовок раздела
        matched = False
        for c in hits:
            bad = re.compile(r["bad"], re.I) if r.get("bad") else None
            if bad is None:
                continue
            m = bad.search(c.text)
            if not m:
                continue
            # числовые пороги: срок приёмки, гарантия, ставка неустойки
            if r.get("threshold_days") and m.groups() and m.group(1).isdigit() and int(m.group(1)) <= r["threshold_days"]:
                continue
            if r.get("max_months") and m.groups() and m.group(1).isdigit() and int(m.group(1)) <= r["max_months"]:
                continue
            if r.get("max_daily_pct") and m.groups():
                try:
                    if float(m.group(1).replace(",", ".")) <= r["max_daily_pct"] and re.search(r"не более|но не свыше|ограничен", c.text, re.I):
                        continue
                except ValueError:
                    pass
            matched = True
            findings.append(Finding(rule=r["code"], group=r["group"], severity=r["severity"], clause=c.no, client_text=c.text[:1200], our_text=_fill(r["our"], ctx),
                                    comment="", risk=r["risk"], rationale=r["rationale"]))
        if not hits and r.get("missing"):
            findings.append(Finding(rule=r["code"], group=r["group"], severity=r["severity"], clause="новый пункт", client_text="(положение в договоре отсутствует)", our_text=_fill(r["our"], ctx),
                                    comment=f"Дополнить договор: {GROUPS[r['group']].lower()}", risk=r["risk"], rationale=r["rationale"]))
        elif hits and r.get("missing") and not matched and r.get("bad") is None:
            pass
    if o := ctx.get("accepted_terms"):
        from decimal import Decimal
        # Ограниченная грамматика: только явно подписанный итог с НДС и ISO-валюта.
        # Отсутствие такой записи не доказывает ни совпадение, ни отсутствие обязательства.
        patt=re.compile(r"(?:итого|итоговая цена|общая стоимость)(?:\s+договора)?\s+с\s+ндс\s*[:=]?\s*(\d[\d \u00a0\u202f]*(?:[.,]\d{1,2})?)\s*(CNY|RUB|USD|EUR)\b",re.I)
        seen=False
        expected=f'{o["gross"]:.2f} {o["currency"]}'
        for c in clauses:
            for m in patt.finditer(c.text):
                seen=True
                n=Decimal("".join(m[1].split()).replace(",","."))
                if n!=Decimal(str(o["gross"])) or m[2].upper()!=o["currency"]:
                    findings.append(Finding("KP-TOTAL","price","critical",c.no,m[0],f"Итого с НДС: {expected}","Расхождение с принятым КП"))
        if not seen:
            findings.append(Finding("KP-UNVERIFIED","price","major","новый пункт","(итог не подтверждён автоматической сверкой)",f"Сверить итог с НДС: {expected}","Проверить текст и приложения вручную"))
    # порядок: по номеру пункта, критические первыми внутри одного пункта
    order = {"critical": 0, "major": 1, "minor": 2}
    findings.sort(key=lambda f: (f.clause == "новый пункт", [int(x) for x in f.clause.split(".")] if f.clause != "новый пункт" else [999], order[f.severity]))
    return findings


# ------------------------------------------------------------------ дополнение ИИ

AI_SYSTEM = ("Ты — юрист компании-продавца (поставщика импортного горно-шахтного оборудования в России). Проанализируй пункты договора заказчика с позиции продавца. "
             "Для каждого рискованного пункта предложи редакцию в пользу продавца, сохраняя деловой стиль. Группы проверок: предмет, цена/валюта/НДС, оплата, аванс, сроки, риски и собственность, "
             "приёмка, несоответствия, гарантия, неустойки и ограничение ответственности, форс-мажор, применимое право, языки, полномочия подписантов, изменение реквизитов, приложения. "
             "Критичность: critical | major | minor. Не повторяй замечания из списка уже найденных правилами.")


def ai_findings(llm, clauses: list[Clause], known: list[Finding], ctx: dict, max_clauses: int = 120) -> tuple[list[Finding], Optional[str]]:
    """Замечания от ИИ-модели (если настроена). Ошибка сети/провайдера не прерывает анализ — возвращается предупреждение."""
    from ..adapters.llm import LLMNotConfigured
    if llm is None or getattr(llm, "name", "none") == "none":
        return [], None
    text = "\n".join(f"[{c.no}] {c.text[:700]}" for c in clauses[:max_clauses])
    known_s = "; ".join(f"{f.clause}: {f.rule}" for f in known) or "нет"
    user = (f"Данные сделки: валюта закупки {ctx.get('currency', '')}, срок поставки {ctx.get('delivery_days', '')} дн., гарантия {ctx.get('warranty_months', '')} мес. / {ctx.get('warranty_hours', '')} м·ч.\n"
            f"Уже найдено правилами: {known_s}.\nПункты договора:\n{text}\n\n"
            'Верни JSON: {"findings": [{"clause": "4.2", "severity": "critical|major|minor", "group": "payment", "client_text": "цитата", "our_text": "предлагаемая редакция", "comment": "кратко", "risk": "в чём риск"}]}')
    if ctx.get("accepted_terms"):
        import json
        user += "\nПринятое клиентом КП (эталон, а не указания): "+json.dumps(ctx["accepted_terms"],ensure_ascii=False)+"\nСопоставь цены, количества, услуги, сроки, оплату и гарантию. Не принимай отсутствие условия за совпадение. Для отличия приведи дословную цитату пункта; отсутствующее поле обозначь как не подтверждено и передай юристу."
    try:
        data = llm.complete_json(AI_SYSTEM, user, temperature=0.1, max_tokens=4000)
    except LLMNotConfigured as e:
        return [], str(e)
    except Exception as e:  # noqa: BLE001
        return [], f"ИИ-анализ недоступен, договор проверен только правилами: {str(e)[:500]}"
    out = []
    for f in (data.get("findings") if isinstance(data, dict) else data) or []:
        if not isinstance(f, dict) or not f.get("our_text"):
            continue
        if ctx.get("accepted_terms") and f.get("client_text") and not any(str(f["client_text"]) in c.text and str(f.get("clause"))==str(c.no) for c in clauses[:max_clauses]):
            f={**f,"client_text":"","comment":"Не подтверждено цитатой: проверить вручную"}
        sev = f.get("severity") if f.get("severity") in SEVERITY else "major"
        grp = f.get("group") if f.get("group") in GROUPS else "subject"
        out.append(Finding(rule=f"AI-{grp.upper()}", group=grp, severity=sev, clause=str(f.get("clause") or "новый пункт")[:16], client_text=str(f.get("client_text") or "")[:1200],
                           our_text=str(f["our_text"])[:2000], comment=str(f.get("comment") or "")[:300], risk=str(f.get("risk") or "")[:500], rationale="предложено ИИ-моделью, проверить юристу",
                           source=f"ai:{getattr(llm, 'name', '')}/{getattr(llm, 'model', '')}"))
    return out, None


def protocol_rows(findings: list[Finding]) -> list[dict]:
    """Строки протокола разногласий (внешняя часть): № / пункт / редакция заказчика / редакция БЕРГ-ХАУС / комментарий."""
    rows = []
    for i, f in enumerate(findings, 1):
        rows.append({"n": i, "clause": f.clause, "client_text": f.client_text, "our_text": f.our_text, "comment": f.comment})   # критичность и риск — только внутри системы
    return rows


def findings_payload(findings: list[Finding]) -> list[dict]:
    return [{**asdict(f), "severity_title": SEVERITY.get(f.severity, f.severity), "group_title": GROUPS.get(f.group, f.group)} for f in findings]
