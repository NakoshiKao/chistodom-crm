"""Просьба об отзыве после оплаты: готовый текст для WhatsApp со ссылкой из Настроек и журнал, кого уже просили."""
from app import settings_store as S
from app.domain.people import wa_url
from app.timeutil import now_db

ASKABLE = ("done", "paid")
LIST_DAYS = 60          # в списке «Попросить отзыв» — оплаченные за последние N дней


class ReviewError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def text_for(conn, name: str, lang: str) -> str:
    lang = lang if lang in ("de", "ru") else "de"
    template = S.get(conn, f"review_text_{lang}")
    first = (name or "").split()[0] if name else ""
    return template.replace("{name}", first).replace("{link}", S.get(conn, "review_url").strip())


def _lead(conn, lead_id):
    return conn.execute("SELECT l.id, l.status, l.client_id, c.name, c.phone, c.lang, c.anonymized_at FROM leads l "
                        "JOIN clients c ON c.id = l.client_id WHERE l.id = ?", (lead_id,)).fetchone()


def whatsapp_link(conn, lead_id: int) -> str:
    lead = _lead(conn, lead_id)
    if lead is None:
        return ""
    return wa_url(lead["phone"], text_for(conn, lead["name"], lead["lang"]))


def record(conn, lead_id: int, channel: str, user_id) -> str:
    """Отмечает просьбу. Для WhatsApp возвращает ссылку wa.me с готовым текстом."""
    lead = _lead(conn, lead_id)
    if lead is None:
        raise ReviewError("not_found")
    if lead["anonymized_at"]:
        raise ReviewError("anonymized")
    if lead["status"] not in ASKABLE:
        raise ReviewError("not_done")
    if channel not in ("whatsapp", "other"):
        raise ReviewError("bad_channel")
    link = ""
    if channel == "whatsapp":
        if not S.get(conn, "review_url").strip():
            raise ReviewError("no_link")
        link = whatsapp_link(conn, lead_id)
        if not link:
            raise ReviewError("no_phone")
    conn.execute("INSERT INTO review_requests(lead_id, channel, user_id, created_at) VALUES (?, ?, ?, ?)",
                 (lead_id, channel, user_id, now_db()))
    return link


def for_lead(conn, lead_id: int):
    return conn.execute("SELECT r.*, u.name AS user_name FROM review_requests r LEFT JOIN users u ON u.id = r.user_id "
                        "WHERE r.lead_id = ? ORDER BY r.id DESC", (lead_id,)).fetchall()


def last_for_client(conn, client_id: int):
    """Последняя просьба этому клиенту по любой заявке — чтобы не просить дважды."""
    return conn.execute("SELECT r.*, u.name AS user_name FROM review_requests r JOIN leads l ON l.id = r.lead_id "
                        "LEFT JOIN users u ON u.id = r.user_id WHERE l.client_id = ? ORDER BY r.id DESC LIMIT 1",
                        (client_id,)).fetchone()


def to_ask(conn, since_utc: str, limit: int = 200):
    """Оплаченные недавно, а клиента ещё ни разу не просили об отзыве."""
    return conn.execute(
        "SELECT l.id, l.paid_at, l.paid_cents, l.client_id, c.name, c.phone, c.lang FROM leads l "
        "JOIN clients c ON c.id = l.client_id WHERE l.status = 'paid' AND l.paid_at >= ? AND c.anonymized_at IS NULL "
        "AND l.id = (SELECT MAX(l3.id) FROM leads l3 WHERE l3.client_id = l.client_id AND l3.status = 'paid') "
        "AND NOT EXISTS (SELECT 1 FROM review_requests r JOIN leads l2 ON l2.id = r.lead_id "
        "                WHERE l2.client_id = l.client_id) "
        "ORDER BY l.paid_at DESC LIMIT ?", (since_utc, limit)).fetchall()
