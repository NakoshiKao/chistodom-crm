-- Откат 006 (данные о времени смены статуса восстанавливаются из истории при повторной миграции)
DROP INDEX idx_leads_status_changed;
ALTER TABLE leads DROP COLUMN status_changed_at;
