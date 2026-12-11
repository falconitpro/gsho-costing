-- 115 (D-324): письма из общих ящиков sales@ и supply@ — только сотрудникам с разрешением администратора.
-- По умолчанию разрешения нет ни у кого: администратор включает флажок в карточке сотрудника.
BEGIN;

ALTER TABLE users ADD COLUMN IF NOT EXISTS shared_mail_send BOOLEAN NOT NULL DEFAULT false;

COMMIT;
