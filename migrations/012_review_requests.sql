-- Просьба об отзыве: кого, когда, кто и как попросил (WhatsApp или вручную «уже попросили»).
CREATE TABLE review_requests (
    id          INTEGER PRIMARY KEY,
    lead_id     INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    channel     TEXT NOT NULL CHECK (channel IN ('whatsapp', 'other')),
    user_id     INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_review_requests_lead ON review_requests(lead_id, id);
