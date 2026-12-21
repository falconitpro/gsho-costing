-- D-342: участники сделки — доступ сотрудника к конкретной сделке сверх роли (просмотр или полный, как у менеджера).
-- Выдают и снимают КД и ЗГД; запись не удаляется (снятие — revoked_at), срок — valid_to включительно.
CREATE TABLE IF NOT EXISTS deal_participants (
    id VARCHAR(36) PRIMARY KEY,
    deal_id VARCHAR(36) NOT NULL REFERENCES deals(id),
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    level VARCHAR(8) NOT NULL DEFAULT 'view',
    valid_to DATE,
    comment TEXT NOT NULL DEFAULT '',
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at TIMESTAMPTZ,
    revoked_by VARCHAR(36) REFERENCES users(id),
    revoke_reason TEXT NOT NULL DEFAULT '',
    CONSTRAINT ck_deal_participants_level CHECK (level IN ('view', 'full'))
);
CREATE INDEX IF NOT EXISTS ix_deal_participants_deal_id ON deal_participants (deal_id);
CREATE INDEX IF NOT EXISTS ix_deal_participants_user_id ON deal_participants (user_id);
-- один действующий доступ сотрудника к сделке; история снятых — отдельными строками
CREATE UNIQUE INDEX IF NOT EXISTS uq_deal_participants_active ON deal_participants (deal_id, user_id) WHERE revoked_at IS NULL;
