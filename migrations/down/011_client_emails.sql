-- Откат 011: очередь писем и язык клиента убираются (перед откатом делается резервная копия)
DROP INDEX IF EXISTS idx_email_lead;
DROP INDEX IF EXISTS idx_email_queue;
DROP INDEX IF EXISTS idx_email_once;
DROP TABLE email_outbox;
ALTER TABLE clients DROP COLUMN lang;
