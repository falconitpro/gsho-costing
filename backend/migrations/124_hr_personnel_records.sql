-- «Персонал», этап 5 (ТЗ 6.8): трудовые договоры и допсоглашения, отметки о проведении кадровых событий в ЗУП,
-- трудовые книжки и их движение, сведения ЕФС-1 по событиям, приказы по организации (ссылки на Канцелярию). Только новые таблицы.
-- Условия оплаты в договорах — только зашифрованными (pay_enc). Отметки ЗУП, движение и записи книжек — только добавление (триггер).
-- Настройки сроков ЕФС-1 не засеваются: без настройки срок «не настроен».
BEGIN;
CREATE TABLE IF NOT EXISTS hr_contracts (
	id VARCHAR(36) NOT NULL, 
	case_id VARCHAR(36), 
	kind VARCHAR(16) NOT NULL, 
	parent_id VARCHAR(36), 
	version_no INTEGER NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	employment_id VARCHAR(36) NOT NULL, 
	event_id VARCHAR(36), 
	number VARCHAR(64) NOT NULL, 
	doc_date DATE, 
	effective_from DATE, 
	position_id VARCHAR(36), 
	department_id VARCHAR(36), 
	schedule VARCHAR(255) NOT NULL, 
	probation_months INTEGER, 
	term VARCHAR(16) NOT NULL, 
	term_until DATE, 
	changes TEXT NOT NULL, 
	pay_enc TEXT NOT NULL, 
	kid VARCHAR(16) NOT NULL, 
	employer_signed_on DATE, 
	employee_signed_on DATE, 
	lawyer_task_id VARCHAR(36), 
	approver_id VARCHAR(36), 
	status VARCHAR(16) NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	idem_key VARCHAR(64), 
	version INTEGER NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (case_id), 
	FOREIGN KEY(case_id) REFERENCES hr_cases (id), 
	FOREIGN KEY(parent_id) REFERENCES hr_contracts (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(employment_id) REFERENCES hr_employments (id), 
	FOREIGN KEY(event_id) REFERENCES hr_employee_events (id), 
	FOREIGN KEY(position_id) REFERENCES hr_positions (id), 
	FOREIGN KEY(department_id) REFERENCES hr_departments (id), 
	FOREIGN KEY(approver_id) REFERENCES users (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_contracts_employee_id ON hr_contracts (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_contracts_employer_id ON hr_contracts (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_contracts_employment_id ON hr_contracts (employment_id);
CREATE INDEX IF NOT EXISTS ix_hr_contracts_event_id ON hr_contracts (event_id);
CREATE INDEX IF NOT EXISTS ix_hr_contracts_parent_id ON hr_contracts (parent_id);
CREATE TABLE IF NOT EXISTS hr_event_zup (
	id VARCHAR(36) NOT NULL, 
	event_id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	doc_no VARCHAR(64) NOT NULL, 
	posted_on DATE, 
	zup_effective_from DATE, 
	source VARCHAR(16) NOT NULL, 
	cancels_id VARCHAR(36), 
	comment TEXT NOT NULL, 
	idem_key VARCHAR(64), 
	recorded_by VARCHAR(36), 
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(event_id) REFERENCES hr_employee_events (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(cancels_id) REFERENCES hr_event_zup (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(recorded_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_event_zup_employer_id ON hr_event_zup (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_event_zup_event_id ON hr_event_zup (event_id);
CREATE TABLE IF NOT EXISTS hr_work_books (
	id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	form VARCHAR(16) NOT NULL, 
	basis VARCHAR(16) NOT NULL, 
	basis_ref VARCHAR(128) NOT NULL, 
	chosen_on DATE, 
	storage VARCHAR(255) NOT NULL, 
	responsible_id VARCHAR(36), 
	version INTEGER NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_hr_work_book UNIQUE (employee_id, employer_id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(responsible_id) REFERENCES users (id), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_work_books_employee_id ON hr_work_books (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_work_books_employer_id ON hr_work_books (employer_id);
CREATE TABLE IF NOT EXISTS hr_work_book_moves (
	id VARCHAR(36) NOT NULL, 
	book_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	"on" DATE NOT NULL, 
	ref VARCHAR(128) NOT NULL, 
	storage VARCHAR(255) NOT NULL, 
	comment TEXT NOT NULL, 
	idem_key VARCHAR(64), 
	recorded_by VARCHAR(36), 
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(book_id) REFERENCES hr_work_books (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(recorded_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_work_book_moves_book_id ON hr_work_book_moves (book_id);
CREATE TABLE IF NOT EXISTS hr_work_book_entries (
	id VARCHAR(36) NOT NULL, 
	book_id VARCHAR(36) NOT NULL, 
	event_id VARCHAR(36), 
	office_doc_id VARCHAR(36), 
	entry_no VARCHAR(16) NOT NULL, 
	entry_on DATE NOT NULL, 
	text TEXT NOT NULL, 
	cancels_id VARCHAR(36), 
	idem_key VARCHAR(64), 
	recorded_by VARCHAR(36), 
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(book_id) REFERENCES hr_work_books (id), 
	FOREIGN KEY(event_id) REFERENCES hr_employee_events (id), 
	FOREIGN KEY(office_doc_id) REFERENCES office_docs (id), 
	FOREIGN KEY(cancels_id) REFERENCES hr_work_book_entries (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(recorded_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_work_book_entries_book_id ON hr_work_book_entries (book_id);
CREATE INDEX IF NOT EXISTS ix_hr_work_book_entries_event_id ON hr_work_book_entries (event_id);
CREATE TABLE IF NOT EXISTS hr_efs_items (
	id VARCHAR(36) NOT NULL, 
	event_id VARCHAR(36) NOT NULL, 
	purpose VARCHAR(16) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	due_on DATE, 
	status VARCHAR(16) NOT NULL, 
	formed_on DATE, 
	sent_on DATE, 
	sent_by VARCHAR(36), 
	channel VARCHAR(16) NOT NULL, 
	receipt_no VARCHAR(64) NOT NULL, 
	receipt_on DATE, 
	error TEXT NOT NULL, 
	late_reason TEXT NOT NULL, 
	history JSONB NOT NULL, 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_hr_efs_event UNIQUE (event_id, purpose), 
	FOREIGN KEY(event_id) REFERENCES hr_employee_events (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(sent_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_efs_items_employee_id ON hr_efs_items (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_efs_items_employer_id ON hr_efs_items (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_efs_items_event_id ON hr_efs_items (event_id);
CREATE TABLE IF NOT EXISTS hr_org_orders (
	id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	topic VARCHAR(24) NOT NULL, 
	office_doc_id VARCHAR(36) NOT NULL, 
	idem_key VARCHAR(64), 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	UNIQUE (office_doc_id), 
	FOREIGN KEY(office_doc_id) REFERENCES office_docs (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_org_orders_employer_id ON hr_org_orders (employer_id);
DROP TRIGGER IF EXISTS hr_event_zup_no_update ON hr_event_zup;
CREATE TRIGGER hr_event_zup_no_update BEFORE UPDATE OR DELETE ON hr_event_zup
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_event_zup_no_truncate ON hr_event_zup;
CREATE TRIGGER hr_event_zup_no_truncate BEFORE TRUNCATE ON hr_event_zup
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_work_book_moves_no_update ON hr_work_book_moves;
CREATE TRIGGER hr_work_book_moves_no_update BEFORE UPDATE OR DELETE ON hr_work_book_moves
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_work_book_moves_no_truncate ON hr_work_book_moves;
CREATE TRIGGER hr_work_book_moves_no_truncate BEFORE TRUNCATE ON hr_work_book_moves
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_work_book_entries_no_update ON hr_work_book_entries;
CREATE TRIGGER hr_work_book_entries_no_update BEFORE UPDATE OR DELETE ON hr_work_book_entries
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_work_book_entries_no_truncate ON hr_work_book_entries;
CREATE TRIGGER hr_work_book_entries_no_truncate BEFORE TRUNCATE ON hr_work_book_entries
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
COMMIT;
