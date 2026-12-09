-- Ответственный менеджер заявки: кто первым её создал или первым взял в работу.
-- Без REFERENCES: колонку со ссылкой SQLite не умеет удалять, а откат должен работать.
ALTER TABLE leads ADD COLUMN manager_id INTEGER;   -- users.id (admin или manager)
UPDATE leads SET manager_id = (
    SELECT h.user_id FROM status_history h JOIN users u ON u.id = h.user_id
    WHERE h.lead_id = leads.id AND u.role IN ('admin', 'manager')
    ORDER BY h.id LIMIT 1);
CREATE INDEX idx_leads_manager ON leads(manager_id);
