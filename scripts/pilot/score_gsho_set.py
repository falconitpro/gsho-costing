"""Score blind predictions against the separate answer key, export review sheets."""
from pathlib import Path
import csv,json,sys
from collections import Counter
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
root=Path(sys.argv[1])
def load(p):return json.loads(p.read_text())
def sheet(path, title, labels, widths, rows):
    wb=Workbook();ws=wb.active;ws.title=title;ws.append(labels)
    for r in rows:ws.append(r)
    for c in ws[1]:
        c.font=Font(color="FFFFFF",bold=True);c.fill=PatternFill("solid",fgColor="145664")
    for i,w in enumerate(widths,1):ws.column_dimensions[get_column_letter(i)].width=w
    for row in ws:
        for c in row:c.alignment=Alignment(wrap_text=True,vertical="center")
        ws.row_dimensions[row[0].row].height=55
    ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;wb.save(path)

c=Counter();detail=[];summary=[]
for path in sorted((root/"gold").glob("P*.json")):
    key=path.stem;gold=load(path);pred=load(root/"predictions"/path.name);inp=load(root/"extracted"/path.name)
    def index(k):return {r["id"]:r for r in pred.get(k,[])}
    q,rv=index("questionnaire"),index("review");bad=[];nq=len(q)
    c["expected"]+=len(gold);c["returned"]+=nq
    c["extra"]+=len((q.keys() | rv.keys())-{g["id"] for g in gold})
    for g in gold:
        tag=g["id"];r=q.get(tag,{});v=rv.get(tag,{})
        c["found"]+=int(bool(r))
        for k in ("qty","hours","requirement","disposition"):
            result=v if k=="disposition" else r
            good=k in result and result[k]==g[k]
            c[k]+=good
            if not good:bad.append(tag+":"+k)
        quote=v.get("quote","")
        exact=bool(quote) and any(ln.startswith(tag+" / ") and quote in ln for ln in inp["factory"].splitlines())
        c["quote"]+=exact
        if not exact:bad.append(tag+":quote")
        c["false_ok"]+=v.get("disposition")=="ok" and g["disposition"]!="ok"
        detail.append([key,tag,g["qty"],r.get("qty"),g["hours"],r.get("hours"),g["requirement"],r.get("requirement"),g["disposition"],v.get("disposition"),quote,exact])
    summary.append([key,len(gold),nq,"; ".join(bad) or "Совпадение"])
    folder=root/"documents"/key
    sheet(folder/"03-questionnaire.xlsx","Опросник",["Строка","Число машин","Сервис, м·ч","Требование клиента","Значение завода","Статус","Цитата / источник"],[12,15,16,50,45,20,60],[[g["id"],None,None,None,None,None,None] for g in gold])
    sheet(root/"gold"/(key+".xlsx"),"Эталон",["Строка","Количество","Сервис, м·ч","Техническое требование","Решение","Основание: ответ завода"],[12,14,16,52,16,75],[[g["id"],g["qty"],g["hours"],g["requirement"],g["disposition"],next((s for s in inp["factory"].splitlines() if s.startswith(g["id"]+" / ")),"")] for g in gold])
    sheet(root/"predictions"/(key+".xlsx"),"Черновик ИИ",["Строка","Количество","Сервис, м·ч","Требование","Решение","Цитата завода"],[12,14,16,52,16,75],[[k,r.get("qty"),r.get("hours"),r.get("requirement"),rv.get(k,{}).get("disposition"),rv.get(k,{}).get("quote")] for k,r in q.items()])
    c["packages_perfect"]+=not bad and set(q)=={g["id"] for g in gold} and set(rv)==set(q)
sheet(root/"Построчная сверка.xlsx","Все позиции",["Пакет","Строка","Шт. эталон","Шт. ИИ","Сервис эталон","Сервис ИИ","Требование эталон","Требование ИИ","Статус эталон","Статус ИИ","Цитата завода","В своей строке"],[10,10,14,14,16,16,50,50,17,17,65,16],detail)
sheet(root/"Реестр пакетов.xlsx","Контроль",["Пакет","Строк по эталону","Строк от ИИ","Несовпадения"],[14,22,22,85],summary)
print(dict(c));print([x for x in summary if x[-1]!="Совпадение"])
