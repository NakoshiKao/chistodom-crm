-- Откат 005: вход снова только по паролю (перед откатом делается резервная копия)
ALTER TABLE users DROP COLUMN totp_last_step;
ALTER TABLE users DROP COLUMN totp_secret;
DROP TABLE login_failures;
