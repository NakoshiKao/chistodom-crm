-- Защита входа: неудачные попытки (для блокировки на 15 минут) и вход в два шага (TOTP)
CREATE TABLE login_failures (
    id         INTEGER PRIMARY KEY,
    email      TEXT NOT NULL COLLATE NOCASE,  -- как ввели, даже если такого пользователя нет
    ip         TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_login_failures_email ON login_failures(email, created_at);
CREATE INDEX idx_login_failures_ip    ON login_failures(ip, created_at);

ALTER TABLE users ADD COLUMN totp_secret TEXT;        -- NULL = вход в два шага выключен
ALTER TABLE users ADD COLUMN totp_last_step INTEGER;  -- последний принятый код нельзя ввести повторно
