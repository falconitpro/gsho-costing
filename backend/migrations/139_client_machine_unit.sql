-- При дублях миграция останавливается без слияния и удаления паспортов.
-- Проверка до обновления приведена в инструкции к поставке.
CREATE UNIQUE INDEX IF NOT EXISTS uq_client_machine_unit
    ON client_machines(deal_id, position_id, unit_no);
