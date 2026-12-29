CREATE TABLE IF NOT EXISTS office_doc_types (
 id varchar(36) PRIMARY KEY, code varchar(16) UNIQUE NOT NULL, name varchar(160) NOT NULL,
 group_name varchar(80) NOT NULL, base_kind varchar(16) NOT NULL, journal varchar(16) NOT NULL,
 template_body text NOT NULL DEFAULT '', required_fields jsonb NOT NULL DEFAULT '[]',
 default_route_id varchar(36) REFERENCES office_routes(id), default_visibility varchar(16) NOT NULL DEFAULT 'members',
 is_active boolean NOT NULL DEFAULT true, sort_order integer NOT NULL DEFAULT 0, editors_only boolean NOT NULL DEFAULT false
);
ALTER TABLE office_docs
 ADD COLUMN IF NOT EXISTS doc_type_id varchar(36) REFERENCES office_doc_types(id),
 ADD COLUMN IF NOT EXISTS recipient_id varchar(36) REFERENCES users(id),
 ADD COLUMN IF NOT EXISTS department varchar(255) NOT NULL DEFAULT '',
 ADD COLUMN IF NOT EXISTS visibility varchar(16) NOT NULL DEFAULT '',
 ADD COLUMN IF NOT EXISTS amount numeric(20,2),
 ADD COLUMN IF NOT EXISTS currency varchar(3) NOT NULL DEFAULT 'RUB',
 ADD COLUMN IF NOT EXISTS financial_details jsonb NOT NULL DEFAULT '{}',
 ADD COLUMN IF NOT EXISTS revision_no integer NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS office_doc_links (
 id varchar(36) PRIMARY KEY, doc_id varchar(36) NOT NULL REFERENCES office_docs(id) ON DELETE CASCADE,
 object_type varchar(16) NOT NULL, object_id varchar(36) NOT NULL, is_primary boolean NOT NULL,
 created_by varchar(36) NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 CONSTRAINT uq_work_link UNIQUE(doc_id,object_type,object_id)
);
CREATE INDEX IF NOT EXISTS ix_work_object ON office_doc_links(object_type,object_id);
CREATE TABLE IF NOT EXISTS office_doc_revisions (
 id varchar(36) PRIMARY KEY, doc_id varchar(36) NOT NULL REFERENCES office_docs(id),
 revision_no integer NOT NULL, snapshot jsonb NOT NULL, created_by varchar(36) NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), reason text NOT NULL,
 CONSTRAINT uq_work_revision UNIQUE(doc_id,revision_no)
);
INSERT INTO office_doc_types(id,code,name,group_name,base_kind,journal,sort_order,required_fields) VALUES
('work-1','СЗ','Служебная записка','Записки','memo','СЗ',1,'["recipient"]'),
('work-2','ДЗ','Докладная записка','Записки','memo','СЗ',2,'["recipient"]'),
('work-3','ОЗ','Объяснительная записка','Записки','memo','СЗ',3,'["recipient"]'),
('work-4','ЗЗ','Заявка на закупку','Заявки','internal','ВН',4,'[]'),
('work-5','ЗО','Заявка на оплату','Заявки','internal','ВН',5,'["amount"]'),
('work-6','ЗК','Заявка на командировку','Заявки','internal','ВН',6,'[]'),
('work-7','ЗР','Заявка на дополнительные расходы','Заявки','internal','ВН',7,'["amount"]'),
('work-8','КУ','Согласование коммерческих условий','Коммерческие','internal','ВН',8,'[]'),
('work-9','ТР','Техническое решение','Технические','internal','ВН',9,'[]'),
('work-10','ЗКЛ','Заключение','Внутренние','internal','ВН',10,'[]'),
('work-11','ПТ','Протокол','Внутренние','internal','ВН',11,'[]'),
('work-12','АК','Акт','Внутренние','internal','ВН',12,'[]'),
('work-13','ПЛ','Положение','Нормативные','internal','ВН',13,'[]'),
('work-14','ИН','Инструкция','Нормативные','internal','ВН',14,'[]'),
('work-15','ВН','Прочий внутренний документ','Внутренние','internal','ВН',15,'[]')
ON CONFLICT DO NOTHING;
