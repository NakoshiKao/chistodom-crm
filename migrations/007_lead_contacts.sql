-- Журнал контактов с клиентом по заявке: кто, когда, как связался, что договорились,
-- когда напомнить. Последний контакт и дата напоминания продублированы в leads для доски.
CREATE TABLE lead_contacts (
    id              INTEGER PRIMARY KEY,
    lead_id         INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    user_id         INTEGER REFERENCES users(id),
    channel         TEXT NOT NULL CHECK (channel IN ('phone', 'whatsapp', 'email', 'telegram', 'visit', 'other')),
    note            TEXT,
    next_contact_on TEXT,                      -- YYYY-MM-DD, когда снова связаться
    created_at      TEXT NOT NULL
);
CREATE INDEX idx_lead_contacts_lead ON lead_contacts(lead_id, id);

ALTER TABLE leads ADD COLUMN last_contact_at TEXT;
ALTER TABLE leads ADD COLUMN next_contact_on TEXT;
