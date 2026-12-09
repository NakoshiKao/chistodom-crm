-- Когда заявка встала в текущий статус: от этого считаются просрочки на доске.
-- Для старых заявок: последняя запись истории о переходе в этот статус, иначе дата этапа, иначе дата создания.
ALTER TABLE leads ADD COLUMN status_changed_at TEXT;
UPDATE leads SET status_changed_at = COALESCE(
    (SELECT MAX(h.changed_at) FROM status_history h WHERE h.lead_id = leads.id AND h.to_status = leads.status),
    CASE status
        WHEN 'paid' THEN paid_at
        WHEN 'rejected' THEN rejected_at
        WHEN 'done' THEN completed_at
        WHEN 'contacted' THEN first_contact_at
    END,
    created_at);
CREATE INDEX idx_leads_status_changed ON leads(status, status_changed_at);
