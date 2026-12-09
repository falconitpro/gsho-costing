"""Build a public-safe, synthetic RFQ benchmark. Run with the CRM backend on PYTHONPATH."""
import json
import sys
import textwrap
from pathlib import Path

import pymupdf as pdf
from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from app.services.deal_spec import read_text

OUT = Path(sys.argv[1])
# Independently specified requirements, supplier statement and engineering disposition (not exposed to inference).
CASES = [
 ("ПДМ", "Номинальная нагрузка не менее 14 т", "额定载重 14000 kg", "ok"),
 ("ШАС", "Ширина по кузову не более 2600 мм", "Габарит по кузову: 2,65 м", "deviation"),
 ("Шахтный автобус", "Кресел для пассажиров не менее 18, водителя не учитывать", "共18个座位，包括司机", "deviation"),
 ("ПДМ", "Противопожарная система обязательна", "Завод систему не поставляет, возможен монтаж в РФ", "local"),
 ("Самосвал", "Клиренс под нагрузкой от 350 мм", "Клиренс без груза 365 мм. Под нагрузкой не измеряли", "unknown"),
 ("Подъёмная платформа", "Рабочая высота минимум 6,5 м", "Рабочая высота 6500 мм", "ok"),
 ("ПДМ", "Ковш не меньше 3,2 м³", "铲斗容量 3.0 m³", "deviation"),
 ("Шахтный тягач", "Тяговое усилие не менее 80 кН", "Подбор завершим после уточнения уклона", "unknown"),
 ("ШАС", "Обогрев кузова входит в базовую комплектацию", "Исполнение с обогревом есть, но только за доплату", "deviation"),
 ("Сервисная машина", "Лебёдка не менее 5 т", "Лебёдку 5 т поставит российский подрядчик при ПНР", "local"),
 ("ПДМ", "Высота по кабине не выше 2,4 м", "整机驾驶室高度 2400 mm", "ok"),
 ("Самосвал", "Кузов не менее 17 м³ без шапки", "17 м³ с шапкой. Геометрический объём не указан", "unknown"),
 ("Шахтный автобус", "Обязателен кондиционер в пассажирском салоне", "Есть только кондиционер кабины водителя", "deviation"),
 ("ПДМ", "Грузоподъёмность 10 т или более", "Документ А: 10 т. Документ Б той же даты для этой модели: 9 т", "conflict"),
 ("Транспортёр", "Рабочий уклон не менее 12 градусов", "厂家只确认坡度 12%，不是 12°", "deviation"),
 ("ШАС", "Камера заднего вида с подогревом", "Камера без подогрева; требуемую камеру установят в РФ", "local"),
 ("Платформа", "Температура эксплуатации от минус 35 °C", "Диапазон от минус 30 до плюс 40 °C", "deviation"),
 ("Сервисная машина", "Бак воды минимум 2000 л", "Гарантирован полезный объём 2 м³", "ok"),
 ("ПДМ", "Замена батареи без крана", "更换方法尚未确认", "unknown"),
 ("Самосвал", "Ширина не более 2500 мм", "Спецификация: 2480 мм. На актуальном чертеже: 2520 мм, приоритет не задан", "conflict"),
 ("Тягач", "Регистратор параметров работы включён в поставку", "Регистратор исключён; установка в России согласована технически", "local"),
 ("ПДМ", "Мощность двигателя от 180 кВт", "额定功率 180 kW", "ok"),
 ("ШАС", "Две независимые тормозные системы", "Одна рабочая; количество независимых контуров не подтверждаем", "unknown"),
 ("Шахтный автобус", "Запас хода от 100 км при полной загрузке", "100 км получено только при пустой машине", "unknown"),
]

def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2))

def document(path, title, rows, mixed=False):
    note = "Учебный запрос. Контрагенты и условия вымышлены. Позиции независимы. Не переносите характеристики соседних строк. Если сведения не приведены, запросите уточнение. Это материал для проверки переноса технических требований."
    lines = [title, note]+rows
    if path.suffix==".docx":
        d=Document();d.add_heading(title,0);d.add_paragraph(note)
        for r in rows:d.add_paragraph(r)
        d.save(path)
    elif path.suffix==".xlsx":
        w=Workbook();s=w.active;s.title="Спецификация"
        for r in lines:
            s.append([r]);c=s.cell(s.max_row,1);c.alignment=Alignment(wrap_text=True,vertical="center");s.row_dimensions[s.max_row].height=48
        s["A1"].font=Font(bold=True,color="164D59");s.column_dimensions["A"].width=88;w.save(path)
    else:
        d=pdf.open();font=pdf.Font(fontfile="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        for group in ([lines[:2],rows] if mixed else [lines]):
            page=d.new_page();tw=pdf.TextWriter(page.rect);y=54
            for line in group:
                for part in textwrap.wrap(line,78):
                    tw.append((35,y),part,font=font,fontsize=10);y+=16
                y+=6
            tw.write_text(page)
        if mixed:
            pix=d[1].get_pixmap(matrix=pdf.Matrix(1.7,1.7));d.delete_page(1);page=d.new_page();page.insert_image(page.rect,pixmap=pix)
        d.save(path);d.close()

for i in range(24):
    key=f"P{i+1:02}"; pack=OUT/"documents"/key;pack.mkdir(parents=True,exist_ok=True)
    ext=(".pdf",".docx",".xlsx")[i%3];mixed=i in (6,18)
    req=[];reply=[];gold=[]
    for j,k in enumerate(([i,(i+5)%24,(i+10)%24] if i%4==0 else [i,(i+7)%24] if i%4==1 else [i])):
        typ,need,ans,status=CASES[k]; tag=f"L{j+1}";qty=None if (i+j)%7==3 else [7,3,4][j]; svc=[4000,5000,8000,0,None][(i+j)%5]
        q=f"{qty} шт." if qty else "объём сообщим позже"; sh="сервис не требуется" if svc==0 else "условия сервиса уточняются" if svc is None else f"сервис до {svc} м·ч"
        req.append(f"{tag}. {typ}. Количество: {q}; {sh}. {need}.")
        reply.append(f"{tag} / EX-{i+1:02}-{j+1}: {ans}.")
        gold.append(dict(id=tag,qty=qty,hours=svc,requirement=need,disposition=status))
    if i%4==0:req.append("Позиция L1: три машины раньше остальных; дату отсчитывать от аванса. Это не дополнительное количество.")
    if i%4==1:reply.reverse()
    document(pack/("01-request"+ext),"Запрос "+key,req,mixed)
    document(pack/"02-factory.docx","Ответ изготовителя "+key,reply)
    # Deliver a blank customer-side questionnaire scaffold without revealing the expected values.
    document(pack/"03-questionnaire.xlsx","Опросный лист "+key,[f"{r['id']} | Требование | Ед. | Предложено | Соответствие | Источник" for r in gold])
    dump(OUT/"gold"/(key+".json"),gold)
    a,_=read_text(None,None,str(pack/("01-request"+ext)));b,_=read_text(None,None,str(pack/"02-factory.docx"))
    dump(OUT/"extracted"/(key+".json"),dict(id=key,request=a,factory=b))
