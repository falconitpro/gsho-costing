-- «Персонал», этап 3: график отпусков (версии и части отпуска), увольнения, требования СФР. Только новые таблицы;
-- история — в hr_case_entries (только добавление), выплата окончательного расчёта — finance_obligations (source_type=hr_termination).
-- Настройки сроков (vacation_notice_days_before и др.) не засеваются: их вносит бухгалтер в справочник по работодателю.
BEGIN;
CREATE TABLE IF NOT EXISTS hr_vacation_schedules (
	id VARCHAR(36) NOT NULL, 
	case_id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	year INTEGER NOT NULL, 
	version_no INTEGER NOT NULL, 
	parent_id VARCHAR(36), 
	status VARCHAR(16) NOT NULL, 
	reason TEXT NOT NULL, 
	exclusions JSONB NOT NULL, 
	office_doc_id VARCHAR(36), 
	approved_on DATE, 
	created_by VARCHAR(36), 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_hr_vacation_schedules UNIQUE (employer_id, year, version_no), 
	FOREIGN KEY(case_id) REFERENCES hr_cases (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(parent_id) REFERENCES hr_vacation_schedules (id), 
	FOREIGN KEY(office_doc_id) REFERENCES office_docs (id), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_schedules_case_id ON hr_vacation_schedules (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_schedules_employer_id ON hr_vacation_schedules (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_schedules_year ON hr_vacation_schedules (year);
CREATE TABLE IF NOT EXISTS hr_vacation_plan_items (
	id VARCHAR(36) NOT NULL, 
	schedule_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	employment_id VARCHAR(36) NOT NULL, 
	wish_from DATE, 
	wish_to DATE, 
	wish_note TEXT NOT NULL, 
	date_from DATE NOT NULL, 
	date_to DATE NOT NULL, 
	days INTEGER NOT NULL, 
	note TEXT NOT NULL, 
	origin_id VARCHAR(36), 
	approver_id VARCHAR(36), 
	approved_at TIMESTAMP WITH TIME ZONE, 
	approved_by VARCHAR(36), 
	approve_confirm VARCHAR(16) NOT NULL, 
	reject_comment TEXT NOT NULL, 
	ack_on DATE, 
	ack_confirm VARCHAR(16) NOT NULL, 
	ack_ref VARCHAR(64) NOT NULL, 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(schedule_id) REFERENCES hr_vacation_schedules (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(employment_id) REFERENCES hr_employments (id), 
	FOREIGN KEY(approver_id) REFERENCES users (id), 
	FOREIGN KEY(approved_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_plan_items_employee_id ON hr_vacation_plan_items (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_plan_items_employment_id ON hr_vacation_plan_items (employment_id);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_plan_items_schedule_id ON hr_vacation_plan_items (schedule_id);
CREATE TABLE IF NOT EXISTS hr_terminations (
	id VARCHAR(36) NOT NULL, 
	case_id VARCHAR(36) NOT NULL, 
	event_id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	employment_id VARCHAR(36) NOT NULL, 
	last_day DATE NOT NULL, 
	comp_days NUMERIC(6, 2), 
	comp_as_of DATE, 
	order_signed_on DATE, 
	amount_enc TEXT NOT NULL, 
	paid_on DATE, 
	book_kind VARCHAR(16) NOT NULL, 
	book_on DATE, 
	finance_obligation_id VARCHAR(36), 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(case_id) REFERENCES hr_cases (id), 
	FOREIGN KEY(event_id) REFERENCES hr_employee_events (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(employment_id) REFERENCES hr_employments (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_terminations_case_id ON hr_terminations (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_terminations_employee_id ON hr_terminations (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_terminations_employer_id ON hr_terminations (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_terminations_employment_id ON hr_terminations (employment_id);
CREATE INDEX IF NOT EXISTS ix_hr_terminations_event_id ON hr_terminations (event_id);
CREATE INDEX IF NOT EXISTS ix_hr_terminations_last_day ON hr_terminations (last_day);
CREATE TABLE IF NOT EXISTS hr_sfr_requests (
	id VARCHAR(36) NOT NULL, 
	case_id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	req_no VARCHAR(64) NOT NULL, 
	req_date DATE NOT NULL, 
	channel VARCHAR(16) NOT NULL, 
	posted_on DATE, 
	received_on DATE NOT NULL, 
	subject TEXT NOT NULL, 
	employee_id VARCHAR(36), 
	notice_on DATE, 
	extended_to DATE, 
	answer_status VARCHAR(16) NOT NULL, 
	sent_on DATE, 
	send_method VARCHAR(16) NOT NULL, 
	receipt_no VARCHAR(64) NOT NULL, 
	receipt_on DATE, 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(case_id) REFERENCES hr_cases (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_sfr_requests_case_id ON hr_sfr_requests (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_sfr_requests_employer_id ON hr_sfr_requests (employer_id);
CREATE TABLE IF NOT EXISTS hr_sfr_items (
	id VARCHAR(36) NOT NULL, 
	request_id VARCHAR(36) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	owner_id VARCHAR(36), 
	state VARCHAR(16) NOT NULL, 
	remark TEXT NOT NULL, 
	file_id VARCHAR(36), 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(request_id) REFERENCES hr_sfr_requests (id), 
	FOREIGN KEY(owner_id) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_sfr_items_request_id ON hr_sfr_items (request_id);
COMMIT;
