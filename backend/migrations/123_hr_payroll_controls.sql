-- «Персонал», этап 4: состав ведомостей, НДФЛ за половину месяца, вычеты, исполнительные документы. Только новые таблицы;
-- история — в hr_case_entries (только добавление); уплата НДФЛ — finance_obligations (source_type=hr_ndfl).
-- Реквизиты и суммы исполнительных документов — только зашифрованными (data_enc). Настройки сроков не засеваются.
BEGIN;
CREATE TABLE IF NOT EXISTS hr_sheet_members (
	id VARCHAR(36) NOT NULL, 
	sheet_id VARCHAR(36) NOT NULL, 
	employment_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_hr_sheet_member UNIQUE (sheet_id, employment_id), 
	FOREIGN KEY(sheet_id) REFERENCES hr_payroll_sheets (id), 
	FOREIGN KEY(employment_id) REFERENCES hr_employments (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_sheet_members_employee_id ON hr_sheet_members (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_sheet_members_employment_id ON hr_sheet_members (employment_id);
CREATE INDEX IF NOT EXISTS ix_hr_sheet_members_sheet_id ON hr_sheet_members (sheet_id);
CREATE TABLE IF NOT EXISTS hr_ndfl_periods (
	id VARCHAR(36) NOT NULL, 
	case_id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	period DATE NOT NULL, 
	half INTEGER NOT NULL, 
	withheld_enc TEXT NOT NULL, 
	kid VARCHAR(16) NOT NULL, 
	zup_ref VARCHAR(64) NOT NULL, 
	withheld_on DATE, 
	notice_ref VARCHAR(64) NOT NULL, 
	notice_on DATE, 
	paid_ref VARCHAR(64) NOT NULL, 
	paid_on DATE, 
	finance_obligation_id VARCHAR(36), 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_hr_ndfl_period UNIQUE (employer_id, period, half), 
	FOREIGN KEY(case_id) REFERENCES hr_cases (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_ndfl_periods_case_id ON hr_ndfl_periods (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_ndfl_periods_employer_id ON hr_ndfl_periods (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_ndfl_periods_period ON hr_ndfl_periods (period);
CREATE TABLE IF NOT EXISTS hr_ndfl_deductions (
	id VARCHAR(36) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	employment_id VARCHAR(36), 
	kind VARCHAR(16) NOT NULL, 
	basis VARCHAR(16) NOT NULL, 
	doc_no VARCHAR(64) NOT NULL, 
	doc_date DATE, 
	received_on DATE NOT NULL, 
	from_month DATE NOT NULL, 
	recalc_ref VARCHAR(64) NOT NULL, 
	recalc_on DATE, 
	status VARCHAR(16) NOT NULL, 
	comment TEXT NOT NULL, 
	idem_key VARCHAR(64), 
	version INTEGER NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(employment_id) REFERENCES hr_employments (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_ndfl_deductions_employee_id ON hr_ndfl_deductions (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_ndfl_deductions_employer_id ON hr_ndfl_deductions (employer_id);
CREATE TABLE IF NOT EXISTS hr_writs (
	id VARCHAR(36) NOT NULL, 
	number VARCHAR(24) NOT NULL, 
	employer_id VARCHAR(36) NOT NULL, 
	employee_id VARCHAR(36) NOT NULL, 
	employment_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	doc_kind VARCHAR(16) NOT NULL, 
	received_on DATE NOT NULL, 
	method VARCHAR(16) NOT NULL, 
	share_pct NUMERIC(5, 2), 
	keep_min BOOLEAN NOT NULL, 
	data_enc TEXT NOT NULL, 
	kid VARCHAR(16) NOT NULL, 
	zup_ref VARCHAR(64) NOT NULL, 
	zup_on DATE, 
	status VARCHAR(16) NOT NULL, 
	end_reason VARCHAR(16) NOT NULL, 
	ended_on DATE, 
	return_due DATE, 
	returned_on DATE, 
	return_ref VARCHAR(64) NOT NULL, 
	idem_key VARCHAR(64), 
	version INTEGER NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (number), 
	FOREIGN KEY(employer_id) REFERENCES legal_entities (id), 
	FOREIGN KEY(employee_id) REFERENCES hr_employees (id), 
	FOREIGN KEY(employment_id) REFERENCES hr_employments (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_writs_employee_id ON hr_writs (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_writs_employer_id ON hr_writs (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_writs_employment_id ON hr_writs (employment_id);
CREATE TABLE IF NOT EXISTS hr_writ_months (
	id VARCHAR(36) NOT NULL, 
	writ_id VARCHAR(36) NOT NULL, 
	period DATE NOT NULL, 
	paid_on DATE, 
	data_enc TEXT NOT NULL, 
	kid VARCHAR(16) NOT NULL, 
	has_diff BOOLEAN NOT NULL, 
	diff_reason TEXT NOT NULL, 
	over_limit BOOLEAN NOT NULL, 
	transfer_due DATE, 
	transferred_on DATE, 
	transfer_ref VARCHAR(64) NOT NULL, 
	idem_key VARCHAR(64), 
	version INTEGER NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_hr_writ_month UNIQUE (writ_id, period), 
	FOREIGN KEY(writ_id) REFERENCES hr_writs (id), 
	UNIQUE (idem_key), 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_writ_months_period ON hr_writ_months (period);
CREATE INDEX IF NOT EXISTS ix_hr_writ_months_writ_id ON hr_writ_months (writ_id);
COMMIT;
