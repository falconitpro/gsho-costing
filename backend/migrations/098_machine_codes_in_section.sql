-- 098 (D-313): русские коды разделов классификатора и номера видов по порядку внутри раздела.
-- LHD → ПДМ, TRK → ШАС, GSE → КРП, SCL → ОБН, TRN → ТРН, UTL → СЕР, SPC → СПО, POT → КФР, HST → ПОД, AUX → ТЕХ.
-- Код вида — код раздела и номер с 01: ПДМ-01…ПДМ-04, СЕР-01…СЕР-20. Порядок видов прежний (номер по файлу, затем название).
-- Повторный запуск ничего не меняет. Названия, китайские названия, связи с моделями и сделками не затрагиваются.
BEGIN;

UPDATE machine_sections s SET code = v.new, updated_at = now()
FROM (VALUES
    ('LHD', 'ПДМ'),
    ('TRK', 'ШАС'),
    ('GSE', 'КРП'),
    ('SCL', 'ОБН'),
    ('TRN', 'ТРН'),
    ('UTL', 'СЕР'),
    ('SPC', 'СПО'),
    ('POT', 'КФР'),
    ('HST', 'ПОД'),
    ('AUX', 'ТЕХ')
) AS v(old, new)
WHERE s.code = v.old AND NOT EXISTS (SELECT 1 FROM machine_sections x WHERE x.code = v.new);

WITH r AS (
    SELECT t.id, s.code AS sc,
           row_number() OVER (PARTITION BY t.section_id ORDER BY t.no NULLS LAST, lower(t.name)) AS n
    FROM machine_types t JOIN machine_sections s ON s.id = t.section_id
)
UPDATE machine_types m
SET no = r.n,
    code = r.sc || '-' || CASE WHEN r.n < 10 THEN '0' || r.n::text ELSE r.n::text END,
    updated_at = now()
FROM r
WHERE m.id = r.id
  AND (m.no IS DISTINCT FROM r.n OR m.code <> r.sc || '-' || CASE WHEN r.n < 10 THEN '0' || r.n::text ELSE r.n::text END);

COMMIT;
