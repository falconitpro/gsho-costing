CREATE TABLE IF NOT EXISTS sales_inquiries (
    id varchar(36) PRIMARY KEY, source varchar(40) NOT NULL, external_id varchar(128) NOT NULL,
    owner varchar(36) REFERENCES users(id), state varchar(20) NOT NULL, revision integer NOT NULL,
    notice jsonb NOT NULL, analysis jsonb NOT NULL, history jsonb NOT NULL, links jsonb NOT NULL, documents jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_inquiry_origin UNIQUE(source,external_id)
);
CREATE TABLE IF NOT EXISTS inquiry_sources (
    id varchar(40) PRIMARY KEY, enabled boolean NOT NULL, terms jsonb NOT NULL, report jsonb NOT NULL, last_ok date,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
