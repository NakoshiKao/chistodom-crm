-- Несколько кнопок в одном сообщении (например «Маршрут» и «Открыть»): JSON reply_markup Telegram
ALTER TABLE outbox ADD COLUMN reply_markup TEXT;
