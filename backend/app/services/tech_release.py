"""Выпуск из сверенной карты. Никаких изменений расчёта или отправки."""

from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from sqlalchemy import select
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import DealVersion, KpRevision
from ..core.workflow import DealStatus
from . import technical_case as tc
from .accepted_kp import active
from .technical_documents import word

FORMS = {
    "spec": "Техническая спецификация",
    "match": "Таблица соответствия ТЗ",
    "delta": "Протокол отклонений",
    "contract": "Спецификация к договору",
    "factory": "Задание заводу / 订货技术附件",
    "supply": "Комплектность · завод и РФ",
    "control": "Контрольный лист приёмки",
}
CLIENT = ("spec", "match", "delta")


def values(r):
    from .tech_composite import concise
    answer = r.get("answer") or {}
    fact = answer.get("value", "") if answer.get("confirmed") else ""
    final = (r.get("decision") or {}).get("final") or fact
    proposal = final if not fact or (r.get("decision") or {}).get("final") else concise(r) or final
    return fact, proposal if r["offer"] else "", final if r["contract"] else ""


def rows(pos, rev):
    approved = tc.options(pos)
    return [tc.view(r, approved) for r in rev.snapshot["rows"].values() if not r.get("internal")]


def calculation_conflicts(pos, rev):
    from .tech_bridge import changed_links
    s = rev.snapshot
    issues = []
    for name in changed_links(pos,s):
        issues.append("Перепроверить значение в расчёте: "+name)
    if not pos.factory_id:
        issues.append("Завод не выбран в расчёте")
    elif s["recipient"] != pos.factory_id:
        issues.append("Основной завод отличается от расчёта")
    def proposed(key):
        row=s["rows"][key]
        decision=row.get("decision",{})
        return decision["final"] if decision.get("kind")=="director" else row.get("answer",{}).get("value","")
    model = proposed("common.model")
    if not (pos.model or "").strip():
        issues.append("Модель не заполнена в расчёте")
    elif model and tc.norm(model) not in (tc.norm(pos.model), tc.norm(pos.designation)):
        issues.append("Модель отличается от расчёта")
    brand = proposed("id.brand")
    if pos.trademark and brand and tc.norm(brand) != tc.norm(pos.trademark):
        issues.append("Торговая марка отличается от расчёта")
    return issues


def conflicts(pos, rev, data):
    issues = calculation_conflicts(pos,rev)
    if rev.snapshot["base"] != tc.fingerprint(pos):
        issues.append("Изменился состав позиции")
    if tc.candidates(rev.snapshot):
        issues.append("ЗГД: проверить площадку")
    if not any(r["requirement"] for r in data):
        issues.append("Не внесены требования клиента")
    return issues


def ready_for_proposal(r):
    return r["offer"] and bool(values(r)[0] or (r.get("decision",{}).get("kind")=="director" and values(r)[1]))


def proposal_value(r):
    decision=r.get("decision",{})
    text=values(r)[1]
    if decision.get("kind")=="director":
        text+=" (требует подтверждения изготовителя)"
    if decision.get("kind")=="offer" or decision.get("deviation"):
        text+=" (отклонение)"
    return text


def kp_rows(pos, rev):
    data = rows(pos, rev)
    if conflicts(pos, rev, data) or not all(ready_for_proposal(r) for r in data):
        return []
    return [
        (r["name"], proposal_value(r), r["unit"])
        for r in data
    ]


def basis(db, deal):
    if (
        not deal.approved_version_id
        or deal.archived_at
        or deal.status
        not in (
            DealStatus.APPROVED,
            DealStatus.KP_SENT,
            DealStatus.WON,
            DealStatus.CONTRACT,
            DealStatus.EXECUTION,
        )
    ):
        return None, {}
    ver = db.get(DealVersion, deal.approved_version_id)
    if not ver or ver.deal_id != deal.id:
        return None, {}
    accepted = active(deal)
    if accepted:
        rev = db.get(KpRevision, accepted["source_id"]) if accepted["revision"] else None
        if (rev or ver).id != accepted["source_id"] or (
            rev and (rev.version_id != ver.id or rev.deal_id != deal.id)
        ):
            return None, {}
    else:
        rev = db.scalar(
            select(KpRevision)
            .where(KpRevision.version_id == ver.id, KpRevision.deal_id == deal.id)
            .order_by(KpRevision.no.desc())
            .limit(1)
        )
    source = rev or ver
    offer = source.client_offer or {}
    sha = offer.get("sha256")
    if not source.kp_path or not sha or (accepted and sha != accepted["sha256"]):
        return None, {}
    variants = offer.get("variants", {})
    if accepted:
        variants = {accepted["variant_id"]: variants.get(accepted["variant_id"], {})}
    label = (
        f"КП · расчёт v{ver.version_no}"
        + (f" · ред. {rev.no}" if rev else "")
        + (" · принято" if accepted else "")
    )
    return source, dict(
        label=label,
        sha=sha,
        version=ver.id,
        source=source.id,
        variants={k: v.get("technical", {}) for k, v in variants.items()},
    )


def difference(row, value):
    """Для оценки заявки: только одно число против положительной границы."""
    from .tech_exception_review import interval
    from .tech_matching import number
    from .tech_evidence import issue
    if not value or issue(row) or (row.get("preliminary") or {}).get("result")!="mismatch":
        return ""
    unit=row.get("unit","")
    point=interval(value,unit)
    limit=interval(row["requirement"],unit)
    if not point or not limit or not point[0] or point[0]!=limit[0] or point[1]!=point[2]:
        return ""
    actual=point[1]
    if limit[1]<=actual<=limit[2] or actual<0:
        return ""
    base=limit[1] if actual<limit[1] else limit[2]
    if not base.is_finite() or base<=0:
        return ""
    percent=round(abs(actual-base)*100/base,2)
    amount=number(percent).replace(".",",")+"%" if percent else "менее 0,01%"
    return ("Ниже минимума на " if actual<base else "Выше максимума на ")+amount


def deviations(data):
    """Оценка для внутренней сверки, не меняет решение и не уходит в документы клиента."""
    from .tech_obligations import classify
    result = []
    for r in data:
        d = r.get("decision") or {}
        preliminary = r.get("preliminary") or {}
        if not (r["state"] == "diff" or preliminary.get("result")=="mismatch"
                or d.get("kind") in ("offer", "agreed") or d.get("deviation")):
            continue
        area = classify(r["name"], r["requirement"], r["key"], r.get("section"))[0]
        if r.get("critical") or area == "safety":
            level, impact = "Критичное", "Проверить обязательные ограничения и безопасность эксплуатации"
        elif area == "conditions" or r["key"] in ("common.width","common.height","common.grade","common.clearance"):
            level, impact = "Существенное", "Сверить с габаритами и условиями выработки"
        elif r["key"] in ("common.payload","battery.energy","charger.duration","common.speed_grade"):
            level, impact = "Существенное", "Проверить производительность за смену и рабочий цикл"
        else:
            level, impact = "На оценку", "Сверить с критериями оценки заявки и обязательностью условия"
        result.append(dict(key=r["key"], name=r["name"], requirement=r["requirement"],
                           value=values(r)[1] or (r.get("answer") or {}).get("value") or "Нет ответа",
                           level=d.get("materiality") or level, assessed=bool(d.get("materiality")),
                           impact=impact, reason=preliminary.get("reason") or "",
                           confirmed=bool((r.get("answer") or {}).get("confirmed")),
                           difference=difference(r,(r.get("answer") or {}).get("value")),
                           method=d.get("client_method") or ("Урегулировано" if d.get("kind")=="agreed" else ""),
                           offer=ready_for_proposal(r), contract=ready_for_proposal(r) and r["contract"]))
    return result


def prepare(db, deal, positions):
    target, kp = basis(db, deal)
    cases, items, causes, contracts = [], [], [], []
    variants = set(kp.get("variants", {}))
    for p in positions:
        title=p.model or p.machine_type or "Позиция без модели"
        rev = tc.latest(db, p.id)
        if not rev or rev.snapshot["base"] != tc.fingerprint(p):
            causes.append(title + ": создайте актуальную карту")
            continue
        data = rows(p, rev)
        cases.append((p, rev, data))
        issues = conflicts(p, rev, data)
        pending = [r for r in data if not ready_for_proposal(r)]
        limited = [r for r in data if r["offer"] and not r["contract"]]
        if pending:
            issues.append(f"Без подтверждения или решения: {len(pending)}")
        if limited:
            contracts.append(f"{title}: только для предложения · {len(limited)}")
        causes.extend(title + ": " + reason for reason in issues)
        stamp = tc.digest([p.id, rev.revision, p.qty, p.factory_id, kp_rows(p, rev)])
        variants &= {k for k, v in kp.get("variants", {}).items() if v.get(p.id) == stamp}
        if not pending and not limited and issues:
            focus = "id.site" if tc.candidates(rev.snapshot) else "common.model"
            pending_focus = rev.snapshot["rows"][focus]["name"]
        else:
            pending_focus = (pending or limited or [{}])[0].get("name", "")
        items.append(
            dict(
                id=p.id,
                model=title,
                revision=rev.revision,
                factory=rev.snapshot["recipient_name"],
                total=len(data),
                pending=len(pending),
                limited=len(limited),
                first=pending_focus,
                stamp=stamp,
                linked=sorted(k for k,v in kp.get("variants",{}).items() if v.get(p.id)==stamp),
            )
        )
    if not positions:
        causes.append("Нет позиций")
    if not kp:
        causes.append("Нужно сформированное КП по утверждённому расчёту")
    elif not variants:
        causes.append(
            "В одной редакции и варианте КП нет всех выбранных техкарт. Проверьте состав и версию КП."
        )
    info = dict(
        kp={k: v for k, v in kp.items() if k != "variants"},
        variants=sorted(variants),
        items=items,
        deal=deal.number,
    )
    return (
        cases,
        target,
        info,
        dict(
            items=[dict(item, deviations=deviations(data),
                        limited=sum(ready_for_proposal(r) and not r["contract"] for r in data),
                        needsCalculation=bool(calculation_conflicts(p,rev)),
                        pendingKeys=[r["key"] for r in data if not ready_for_proposal(r)],
                        limitedKeys=[r["key"] for r in data if ready_for_proposal(r) and not r["contract"]])
                   for item, (p, rev, data) in zip(items, cases)],
            blockers=causes,
            contract=contracts,
            label=kp.get("label", ""),
            token=tc.digest(info),
            forms=FORMS,
            preview=bool(cases and len(cases) == len(positions)),
            variants=sorted(variants),
        ),
    )


def trace(cases, info):
    """Compare CRM projections against a complete KP variant, not arbitrary attachments."""
    from .tech_engineering import conclusion
    wb=Workbook()
    wb.remove(wb.active)
    for index,(p,rev,data) in enumerate(cases,1):
        ws=wb.create_sheet(f"Позиция {index}")
        label=info["kp"].get("label","КП не связано")
        variants=", ".join(info["variants"])
        report=conclusion(rev.snapshot,data)
        reasons={}
        for issue in report["groups"]:
            for key in issue["keys"]:
                reasons.setdefault(key,[]).append(issue["title"]+": "+issue["advice"])
        headings=[
            "БЕРГ-ХАУС · ВНУТРЕННЯЯ СВЕРКА · "+info["deal"]+" · "+p.model+f" × {p.qty} · карта v{rev.revision}",
            label+" · "+("Общий вариант: "+variants if variants else "Нет общего варианта КП. Значения КП не подтверждены."),
            "Сверка данных CRM, не проверка стороннего файла договора. Договорная колонка показывает допуск в спецификацию."]
        for n,heading in enumerate(headings,1):
            tc.put(ws.cell(n,1),heading)
            ws.merge_cells(start_row=n,start_column=1,end_row=n,end_column=10)
            ws.row_dimensions[n].height=27
        ws.append(["Параметр","Ед.","ТЗ клиента","Источник ТЗ","Подтверждено заводом","Основание завода","КП · по версии","Техспецификация","К договору","Риск и действие"])
        for cell in [ws["A1"],*ws[4]]:
            cell.fill=PatternFill("solid",fgColor="173654")
            cell.font=Font(name="Arial",bold=True,color="FFFFFF")
        for n,r in enumerate(data,5):
            fact,spec,contract=values(r)
            source=r.get("source") or {}
            answer=r.get("answer") or {}
            cells=[r["name"],r["unit"],r["requirement"]," · ".join(str(source[k]) for k in ("file","sheet","page") if source.get(k)),
                fact,answer.get("evidence") or answer.get("file"),spec if variants else "Не сверено",spec,contract,
                " ".join(reasons.get(r["key"],[]))]
            for j,value in enumerate(cells,1):
                tc.put(ws.cell(n,j),value)
            if cells[-1]:
                ws.cell(n,10).fill=PatternFill("solid",fgColor="FFF2CE")
        ws.freeze_panes="C5"
        ws.auto_filter.ref=f"A4:J{ws.max_row}"
        for j,width in enumerate((38,11,42,26,34,30,34,34,34,52),1):
            ws.column_dimensions[get_column_letter(j)].width=width
    return tc.save(wb)


def book(cases, kind, label, issued, *, internal=True, bilingual=False):
    wb = Workbook()
    wb.remove(wb.active)
    for i, (p, rev, data) in enumerate(cases, 1):
        s = rev.snapshot
        ws = wb.create_sheet("Позиция " + str(i))
        factory = kind == "factory"
        ws.append(
            [
                "БЕРГ-ХАУС",
                FORMS[kind],
                s["recipient_name"] if factory else label,
                p.model,
                str(p.qty) + " шт.",
                f"ТЗ R{s['edition']} · v{rev.revision}",
            ]
        )
        ws.append([issued or "ЧЕРНОВИК · НЕ ДЛЯ ОТПРАВКИ"])
        ws.merge_cells("A2:F2")
        heads = {
            "match": ["Требование", "Предлагается", "Соответствие"],
            "delta": ["Требование", "Предлагается", "Решение"],
            "control": ["Проверить", "Факт / дата", "Результат / подпись"],
            "supply": ["База завода", "Итог поставки", "Исполнитель"],
            "factory": ["Значение / 数值", "Подтвердить: Да / 是", "Изменения / 修改说明"],
        }
        working = internal and not issued and kind=="spec"
        dual = bilingual and kind=="spec" and not working
        if dual:
            ws["B1"]="Техническая спецификация / 技术规格书"
            heads["spec"]=["Раздел / 类别","Значение / 数值","Условие / 条件"]
        if working:
            ws["B1"]="Рабочая спецификация · внутренняя сверка"
            heads["spec"]=["ТЗ","Факт завода · статус","Предлагаем в КП · допуск"]
        ws.append(
            [
                "№",
                "Параметр / 参数" if factory or dual else "Характеристика",
                "Ед. / 单位" if dual or factory else "Ед.",
                *heads.get(kind, ["Раздел", "Значение", "Условие"]),
            ]
        )
        for r in data:
            fact, offer, contract = values(r)
            if working:
                a=r.get("answer") or {}
                draft=(r.get("proposal_draft") or {}).get("value")
                value=a.get("value","")
                source="Подтверждено" if fact else "Не подтверждено" if value else "Нет ответа"
                if a.get("confirmation")=="Нет / 否":
                    source="Завод не подтвердил"
                scope="КП и договор" if contract else "Только КП" if offer else "Без допуска"
                from .tech_evidence import advisory
                from .tech_interpret import suggestion
                tip=suggestion(r,s.get("rows",{})) or advisory(r,s.get("rows",{}))
                check=(tip or {}).get("text") or (r.get("preliminary") or {}).get("reason")
                ws.append([ws.max_row-2,r["name"],r["unit"],r["requirement"],
                           "\n".join(filter(None,[value,source,a.get("file"),check])),
                           "\n".join(filter(None,[proposal_value(r) if offer else draft,scope]))])
                continue
            local = r.get("decision", {}).get("kind") == "local"
            manual=r.get("decision",{}).get("kind")=="director"
            delta = r["state"] == "diff" or r.get("decision", {}).get("kind") in ("offer", "agreed") or r.get("decision",{}).get("deviation")
            if kind == "delta" and not delta or kind == "match" and not r["requirement"]:
                continue
            if kind not in CLIENT and not contract or kind in CLIENT and not offer:
                continue
            note = (
                "Только предложение · отклонение"
                if not contract
                else "С дооснащением в РФ"
                if local
                else "Урегулированное отклонение"
                if delta
                else "Соответствует"
                if r["state"] == "match"
                else "Принято по сверке"
            )
            if manual:
                note="Требует подтверждения изготовителя" + (" · отклонение" if delta else "")
            if kind in ("match", "delta"):
                cells = [r["requirement"], offer, note]
            elif factory:
                cells = [fact, "", ""]
            elif kind == "control":
                cells = [contract, "", ""]
            elif kind == "supply":
                cells = [fact, contract, "Завод + РФ" if local else "Завод"]
            else:
                cells = [r["section"], offer if kind == "spec" else contract, note if delta or local or manual else ""]
            title = r["name"]
            if factory or dual:
                from .tech_language import translate, auto, valid
                zh = translate(r)[0]
                if zh:
                    title += " / " + zh
                if dual:
                    tc.check(zh, "Нет китайского названия: "+r["name"])
                    cn = auto(offer)
                    if cn and cn != offer and valid(offer, cn):
                        cells[1] += " / " + cn
                    if cells[2]:
                        cells[2] += " / " + ("需要制造商确认" if manual else "在俄罗斯加装" if local
                                            else "已协商偏差" if contract else "仅供报价，有偏差")
            ws.append([ws.max_row - 2, title, r["unit"], *cells])
            if delta and kind in CLIENT:
                ws.cell(ws.max_row, 6).font = Font(color="AF2332", bold=True)
        if ws.max_row == 3:
            ws.append(
                ["", "Нет отклонений" if issued and kind == "delta" else "Нет готовых строк", "", "", "", ""]
            )
        if not issued:
            ws["A2"] = (
                f"ЧЕРНОВИК · НЕ ДЛЯ ОТПРАВКИ · Не готово: {sum(not r['offer' if kind in CLIENT else 'contract'] for r in data)}"
            )
        for j, width in enumerate((17, 46, 16, 40, 42, 36), 1):
            ws.column_dimensions[get_column_letter(j)].width = width
        for line in ws:
            for c in line:
                if c.value is not None:
                    tc.put(c, c.value)
                    if c.row <= 3:
                        c.font = Font(color="FFFFFF", bold=True)
                        c.fill = PatternFill("solid", fgColor="17334F")
        ws.row_dimensions[1].height = 45
        if working:
            ws.auto_filter.ref=f"A3:F{ws.max_row}"
            for line in ws.iter_rows(min_row=4):
                ws.row_dimensions[line[0].row].height=min(400,18*max(3,max(sum(1+len(t)//34 for t in str(c.value or "").split("\n")) for c in line)))
        ws.freeze_panes = "B4"
        ws.print_title_rows = "1:3"
        ws.page_setup.orientation = "landscape"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
    return wb


def packet(cases, mode, info, issued=""):
    stream = BytesIO()
    label = info["deal"] + " · " + info["kp"].get("label", "Без КП")
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as z:
        for kind in CLIENT if mode == "offer" else FORMS:
            groups = [[c] for c in cases] if kind == "factory" else [cases]
            for i, group in enumerate(groups, 1):
                wb = book(group, kind, label, issued, internal=False, bilingual=info.get("bilingual",False))
                prefix = (
                    f"Заводу/{i}-{group[0][0].id[:8]}/"
                    if kind == "factory"
                    else ("Клиенту/" if kind in CLIENT else "Договор/" if kind == "contract" else "Внутренние/")
                )
                z.writestr(prefix + kind + ".xlsx", tc.save(wb))
                z.writestr(prefix + kind + ".docx", word(wb, issued))
    return stream.getvalue()


def verify_order(original, reply):
    """Сравнение с неизменяемым XLSX выпуска, без записи решений в карту."""
    from openpyxl import load_workbook
    with ZipFile(BytesIO(reply)) as z:
        tc.check(len(z.infolist())<=160 and sum(i.file_size for i in z.infolist())<=12_000_000,"Слишком большой файл")
    def read(raw):
        wb = load_workbook(BytesIO(raw),read_only=True,keep_links=False)
        try:
            tc.check(len(wb.worksheets)==1,"Нужен один лист задания")
            ws=wb.active
            ws.reset_dimensions()
            result=[]
            for i,line in enumerate(ws.iter_rows(max_col=7)):
                tc.check(i<5000 and not any(c.data_type in ("f","e") for c in line),"Проверьте строки и формулы")
                cells=[str(c.value or "").strip() if c.value != 0 else "0" for c in line]
                tc.check(not cells[6],"Лишние данные после столбца F")
                result.append(cells[:6])
            return result
        finally:
            wb.close()
    a,b=read(original),read(reply)
    tc.check(len(a)>3 and a[3][0] and a[:3]==b[:3] and len(a)==len(b),"Другая редакция, машина или состав строк")
    issues=[]
    for expected,got in zip(a[3:],b[3:]):
        tc.check(expected[:3]==got[:3],"Изменён порядок или название: "+expected[1])
        if not expected[3] or expected[3]!=got[3] or got[5]:
            issues.append(expected[1]+": проверить изменение или замечание")
        elif got[4].casefold() not in ("да","是","да / 是"):
            issues.append(expected[1]+": нет подтверждения")
    return dict(total=len(a)-3,issues=issues)
