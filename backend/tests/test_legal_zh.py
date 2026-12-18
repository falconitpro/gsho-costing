"""Китайские тексты закупочного договора (язык ru-zh): оплата, срок, гарантия, сумма прописью."""
from app.services.legal_zh import amount_words_zh, int_zh, pay_text_zh, production_term_zh, warranty_zh


def test_amount_words_zh():
    assert amount_words_zh(1771224.65, "CNY") == "人民币壹佰柒拾柒万壹仟贰佰贰拾肆元陆角伍分"
    assert amount_words_zh(71224.65, "CNY") == "人民币柒万壹仟贰佰贰拾肆元陆角伍分"
    assert amount_words_zh(100005, "CNY") == "人民币壹拾万零伍元整"
    assert amount_words_zh(1000000, "USD") == "美元壹佰万元整"
    assert amount_words_zh(1010.05, "CNY") == "人民币壹仟零壹拾元零伍分"
    assert amount_words_zh(0.05, "CNY") == "人民币伍分"
    assert int_zh(100000001) == "壹亿零壹" and int_zh(20000) == "贰万"


def test_pay_text_zh():
    lines = [{"event": "factory_contract", "share_pct": 30, "offset_days": 14, "offset_kind": "working"},
             {"event": "readiness", "share_pct": 70, "offset_days": 14, "offset_kind": "working", "via": "lc"},
             {"event": "runtime", "share_pct": 5, "runtime_hours": 500}]
    assert pay_text_zh(lines) == "30% — 本合同签订后14个工作日内；70% — 收到货物备妥待运通知后14个工作日内（信用证）；5% — 设备运行500工时后"
    assert pay_text_zh([]) == ""


def test_term_and_warranty_zh():
    assert production_term_zh({"value": 12, "unit": "weeks", "start_event": "factory_prepayment"}, None) == "自收到预付款之日起12周内"
    assert production_term_zh({}, 90) == "自本合同签订之日起90个日历日内"
    assert production_term_zh({"unit": "date", "fixed_date": "01.03.2027"}, None) == "01.03.2027前"
    assert production_term_zh({}, None) == ""
    assert warranty_zh(15, 1500) == "15个月或1500工时（以先到者为准）" and warranty_zh(12, None) == "12个月" and warranty_zh(None, None) == ""
