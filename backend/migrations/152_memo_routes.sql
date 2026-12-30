-- D-356: маршрут согласования по виду записки. NULL — согласующих выбирает автор.
ALTER TABLE office_doc_types ADD COLUMN IF NOT EXISTS auto_route jsonb;
UPDATE office_doc_types SET auto_route = '{"head": true, "steps": []}' WHERE id = 'work-1' AND auto_route IS NULL;
INSERT INTO office_doc_types(id,code,name,group_name,base_kind,journal,template_body,default_visibility,is_active,editors_only,sort_order,required_fields,auto_route) VALUES
('work-16','СЗ-СК','Скидка или особая цена','Записки','memo','СЗ','','members',true,false,3,'["recipient","client","deal_or_contract","amount"]',
 '{"head": true, "steps": [{"role": "cd"}, {"role": "fd"}]}'),
('work-17','СЗ-ОП','Отсрочка или изменение оплаты','Записки','memo','СЗ','','members',true,false,3,'["recipient","client","contract","amount","planned"]',
 '{"head": true, "steps": [{"role": "cd"}, {"role": "fd"}, {"role": "lawyer"}]}'),
('work-18','СЗ-РЗ','Расход или закупка','Записки','memo','СЗ','','members',true,false,3,'["recipient","amount"]',
 '{"head": true, "steps": [{"role": "fd"}]}'),
('work-19','СЗ-ОД','Отступление от договора','Записки','memo','СЗ','','members',true,false,3,'["recipient","contract"]',
 '{"head": true, "steps": [{"role": "lawyer"}, {"role": "cd"}]}')
ON CONFLICT DO NOTHING;
