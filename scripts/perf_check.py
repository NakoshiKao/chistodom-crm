"""Проверка скорости страниц на текущей базе (требование ТЗ: < 1 с при 10 000 заявок).

    python scripts/perf_check.py
Входит во все роли без пароля (сессия подставляется напрямую) и замеряет время ответа.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app          # noqa: E402
from app.db import connect          # noqa: E402

LIMIT = 1.0


def main():
    app = create_app()
    conn = connect(app.config["DATABASE"])
    n_leads = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    users = {r["role"]: r for r in conn.execute("SELECT * FROM users WHERE is_active = 1 ORDER BY id")}
    lead_id = conn.execute("SELECT id FROM leads ORDER BY id DESC LIMIT 1").fetchone()[0]
    client_id = conn.execute("SELECT client_id FROM leads WHERE id = ?", (lead_id,)).fetchone()[0]
    master_lead = conn.execute("SELECT id FROM leads WHERE master_id = ? AND status = 'scheduled' LIMIT 1",
                               (users["master"]["id"],)).fetchone()
    conn.close()
    from app.auth import password_version
    pages = {
        "admin": ["/dashboard", "/dashboard?p=year", "/dashboard?from=2023-01-01&to=2026-12-31",
                  "/dashboard/export.csv?p=30d", "/users", "/services", "/settings"],
        "manager": ["/leads/board", "/leads", "/leads?page=200", "/leads?q=müller", "/leads?q=0176",
                    "/leads?status=paid&source=website", f"/leads/{lead_id}", "/leads/new", "/clients",
                    "/clients?q=schmidt", f"/clients/{client_id}", "/schedule", "/schedule?view=week"],
        "master": ["/my"] + ([f"/my/lead/{master_lead[0]}"] if master_lead else []),
        None: ["/anfrage", "/login"],
    }
    print(f"Заявок в базе: {n_leads}")
    worst = 0.0
    failed = []
    for role, urls in pages.items():
        client = app.test_client()
        if role:
            u = users[role]
            with client.session_transaction() as s:
                s.update(uid=u["id"], seen=int(time.time()), pwv=password_version(u["password_hash"]), lang="de")
        for url in urls:
            client.get(url)                       # прогрев
            t0 = time.perf_counter()
            resp = client.get(url)
            dt = time.perf_counter() - t0
            worst = max(worst, dt)
            mark = "OK " if dt < LIMIT and resp.status_code == 200 else "!! "
            if mark.startswith("!!"):
                failed.append(url)
            print(f"{mark}{dt * 1000:7.0f} мс  {resp.status_code}  {role or 'public':8} {url}")
    print(f"Самая медленная: {worst * 1000:.0f} мс")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
