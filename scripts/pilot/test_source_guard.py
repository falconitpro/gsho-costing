import unittest

from source_guard import NeedsReview, questionnaire, factory_lines, check_review


class GuardTest(unittest.TestCase):
    line = "L1. Машина модели Т-1. Количество: 2 шт.; сервис до 4000 м·ч. Клиренс строго больше 32 см."

    def test_exact_complete_requirement(self):
        row, = questionnaire(self.line)
        self.assertEqual((row["source_line"], row["requirement"], row["qty"], row["hours"]),
                         (self.line, "Клиренс строго больше 32 см", 2, 4000))

    def test_no_model_only_or_partial_positions(self):
        for doc in ("", "Только обложка", self.line.split(" Клиренс")[0],
                    self.line.replace("Клиренс строго больше 32 см", "Машина модели Т-1"),
                    self.line + "\nдополнительное условие", self.line + "\n" + self.line,
                    self.line.replace("L1.", "L2.")):
            with self.subTest(doc=doc), self.assertRaises(NeedsReview):
                questionnaire(doc)

    def test_no_unanchored_factory_decisions(self):
        rows=questionnaire(self.line)
        with self.assertRaises(NeedsReview):
            factory_lines("L2: другое",rows)
        lines=factory_lines("L1: Рабочий просвет 320 мм.",rows)
        good=dict(id="L1",disposition="deviation",quote=lines["L1"])
        self.assertEqual(check_review([good],lines),[good])
        for bad in ([], [good,good], [dict(good,quote="320 мм")],
                    [dict(good,id="L2")], [dict(good,disposition="yes")]):
            with self.subTest(bad=bad), self.assertRaises(NeedsReview):
                check_review(bad,lines)
