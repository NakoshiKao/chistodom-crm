-- Откат 007: журнал контактов убирается целиком (перед откатом делается резервная копия)
ALTER TABLE leads DROP COLUMN next_contact_on;
ALTER TABLE leads DROP COLUMN last_contact_at;
DROP TABLE lead_contacts;
