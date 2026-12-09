-- Откат 008: ответственный менеджер убирается (при повторной миграции восстанавливается из истории)
DROP INDEX idx_leads_manager;
ALTER TABLE leads DROP COLUMN manager_id;
