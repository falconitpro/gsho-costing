-- D-326: прайс производителя по детали (EXW, валюта, цена за N единиц, дата) и пометка «наименование нужно подтвердить».
-- Только новая таблица и два новых столбца с пустым значением по умолчанию; прежние данные не меняются.
BEGIN;
ALTER TABLE parts ADD COLUMN IF NOT EXISTS name_status VARCHAR(24) NOT NULL DEFAULT '';
ALTER TABLE parts ADD COLUMN IF NOT EXISTS name_source VARCHAR(512) NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS part_factory_prices (
	id VARCHAR(36) NOT NULL, 
	part_id VARCHAR(36) NOT NULL, 
	manufacturer VARCHAR(255) NOT NULL, 
	price NUMERIC(20, 6) NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	per_qty FLOAT NOT NULL, 
	unit VARCHAR(16) NOT NULL, 
	incoterms VARCHAR(8) NOT NULL, 
	place VARCHAR(128) NOT NULL, 
	valid_from DATE NOT NULL, 
	source VARCHAR(255) NOT NULL, 
	source_ref VARCHAR(128) NOT NULL, 
	created_by VARCHAR(36), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_part_factory_price UNIQUE (part_id, manufacturer, valid_from, source_ref), 
	FOREIGN KEY(part_id) REFERENCES parts (id) ON DELETE CASCADE, 
	FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_part_factory_prices_part_id ON part_factory_prices (part_id);
COMMIT;
