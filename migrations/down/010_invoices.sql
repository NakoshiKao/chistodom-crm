-- Откат 010: таблица счетов убирается (перед откатом делается резервная копия;
-- PDF-файлы счетов остаются в папке invoices)
DROP TRIGGER IF EXISTS invoices_no_update;
DROP TRIGGER IF EXISTS invoices_no_delete;
DROP TABLE invoices;
