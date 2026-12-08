-- Пожелание клиента: не только дата, а период дат и окно по времени
-- preferred_date остаётся датой «с»; все поля необязательные
ALTER TABLE leads ADD COLUMN preferred_date_to TEXT;     -- YYYY-MM-DD, «по» (NULL = один день)
ALTER TABLE leads ADD COLUMN preferred_time_from TEXT;   -- HH:MM, «с»
ALTER TABLE leads ADD COLUMN preferred_time_to TEXT;     -- HH:MM, «до»
