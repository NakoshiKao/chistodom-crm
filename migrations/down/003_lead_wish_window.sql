-- Откат 003: пожелание клиента снова только одна дата (preferred_date)
ALTER TABLE leads DROP COLUMN preferred_time_to;
ALTER TABLE leads DROP COLUMN preferred_time_from;
ALTER TABLE leads DROP COLUMN preferred_date_to;
