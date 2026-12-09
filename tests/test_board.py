"""Доска: точное количество и сумма в колонках, период для Bezahlt / Absage, сворачивание колонок."""
import re

from tests.conftest import make_lead


def set_status(db, lid, status, days_ago=0, paid=None):
    when = f"datetime('now', '-{days_ago} days')"
    extra = {"paid": f", paid_at = {when}", "rejected": f", rejected_at = {when}, reject_reason = 'preset:no_need'",
             "done": f", completed_at = {when}"}.get(status, "")
    db.execute(f"UPDATE leads SET status = ?, paid_cents = ?, paid_method = CASE WHEN ? IS NULL THEN NULL ELSE 'cash' END "
               f"{extra} WHERE id = ?", (status, paid, paid, lid))


def header(html, status):
    m = re.search(rf'<section class="col" data-status="{status}">.*?</header>', html, re.S)
    head = m.group(0)
    count = int(re.search(r'data-count="(\d+)"', head).group(1))
    cents = int(re.search(r'data-sum="(-?\d+)"', head).group(1))
    return count, cents, head


def test_exact_count_and_sum_per_column(app, db, manager):
    a = make_lead(app, db, phone="+491701000001", services=[(app.svc["sofa"], 2)])        # 70,00
    b = make_lead(app, db, phone="+491701000002", services=[(app.svc["mattress"], 1)])    # 59,00
    c = make_lead(app, db, phone="+491701000003", services=[(app.svc["sofa"], 1)])        # 35,00
    set_status(db, c, "done", paid=4000)                                                  # фактически 40,00
    html = manager.get("/leads/board").get_data(as_text=True)
    n, cents, head = header(html, "new")
    assert (n, cents) == (2, 12900) and "129,00\xa0€" in head
    assert header(html, "done")[:2] == (1, 4000)
    assert header(html, "scheduled")[:2] == (0, 0)
    assert a and b


def test_closed_columns_default_7_days_and_switch(app, db, manager):
    fresh = make_lead(app, db, phone="+491702000001")
    old = make_lead(app, db, phone="+491702000002")
    ancient = make_lead(app, db, phone="+491702000003")
    set_status(db, fresh, "paid", days_ago=2, paid=1000)
    set_status(db, old, "paid", days_ago=12, paid=2000)
    set_status(db, ancient, "rejected", days_ago=45)

    html = manager.get("/leads/board").get_data(as_text=True)
    assert header(html, "paid")[:2] == (1, 1000)
    assert f'data-id="{old}"' not in html
    assert 'aria-current="true">7 Tage' in html

    html = manager.get("/leads/board?closed=30").get_data(as_text=True)
    assert header(html, "paid")[:2] == (2, 3000) and f'data-id="{old}"' in html
    assert header(html, "rejected")[0] == 0

    html = manager.get("/leads/board?closed=all").get_data(as_text=True)
    assert header(html, "rejected")[0] == 1 and f'data-id="{ancient}"' in html
    # неизвестное значение — как по умолчанию
    assert header(manager.get("/leads/board?closed=999").get_data(as_text=True), "paid")[0] == 1


def test_count_is_exact_beyond_card_limit(app, db, manager):
    from app.views import leads as V
    V_limit, V.BOARD_CLOSED_LIMIT = V.BOARD_CLOSED_LIMIT, 3
    try:
        for i in range(5):
            set_status(db, make_lead(app, db, phone=f"+49170300000{i}"), "paid", days_ago=1, paid=100)
        html = manager.get("/leads/board").get_data(as_text=True)
        count, cents, head = header(html, "paid")
        assert (count, cents) == (5, 500) and "+" not in head.split("data-count")[1][:20]
        col = re.search(r'data-drop="paid">(.*?)</div>\s*<footer', html, re.S).group(1)
        assert col.count('<article') == 3
        assert "+ 2 weitere in der Tabelle" in html
    finally:
        V.BOARD_CLOSED_LIMIT = V_limit


def test_columns_have_collapse_toggle_and_data_for_js(app, db, manager):
    lid = make_lead(app, db)
    html = manager.get("/leads/board").get_data(as_text=True)
    assert html.count("data-col-toggle") == 6
    assert 'aria-label="Spalte einklappen: Neu"' in html
    assert f'data-id="{lid}"' in html and 'data-total-cents="10500"' in html and 'data-paid-cents=""' in html
