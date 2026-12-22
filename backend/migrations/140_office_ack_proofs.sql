CREATE TABLE IF NOT EXISTS office_ack_proofs (
    doc_id varchar(36) NOT NULL REFERENCES office_docs(id),
    user_id varchar(36) NOT NULL REFERENCES users(id),
    version integer NOT NULL,
    document_hash varchar(64) NOT NULL,
    files jsonb NOT NULL,
    assigned_at timestamptz NOT NULL,
    confirmed_at timestamptz NOT NULL,
    PRIMARY KEY (doc_id, user_id)
);
CREATE OR REPLACE FUNCTION office_ack_readonly() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Office acknowledgement proofs are append-only';
END;
$$;
DROP TRIGGER IF EXISTS office_ack_readonly ON office_ack_proofs;
CREATE TRIGGER office_ack_readonly BEFORE DELETE OR UPDATE ON office_ack_proofs
    FOR EACH ROW EXECUTE FUNCTION office_ack_readonly();
DROP TRIGGER IF EXISTS office_ack_no_truncate ON office_ack_proofs;
CREATE TRIGGER office_ack_no_truncate BEFORE TRUNCATE ON office_ack_proofs
    FOR EACH STATEMENT EXECUTE FUNCTION office_ack_readonly();
