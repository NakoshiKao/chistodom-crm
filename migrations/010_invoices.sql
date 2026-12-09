-- Rechnungen. Nummer сквозная по году: 2026-0001, 2026-0002 … (Storno тоже получает свой номер).
-- Выставленный счёт не меняется: всё, что в нём напечатано, лежит в data (JSON-снимок),
-- PDF сохраняется файлом. Удалить или переписать нельзя — это проверяет сама база (триггеры).
-- Единственное допустимое изменение — один раз отметить, каким Storno счёт отменён.
CREATE TABLE invoices (
    id            INTEGER PRIMARY KEY,
    number        TEXT NOT NULL UNIQUE,
    year          INTEGER NOT NULL,
    seq           INTEGER NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('invoice', 'storno')),
    lead_id       INTEGER NOT NULL REFERENCES leads(id),
    cancels_id    INTEGER REFERENCES invoices(id),          -- у Storno: какой счёт отменяет
    cancelled_by  INTEGER REFERENCES invoices(id),          -- у счёта: каким Storno отменён
    issued_at     TEXT NOT NULL,
    issued_by     INTEGER REFERENCES users(id),
    total_cents   INTEGER NOT NULL,                         -- у Storno — отрицательная
    data          TEXT NOT NULL,
    pdf_path      TEXT NOT NULL,
    UNIQUE (year, seq)
);
CREATE INDEX idx_invoices_lead ON invoices(lead_id, id);

CREATE TRIGGER invoices_no_delete BEFORE DELETE ON invoices
BEGIN
    SELECT RAISE(ABORT, 'invoices are immutable');
END;

CREATE TRIGGER invoices_no_update BEFORE UPDATE ON invoices
WHEN NOT (OLD.cancelled_by IS NULL AND NEW.cancelled_by IS NOT NULL
          AND NEW.number = OLD.number AND NEW.year = OLD.year AND NEW.seq = OLD.seq AND NEW.kind = OLD.kind
          AND NEW.lead_id = OLD.lead_id AND NEW.cancels_id IS OLD.cancels_id AND NEW.issued_at = OLD.issued_at
          AND NEW.issued_by IS OLD.issued_by AND NEW.total_cents = OLD.total_cents AND NEW.data = OLD.data
          AND NEW.pdf_path = OLD.pdf_path)
BEGIN
    SELECT RAISE(ABORT, 'invoices are immutable');
END;
