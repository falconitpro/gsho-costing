-- D-302: «Сделать поручением» — ссылка задачи на поручение, в которое её перевели
ALTER TABLE work_tasks ADD COLUMN IF NOT EXISTS assignment_id VARCHAR(36);
