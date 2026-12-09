-- Фото мастера «до» и «после» по заявке. Файлы лежат в UPLOAD_DIR (как фото из формы),
-- здесь — путь и кто загрузил. Ошибочно загруженное не удаляется, а скрывается (removed_at).
CREATE TABLE lead_photos (
    id          INTEGER PRIMARY KEY,
    lead_id     INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL CHECK (kind IN ('before', 'after')),
    path        TEXT NOT NULL,
    user_id     INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL,
    removed_at  TEXT,
    removed_by  INTEGER REFERENCES users(id)
);
CREATE INDEX idx_lead_photos_lead ON lead_photos(lead_id, kind, id);
