-- Письма клиентам: очередь (как outbox для Telegram) и язык писем клиента.
ALTER TABLE clients ADD COLUMN lang TEXT;               -- 'de' / 'ru'; пусто — по-немецки

CREATE TABLE email_outbox (
    id           INTEGER PRIMARY KEY,
    lead_id      INTEGER REFERENCES leads(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL CHECK (kind IN ('confirm', 'reminder', 'invoice', 'test')),
    ref          TEXT NOT NULL DEFAULT '',             -- confirm/reminder: время выезда; invoice: номер счёта
    to_addr      TEXT NOT NULL,
    subject      TEXT NOT NULL,
    body         TEXT NOT NULL,
    attachments  TEXT NOT NULL DEFAULT '[]',           -- [{"name", "mime", "text"} | {"name", "mime", "path"}]
    created_at   TEXT NOT NULL,
    created_by   INTEGER,
    next_try_at  TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    sent_at      TEXT,
    failed_at    TEXT,
    last_error   TEXT
);
-- одно подтверждение и одно напоминание на одно и то же время выезда
CREATE UNIQUE INDEX idx_email_once ON email_outbox(lead_id, kind, ref) WHERE kind IN ('confirm', 'reminder');
CREATE INDEX idx_email_queue ON email_outbox(sent_at, failed_at, next_try_at);
CREATE INDEX idx_email_lead ON email_outbox(lead_id, id);
