-- Начальная схема CRM «ЧистоДом».
-- Время хранится в UTC в формате 'YYYY-MM-DD HH:MM:SS'. Деньги — в центах.

CREATE TABLE users (
    id               INTEGER PRIMARY KEY,
    name             TEXT    NOT NULL,
    email            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash    TEXT    NOT NULL,
    role             TEXT    NOT NULL CHECK (role IN ('admin', 'manager', 'master')),
    telegram_chat_id TEXT,
    is_active        INTEGER NOT NULL DEFAULT 1,
    lang             TEXT    NOT NULL DEFAULT 'de' CHECK (lang IN ('de', 'ru')),
    created_at       TEXT    NOT NULL
);

CREATE TABLE clients (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    name_search   TEXT NOT NULL DEFAULT '',      -- имя в нижнем регистре для поиска (умлауты, кириллица)
    phone         TEXT UNIQUE,                   -- E.164, NULL после обезличивания
    email         TEXT,
    address       TEXT,
    postal_code   TEXT,
    notes         TEXT,
    created_at    TEXT NOT NULL,
    anonymized_at TEXT
);
CREATE INDEX idx_clients_name_search ON clients(name_search);

CREATE TABLE services (
    id           INTEGER PRIMARY KEY,
    title        TEXT    NOT NULL,
    price_cents  INTEGER NOT NULL CHECK (price_cents >= 0),
    unit         TEXT    NOT NULL CHECK (unit IN ('seat', 'm2', 'piece')),
    duration_min INTEGER NOT NULL CHECK (duration_min >= 0),   -- на одну единицу
    is_active    INTEGER NOT NULL DEFAULT 1,
    sort         INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE leads (
    id               INTEGER PRIMARY KEY,
    client_id        INTEGER NOT NULL REFERENCES clients(id),
    source           TEXT    NOT NULL CHECK (source IN ('website', 'phone', 'whatsapp', 'telegram', 'referral')),
    status           TEXT    NOT NULL DEFAULT 'new'
                     CHECK (status IN ('new', 'contacted', 'scheduled', 'done', 'paid', 'rejected')),
    master_id        INTEGER REFERENCES users(id),
    scheduled_at     TEXT,
    duration_min     INTEGER,
    discount_pct     INTEGER NOT NULL DEFAULT 0 CHECK (discount_pct BETWEEN 0 AND 100),
    total_cents      INTEGER NOT NULL DEFAULT 0,   -- сумма по услугам со скидкой
    paid_cents       INTEGER,                      -- фактическая сумма (вводит мастер)
    paid_method      TEXT CHECK (paid_method IN ('cash', 'card', 'transfer')),
    reject_reason    TEXT,
    comment          TEXT,                         -- комментарий клиента / менеджера
    master_comment   TEXT,
    address          TEXT,                         -- адрес выезда
    postal_code      TEXT,                         -- индекс или район
    preferred_date   TEXT,                         -- желаемая дата клиента, YYYY-MM-DD
    photos           TEXT    NOT NULL DEFAULT '[]',-- JSON-список путей
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL,
    first_contact_at TEXT,
    completed_at     TEXT,
    paid_at          TEXT,
    rejected_at      TEXT,
    reminder_sent_at TEXT
);
CREATE INDEX idx_leads_status       ON leads(status);
CREATE INDEX idx_leads_created      ON leads(created_at);
CREATE INDEX idx_leads_client       ON leads(client_id);
CREATE INDEX idx_leads_master_sched ON leads(master_id, scheduled_at);
CREATE INDEX idx_leads_sched        ON leads(scheduled_at);
CREATE INDEX idx_leads_paid         ON leads(paid_at);

CREATE TABLE lead_services (
    id          INTEGER PRIMARY KEY,
    lead_id     INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    service_id  INTEGER NOT NULL REFERENCES services(id),
    quantity    REAL    NOT NULL CHECK (quantity > 0),
    price_cents INTEGER NOT NULL                 -- цена за единицу на момент заказа
);
CREATE INDEX idx_lead_services_lead ON lead_services(lead_id);

CREATE TABLE status_history (
    id          INTEGER PRIMARY KEY,
    lead_id     INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    user_id     INTEGER REFERENCES users(id),    -- NULL = система (форма на сайте)
    from_status TEXT,
    to_status   TEXT NOT NULL,
    comment     TEXT,
    changed_at  TEXT NOT NULL
);
CREATE INDEX idx_history_lead ON status_history(lead_id);

-- Служебные таблицы

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE form_hits (
    id         INTEGER PRIMARY KEY,
    ip         TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_form_hits_ip ON form_hits(ip, created_at);

CREATE TABLE tg_link_codes (
    code       TEXT PRIMARY KEY,
    purpose    TEXT NOT NULL CHECK (purpose IN ('user', 'group')),
    user_id    INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    used_at    TEXT
);

-- Очередь сообщений в Telegram: веб-часть кладёт, worker отправляет
CREATE TABLE outbox (
    id          INTEGER PRIMARY KEY,
    target      TEXT NOT NULL,          -- 'group' или 'user:<id>'
    text        TEXT NOT NULL,          -- HTML для Telegram
    button_text TEXT,
    button_url  TEXT,
    created_at  TEXT NOT NULL,
    sent_at     TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT
);
CREATE INDEX idx_outbox_pending ON outbox(sent_at);
