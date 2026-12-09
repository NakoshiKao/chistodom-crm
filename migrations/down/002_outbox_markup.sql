-- Откат 002: кнопки сообщений снова только одна (button_text/button_url)
ALTER TABLE outbox DROP COLUMN reply_markup;
