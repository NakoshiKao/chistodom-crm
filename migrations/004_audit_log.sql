-- Журнал изменений: кто и когда менял сумму, скидку, оплату, адрес, мастера, время выезда,
-- данные клиента. Значения хранятся как в базе (центы, id, UTC), на экране переводятся в текст.
CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY,
    lead_id    INTEGER REFERENCES leads(id) ON DELETE CASCADE,
    client_id  INTEGER REFERENCES clients(id) ON DELETE CASCADE,
    user_id    INTEGER REFERENCES users(id),     -- NULL = система
    field      TEXT NOT NULL,
    old_value  TEXT,
    new_value  TEXT,
    changed_at TEXT NOT NULL,
    CHECK ((lead_id IS NULL) != (client_id IS NULL))
);
CREATE INDEX idx_audit_lead   ON audit_log(lead_id);
CREATE INDEX idx_audit_client ON audit_log(client_id);
