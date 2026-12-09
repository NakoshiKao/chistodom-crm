"""Демо-данные: вымышленные сотрудники, услуги, клиенты и заявки за последние недели.

    python scripts/seed_demo.py --reset            # новая база с демо-данными
    python scripts/seed_demo.py --bulk 10000       # добавить 10 000 старых заявок (проверка скорости)

Пароль всех демо-пользователей берётся из переменной CHISTODOM_DEMO_PASSWORD (локально её
подставляет scripts/run_local.ps1 из хранилища паролей). Все люди и телефоны выдуманы.
"""
import argparse
import os
import random
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth import create_user  # noqa: E402
from app.config import load_config  # noqa: E402
from app.db import connect, migrate  # noqa: E402
from app.domain import money  # noqa: E402
from app.domain.schedule import conflicts, default_duration  # noqa: E402
from app.domain.workhours import WorkHours  # noqa: E402
from app.timeutil import TZ, UTC, to_db, today_local  # noqa: E402

USERS = [
    ("Katrin Becker", "katrin@chistodom.test", "admin", "de"),
    ("Jonas Wagner", "jonas@chistodom.test", "manager", "de"),
    ("Lea Schmidt", "lea@chistodom.test", "manager", "de"),
    ("Dmitri Volkov", "dmitri@chistodom.test", "master", "ru"),
    ("Mehmet Yilmaz", "mehmet@chistodom.test", "master", "de"),
    ("Tobias Klein", "tobias@chistodom.test", "master", "de"),
    ("Sven Hoffmann", "sven@chistodom.test", "master", "de"),
]
SERVICES = [  # название, цена в центах, единица, минут на единицу
    ("Sofa – pro Sitzplatz", 3500, "seat", 25),
    ("Ecksofa / Wohnlandschaft – pro Sitzplatz", 3200, "seat", 25),
    ("Sessel", 4500, "piece", 30),
    ("Polsterstuhl", 1500, "piece", 10),
    ("Matratze Einzelbett", 5900, "piece", 40),
    ("Matratze Doppelbett", 8900, "piece", 60),
    ("Teppich – Tiefenreinigung vor Ort (m²)", 1200, "m2", 4),
    ("Hochflorteppich (m²)", 1600, "m2", 5),
    ("Fleckenbehandlung (Zusatz)", 2000, "piece", 15),
]
FIRST = ["Anna", "Lukas", "Mia", "Leon", "Emma", "Paul", "Sophie", "Felix", "Laura", "Jan", "Marie", "Tim", "Julia",
         "Nico", "Hannah", "David", "Lena", "Max", "Sarah", "Tom", "Olga", "Sergej", "Ayşe", "Murat", "Natalia",
         "Piotr", "Elif", "Ahmed", "Katarzyna", "Ivan"]
LAST = ["Müller", "Schmidt", "Schneider", "Fischer", "Weber", "Meyer", "Wagner", "Becker", "Schulz", "Hoffmann",
        "Koch", "Richter", "Klein", "Wolf", "Neumann", "Schwarz", "Braun", "Zimmermann", "Krüger", "Hartmann",
        "Lange", "Werner", "Kaya", "Öztürk", "Nowak", "Kowalski", "Ivanova", "Petrov", "Smirnova", "Popescu"]
STREETS = ["Schwachhauser Heerstraße", "Parkallee", "Hamburger Straße", "Osterdeich", "Waller Heerstraße",
           "Kirchhuchtinger Landstraße", "Hollerallee", "Bismarckstraße", "Lüneburger Straße", "Wachmannstraße",
           "Delmestraße", "Gröpelinger Heerstraße", "Vor dem Steintor", "Am Wall", "Kurfürstenallee", "Horner Straße"]
PLZ = ["28195", "28199", "28201", "28203", "28205", "28207", "28209", "28211", "28213", "28215", "28217",
       "28219", "28237", "28239", "28259", "28277", "28279", "28307", "28325", "28355", "28359"]
SOURCES = [("website", 40), ("phone", 25), ("whatsapp", 15), ("telegram", 10), ("referral", 10)]
REJECTS = [("preset:too_expensive", 35), ("preset:no_need", 15), ("preset:unreachable", 20), ("preset:date", 15),
           ("preset:area", 5), ("preset:competitor", 10)]
COMMENTS = ["", "", "", "Hund im Haushalt", "Rotweinfleck auf dem Sofa", "Bitte vorher anrufen",
            "Teppich ca. 3×4 m", "Katzenhaare", "Parkplatz im Hof", "Nur vormittags möglich", "Kinderflecken"]
WH = WorkHours.from_settings("1,2,3,4,5,6", "08:00", "20:00")


def pick(weighted):
    items, weights = zip(*weighted, strict=True)
    return random.choices(items, weights)[0]


def rand_phone(used):
    while True:
        p = "+49" + random.choice(["151", "152", "160", "162", "170", "171", "172", "176", "177", "178"]) + \
            "".join(random.choice("0123456789") for _ in range(8))
        if p not in used:
            used.add(p)
            return p


def rand_lines(services):
    kind = random.random()
    s = {t: (i, p, u, d) for i, t, p, u, d in services}
    lines = []
    if kind < .45:
        lines.append((s["Sofa – pro Sitzplatz"], random.choice([2, 3, 3, 4])))
    elif kind < .6:
        lines.append((s["Ecksofa / Wohnlandschaft – pro Sitzplatz"], random.choice([4, 5, 6])))
    elif kind < .8:
        lines.append((s[random.choice(["Teppich – Tiefenreinigung vor Ort (m²)", "Hochflorteppich (m²)"])],
                      random.choice([6, 8, 9, 12, 15, 20, 7.5])))
    else:
        lines.append((s[random.choice(["Matratze Einzelbett", "Matratze Doppelbett"])], random.choice([1, 1, 2])))
    if random.random() < .25:
        lines.append((s["Sessel"], random.choice([1, 2])))
    if random.random() < .15:
        lines.append((s["Fleckenbehandlung (Zusatz)"], 1))
    return lines


def free_slot(busy, master, day, duration, buffer_min=30):
    """Случайное свободное время у мастера в этот день (8:00–18:00), шаг 30 минут."""
    starts = [datetime.combine(day, time(h, m), tzinfo=TZ).astimezone(UTC)
              for h in range(8, 18) for m in (0, 30)]
    random.shuffle(starts)
    for st in starts:
        if (st + timedelta(minutes=duration)).astimezone(TZ).hour >= 20:
            continue
        if not any(conflicts(st, duration, b, d, buffer_min) for b, d in busy.setdefault(master, [])):
            busy[master].append((st, duration))
            return st
    return None


def created_time(day):
    """Время поступления заявки: в основном днём, иногда вечером и ночью (форма на сайте)."""
    if random.random() < .18:
        h = random.choice([20, 21, 22, 23, 6, 7])
    else:
        h = random.randint(8, 19)
    return datetime.combine(day, time(h, random.randint(0, 59)), tzinfo=TZ).astimezone(UTC)


def seed(conn, n_leads: int, password: str):
    random.seed(20261201)
    user_ids = {}
    for name, email, role, lang in USERS:
        user_ids[email] = create_user(conn, name, email, password, role, lang)
    masters = [user_ids[e] for _, e, r, _ in USERS if r == "master"]
    managers = [user_ids[e] for _, e, r, _ in USERS if r in ("manager", "admin")]
    for i, (title, price, unit, dur) in enumerate(SERVICES):
        conn.execute("INSERT INTO services(title, price_cents, unit, duration_min, sort) VALUES (?, ?, ?, ?, ?)",
                     (title, price, unit, dur, i * 10))
    services = conn.execute("SELECT id, title, price_cents, unit, duration_min FROM services").fetchall()
    svc_by_id = {r[0]: r for r in services}

    today = today_local()
    now = datetime.now(UTC)
    used_phones: set[str] = set()
    clients: list[int] = []
    busy: dict = {}
    conn.execute("BEGIN")
    days_back = 75
    for _ in range(n_leads):
        # заявки равномерно по дням, свежие — чуть чаще
        age = int(abs(random.triangular(0, days_back, 0)))
        day = today - timedelta(days=age)
        created = created_time(day)
        if created > now:
            created = now - timedelta(minutes=random.randint(5, 600))
        if clients and random.random() < .12:
            cid = random.choice(clients)
            c = conn.execute("SELECT address, postal_code FROM clients WHERE id = ?", (cid,)).fetchone()
            address, plz = c[0], c[1]
        else:
            name = f"{random.choice(FIRST)} {random.choice(LAST)}"
            address = f"{random.choice(STREETS)} {random.randint(1, 180)}"
            plz = random.choice(PLZ)
            cid = conn.execute(
                "INSERT INTO clients(name, name_search, phone, email, address, postal_code, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, name.casefold(), rand_phone(used_phones),
                 None if random.random() < .6 else f"{name.split()[0].lower()}.{random.randint(10, 99)}@example.de",
                 address, plz, to_db(created))).lastrowid
            clients.append(cid)
        source = pick(SOURCES)
        lines = rand_lines(services)
        discount = random.choice([0] * 8 + [5, 10])
        total = money.calc_total([(q, svc_by_id[s[0]][2]) for s, q in lines], discount)["total"]
        duration = default_duration([(q, svc_by_id[s[0]][4]) for s, q in lines], minimum=60)

        # Какой статус у заявки сейчас — зависит от её возраста
        r = random.random()
        if age >= 10:
            status = "paid" if r < .64 else "rejected" if r < .99 else "done"
        elif age >= 3:
            status = "paid" if r < .35 else "rejected" if r < .55 else "done" if r < .7 else "scheduled" if r < .9 else "contacted"
        elif age >= 1:
            status = "scheduled" if r < .45 else "contacted" if r < .7 else "rejected" if r < .8 else "new" if r < .9 else "done"
        else:
            status = "new" if r < .55 else "contacted" if r < .8 else "scheduled"

        lead = {"client_id": cid, "source": source, "status": status, "discount_pct": discount, "total_cents": total,
                "address": address, "postal_code": plz, "comment": random.choice(COMMENTS) or None,
                "created_at": to_db(created), "updated_at": to_db(created)}
        hist = [(None, "new", created, None)]
        manager = random.choice(managers)
        flow = ["new", "contacted", "scheduled", "done", "paid"]

        if status != "new":
            contact = WH.add_minutes(created, random.choice([2, 4, 6, 8, 10, 12, 14, 18, 25, 40]))
            contact = min(contact, now)
            lead["first_contact_at"] = to_db(contact)
            hist.append(("new", "contacted", contact, manager))
        target_idx = flow.index(status) if status in flow else random.choice([1, 1, 2])
        if target_idx >= 2 or (status == "rejected" and random.random() < .2):
            job_day = day + timedelta(days=random.randint(1, 6)) if age >= 1 else today + timedelta(days=random.randint(1, 5))
            if status == "scheduled":
                job_day = today + timedelta(days=random.randint(0, 6))
            while job_day.isoweekday() == 7:
                job_day += timedelta(days=1)
            master = random.choice(masters)
            start = free_slot(busy, master, job_day, duration)
            if start is None:
                status = lead["status"] = "rejected" if age >= 3 else "contacted"
            else:
                lead.update(master_id=master, scheduled_at=to_db(start), duration_min=duration)
                assigned = min(datetime.fromisoformat(lead["first_contact_at"].replace(" ", "T") + "+00:00")
                               + timedelta(minutes=random.randint(1, 30)), now)
                hist.append(("contacted", "scheduled", assigned, manager))
                if status in ("done", "paid") and start + timedelta(minutes=duration) < now:
                    done_at = start + timedelta(minutes=duration + random.randint(0, 20))
                    paid = total + random.choice([0, 0, 0, 0, 500, -500, 1000])
                    lead.update(paid_cents=max(paid, 0), paid_method=random.choice(["cash", "card", "card", "transfer"]),
                                completed_at=to_db(done_at))
                    hist.append(("scheduled", "done", done_at, master))
                    if status == "paid":
                        paid_at = min(done_at + timedelta(hours=random.choice([0, 1, 3, 20])), now)
                        lead["paid_at"] = to_db(paid_at)
                        hist.append(("done", "paid", paid_at, manager))
                elif status in ("done", "paid"):
                    status = lead["status"] = "scheduled"
        if status == "rejected":
            last = hist[-1]
            rej_at = min(last[2] + timedelta(minutes=random.randint(5, 600)), now)
            reason = pick(REJECTS)
            lead.update(rejected_at=to_db(rej_at), reject_reason=reason)
            if lead.get("scheduled_at"):
                lead["master_id"] = lead.get("master_id")
            hist.append((last[1], "rejected", rej_at, manager))
        if status == "new" and (now - created) > timedelta(hours=1) and WH.add_minutes(created, 15) < now:
            lead["reminder_sent_at"] = to_db(WH.add_minutes(created, 15))

        cols = ", ".join(lead)
        lid = conn.execute(f"INSERT INTO leads({cols}) VALUES ({', '.join('?' * len(lead))})",
                           tuple(lead.values())).lastrowid
        for (sid, *_), q in lines:
            conn.execute("INSERT INTO lead_services(lead_id, service_id, quantity, price_cents) VALUES (?, ?, ?, ?)",
                         (lid, sid, q, svc_by_id[sid][2]))
        for frm, to, at, uid in hist:
            conn.execute("INSERT INTO status_history(lead_id, user_id, from_status, to_status, comment, changed_at) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (lid, uid if frm else (None if source == "website" else manager), frm, to,
                          lead.get("reject_reason") if to == "rejected" else None, to_db(at)))
    conn.execute("COMMIT")


def bulk(conn, n: int):
    """Много старых закрытых заявок (1–3 года назад) — для проверки скорости страниц."""
    random.seed(7)
    masters = [r[0] for r in conn.execute("SELECT id FROM users WHERE role = 'master'")]
    services = conn.execute("SELECT id, price_cents FROM services").fetchall()
    if not masters or not services:
        raise SystemExit("Сначала создайте демо-данные (--reset)")
    now = datetime.now(UTC)
    used = {r[0] for r in conn.execute("SELECT phone FROM clients WHERE phone IS NOT NULL")}
    conn.execute("BEGIN")
    for _ in range(n):
        created = now - timedelta(days=random.randint(400, 1100), minutes=random.randint(0, 1440))
        name = f"{random.choice(FIRST)} {random.choice(LAST)}"
        cid = conn.execute("INSERT INTO clients(name, name_search, phone, postal_code, created_at) VALUES (?, ?, ?, ?, ?)",
                           (name, name.casefold(), rand_phone(used), random.choice(PLZ), to_db(created))).lastrowid
        sid, price = random.choice(services)
        qty = random.choice([1, 2, 3, 4])
        total = price * qty
        paid = random.random() < .7
        start = created + timedelta(days=2)
        conn.execute(
            "INSERT INTO leads(client_id, source, status, master_id, scheduled_at, duration_min, total_cents, paid_cents, "
            "paid_method, paid_at, reject_reason, rejected_at, created_at, updated_at, first_contact_at, completed_at) "
            "VALUES (?, ?, ?, ?, ?, 90, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, pick(SOURCES), "paid" if paid else "rejected", random.choice(masters) if paid else None,
             to_db(start) if paid else None, total, total if paid else None, "cash" if paid else None,
             to_db(start + timedelta(hours=2)) if paid else None, None if paid else pick(REJECTS),
             None if paid else to_db(created + timedelta(hours=3)), to_db(created), to_db(created),
             to_db(created + timedelta(minutes=10)), to_db(start + timedelta(hours=2)) if paid else None))
        lid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO lead_services(lead_id, service_id, quantity, price_cents) VALUES (?, ?, ?, ?)",
                     (lid, sid, qty, price))
        conn.execute("INSERT INTO status_history(lead_id, from_status, to_status, changed_at) VALUES (?, NULL, 'new', ?)",
                     (lid, to_db(created)))
    conn.execute("COMMIT")


def fill_status_changed(conn):
    """Демо-заявки пишутся в базу напрямую: время смены статуса берём из истории, как в миграции 006."""
    conn.execute(
        "UPDATE leads SET status_changed_at = COALESCE("
        "(SELECT MAX(h.changed_at) FROM status_history h WHERE h.lead_id = leads.id AND h.to_status = leads.status), "
        "CASE status WHEN 'paid' THEN paid_at WHEN 'rejected' THEN rejected_at WHEN 'done' THEN completed_at "
        "WHEN 'contacted' THEN first_contact_at END, created_at) WHERE status_changed_at IS NULL")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="старую базу переименовать и создать новую")
    parser.add_argument("--leads", type=int, default=600)
    parser.add_argument("--bulk", type=int, default=0)
    args = parser.parse_args()
    cfg = load_config()
    db_path = cfg["DATABASE"]
    if args.reset and db_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.rename(p.with_name(p.name + f".old-{stamp}"))
        print(f"Старая база переименована (*.old-{stamp})")
    migrate(db_path)
    conn = connect(db_path)
    try:
        if args.reset:
            password = os.environ.get("CHISTODOM_DEMO_PASSWORD", "")
            if len(password) < 8:
                raise SystemExit("Нет CHISTODOM_DEMO_PASSWORD (минимум 8 символов). Запускайте через scripts/run_local.ps1 -Seed")
            seed(conn, args.leads, password)
            print(f"Демо-данные: {len(USERS)} пользователей, {len(SERVICES)} услуг, {args.leads} заявок")
        if args.bulk:
            bulk(conn, args.bulk)
            print(f"Добавлено старых заявок: {args.bulk}")
        if args.reset or args.bulk:
            fill_status_changed(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
