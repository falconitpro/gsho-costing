-- 116 (D-325, этап 2 плана почты): входящие письма общих ящиков через Microsoft Graph — пилот на supply@.
-- mail_mailboxes — подключённые ящики (подписка Graph, deltaLink); mail_messages — метаданные писем CRM (исходящие
-- из sales@/supply@ — для распознавания ответов) и входящих (привязка к сделке). Текст привязанного письма — в ленте сделки,
-- у непривязанных — только метаданные и предпросмотр 90 дней.
BEGIN;

CREATE TABLE IF NOT EXISTS mail_mailboxes (
    id VARCHAR(36) PRIMARY KEY,
    address VARCHAR(320) NOT NULL,
    box VARCHAR(16) NOT NULL DEFAULT 'supply',
    section VARCHAR(16) NOT NULL DEFAULT 'pricing',
    enabled BOOLEAN NOT NULL DEFAULT true,
    since TIMESTAMPTZ NOT NULL DEFAULT now(),
    delta_link TEXT,
    last_sync_at TIMESTAMPTZ,
    last_ok_at TIMESTAMPTZ,
    last_error VARCHAR(500) NOT NULL DEFAULT '',
    pending BOOLEAN NOT NULL DEFAULT false,
    subscription_id VARCHAR(100),
    subscription_until TIMESTAMPTZ,
    client_state VARCHAR(64) NOT NULL DEFAULT '',
    enabled_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_mail_mailboxes_address UNIQUE (address)
);

CREATE TABLE IF NOT EXISTS mail_messages (
    id VARCHAR(36) PRIMARY KEY,
    mailbox VARCHAR(320) NOT NULL,
    direction VARCHAR(4) NOT NULL DEFAULT 'in',
    internet_message_id VARCHAR(500) NOT NULL,
    conversation_id VARCHAR(500) NOT NULL DEFAULT '',
    graph_id VARCHAR(500) NOT NULL DEFAULT '',
    from_addr VARCHAR(320) NOT NULL DEFAULT '',
    to_addrs JSONB NOT NULL DEFAULT '[]',
    subject VARCHAR(500) NOT NULL DEFAULT '',
    preview VARCHAR(500) NOT NULL DEFAULT '',
    at TIMESTAMPTZ,
    web_link TEXT NOT NULL DEFAULT '',
    deal_id VARCHAR(36) REFERENCES deals(id),
    ref VARCHAR(120) NOT NULL DEFAULT '',
    section VARCHAR(16) NOT NULL DEFAULT '',
    actor_id VARCHAR(36) REFERENCES users(id),
    status VARCHAR(16) NOT NULL DEFAULT 'sent',
    rule VARCHAR(16) NOT NULL DEFAULT '',
    feed_entry_id VARCHAR(36),
    attachments INTEGER NOT NULL DEFAULT 0,
    blocked JSONB NOT NULL DEFAULT '[]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_mail_messages_box_imid UNIQUE (mailbox, internet_message_id)
);
CREATE INDEX IF NOT EXISTS ix_mail_messages_internet_message_id ON mail_messages (internet_message_id);
CREATE INDEX IF NOT EXISTS ix_mail_messages_conversation_id ON mail_messages (conversation_id);
CREATE INDEX IF NOT EXISTS ix_mail_messages_deal_id ON mail_messages (deal_id);

COMMIT;
