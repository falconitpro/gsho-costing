-- Компании группы: продавец по умолчанию (задаёт ЗГД) и продавец в сделке (меняют ФД, ЗГД, КД).
-- Второе юрлицо в РФ тоже продаёт клиентам — документы, финансы и КП берут продавца сделки, а не «первую компанию с отметкой».
ALTER TABLE legal_entities ADD COLUMN IF NOT EXISTS is_default_seller BOOLEAN NOT NULL DEFAULT FALSE;
UPDATE legal_entities SET is_default_seller = TRUE
 WHERE id = (SELECT id FROM legal_entities WHERE sells_to_clients AND is_active ORDER BY code LIMIT 1)
   AND NOT EXISTS (SELECT 1 FROM legal_entities WHERE is_default_seller);
CREATE UNIQUE INDEX IF NOT EXISTS uq_legal_entities_default_seller ON legal_entities (is_default_seller) WHERE is_default_seller;

ALTER TABLE deals ADD COLUMN IF NOT EXISTS seller_entity_id VARCHAR(36) REFERENCES legal_entities(id);
-- существующие сделки: продавец по договору с клиентом из юридического блока, иначе — продавец по умолчанию
UPDATE deals d SET seller_entity_id = c.own_entity_id
  FROM (SELECT DISTINCT ON (deal_id) deal_id, own_entity_id FROM contracts
         WHERE deal_id IS NOT NULL AND cp_kind = 'client' AND own_entity_id IS NOT NULL ORDER BY deal_id, created_at) c
 WHERE d.id = c.deal_id AND d.seller_entity_id IS NULL;
UPDATE deals SET seller_entity_id = (SELECT id FROM legal_entities WHERE is_default_seller LIMIT 1) WHERE seller_entity_id IS NULL;
