"""Local, conservative parsing of free text. Never correct digits from OCR."""

import re

UNIT = r"(?:[мm]{2}|см|м|kg|кг|[тt]|квт[·⋅ ]?ч|квт|kw[h]?|[мm][³3]|мпа|мм|吨|毫米|千瓦|град\.?|°[cс]?)"
LIMIT = r"(?:не\s+(?:более|менее|ниже|выше)|до|от|[≥≤<>]=?)"
NUMBER = r"[+−-]?\d{1,12}(?:[ \u00a0]\d{3}){0,3}(?:[.,]\d{1,8})?"
MEASURE = re.compile(
    rf"(?P<name>[^:|;=\d]{{2,90}}?)(?:\s*[,:=]\s*|\s+)(?P<value>(?:{LIMIT}\s*)?{NUMBER}\s*{UNIT})[.]?",
    re.IGNORECASE,
)
TERMS = {
    "common.width": ("overall width", "整车宽度", "车宽", "ширина машины по габариту"),
    "common.height": ("overall height", "整车高度", "车高", "габаритная высота машины"),
    "common.length": ("overall length", "整车长度", "车长", "длина машины по габариту"),
    "common.payload": (
        "номинальная нагрузка",
        "г/п машины",
        "rated payload",
        "rated load",
        "额定载荷",
        "额定有效载荷",
    ),
    "common.clearance": (
        "ground clearance",
        "minimum ground clearance",
        "最小离地间隙",
        "просвет под машиной",
    ),
    "lhd.volume": ("bucket capacity", "斗容", "铲斗容量", "ковш вместимостью"),
    "truck.volume": ("body capacity", "车厢容积", "车斗容积", "dump body volume", "геометрический объем кузова без шапки"),
    "charger.duration": ("充电时间", "charging duration", "время полной зарядки акб"),
    "charger.power": ("额定充电功率", "rated charging power", "номинальная мощность зарядной станции"),
    "trans.model": ("变速箱型号", "transmission model", "марка и модель кпп"),
    "diesel.fuel": ("每小时燃油消耗量", "hourly fuel consumption"),
    "battery.energy": (
        "rated battery energy",
        "battery energy",
        "电池标称总能量",
        "номинальная энергия батареи",
    ),
    "battery.usable": (
        "usable battery energy",
        "可用电量",
        "доступная энергия батареи",
    ),
    "battery.voltage": ("rated battery voltage", "电池包额定电压"),
    "traction.peak": ("peak traction motor power", "单台电机峰值功率"),
    "traction.power": ("rated traction motor power", "牵引电机额定功率"),
    "common.turn": ("outside turning radius", "outer turning radius", "外转弯半径", "最小外转弯半径", "радиус поворота наружный"),
    "common.inner_turn": ("inside turning radius", "inner turning radius", "内转弯半径", "внутренний радиус поворота", "радиус поворота внутренний"),
    "common.gross_mass": ("gross vehicle mass", "满载质量", "масса машины с грузом"),
    "common.curb_mass": ("unladen mass", "空载整车质量", "масса машины без груза"),
    "battery.capacity": ("rated battery capacity in ah", "电池额定容量", "емкость акб в а·ч"),
    "charger.interface": ("charging connector type", "充电接口类型"),
    "diesel.power": ("rated diesel engine power", "柴油机额定功率"),
    "lhd.breakout": ("bucket breakout force", "铲斗掘起力"),
    "lhd.suspension": ("bucket suspension type", "铲斗悬挂型式", "тип подвески ковша"),
    "drill.depth": ("drilling depth", "钻孔深度"),
    "drill.diameter": ("borehole diameter", "钻孔直径"),
}
EXACT = {term: key for key, terms in TERMS.items() for term in terms}


def measured(text):
    match = MEASURE.fullmatch(text.strip())
    if match:
        return match["name"].strip(), match["value"].strip()
    return None


def enumerated(raw):
    if " | " in raw or len(raw) > 4000:
        return [raw]
    # Commas can be decimal points; split only before a complete new pair.
    fragments = re.split(r"[;；]|(?<=[а-яА-Яa-zA-Z³])[,，]\s+(?=[^\d])", raw)
    if len(fragments) > 1 and all(measured(f) for f in fragments):
        return [f.strip() for f in fragments]
    if re.search(r"[:：].+[;；]", raw):
        return re.split(r"[;；]\s*(?=[^;；:：|]{2,80}[:：])", raw)
    return [raw]


def extract(text):
    """Shared row parser for typed mail and OCR, including units before limits."""
    pair = measured(text)
    if pair:
        return pair
    m = re.fullmatch(
        rf"([^|:;]{{2,90}}?)[,\s]+({UNIT})(?:\s*[:=]\s*|\s+)((?:{LIMIT}\s*)?{NUMBER})[._ ]*",
        text.strip(),
        re.IGNORECASE,
    )
    if m:
        return m[1].strip(), m[3].strip() + " " + m[2]
    return None
