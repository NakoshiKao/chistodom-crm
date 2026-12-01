"""Чистая логика: деньги, накладки, переходы статусов, рабочее время, телефоны."""
from datetime import datetime, timedelta, timezone

import pytest

from app.domain import money, phones, statuses
from app.domain.schedule import conflicts, default_duration
from app.domain.workhours import WorkHours
from app.timeutil import TZ

UTC = timezone.utc


# ---------- расчёт суммы (тест из ТЗ) ----------

def test_total_without_discount():
    assert money.calc_total([(3, 3500), (12, 1200)], 0) == {"subtotal": 24900, "discount": 0, "total": 24900}


def test_total_with_discount():
    # 3 места × 35 € + 12 м² × 12 € = 249 €; скидка 10 % = 24,90 €; итого 224,10 €
    assert money.calc_total([(3, 3500), (12, 1200)], 10) == {"subtotal": 24900, "discount": 2490, "total": 22410}


def test_total_fractional_quantity_and_rounding():
    # 7,5 м² × 12,99 € = 97,425 € → 97,43 €; скидка 15 % = 14,6145 → 14,61 €
    r = money.calc_total([(7.5, 1299)], 15)
    assert r == {"subtotal": 9743, "discount": 1461, "total": 8282}


def test_total_full_discount_and_empty():
    assert money.calc_total([(1, 5900)], 100)["total"] == 0
    assert money.calc_total([], 20)["total"] == 0


@pytest.mark.parametrize("bad", [-1, 101])
def test_total_bad_discount(bad):
    with pytest.raises(ValueError):
        money.calc_total([(1, 100)], bad)


@pytest.mark.parametrize("text,cents", [
    ("80", 8000), ("80,5", 8050), ("1.234,50", 123450), ("1234.50", 123450), ("12,5 €", 1250),
    ("1.234", 123400), ("0,99", 99), ("1,234.56", 123456),
])
def test_parse_eur(text, cents):
    assert money.parse_eur(text) == cents


@pytest.mark.parametrize("text", ["", "abc", "-5", "1e9"])
def test_parse_eur_bad(text):
    with pytest.raises(ValueError):
        money.parse_eur(text)


def test_format_eur():
    assert money.format_eur(123450, "de") == "1.234,50 €"
    assert money.format_eur(5, "ru") == "0,05 €"
    assert money.cents_to_input(123450) == "1234,50"


# ---------- пересечение выездов (тест из ТЗ) ----------

def at(h, m=0):
    return datetime(2026, 12, 3, h, m, tzinfo=UTC)


def test_overlap_detected():
    assert conflicts(at(10), 120, at(11), 60)


def test_inside_and_containing():
    assert conflicts(at(10), 240, at(11), 30)
    assert conflicts(at(11), 30, at(10), 240)


def test_back_to_back_without_buffer_is_ok():
    assert not conflicts(at(10), 120, at(12), 60, buffer_min=0)


def test_buffer_blocks_back_to_back():
    assert conflicts(at(10), 120, at(12), 60, buffer_min=30)
    assert conflicts(at(12), 60, at(10), 120, buffer_min=30)       # в обратном порядке тоже
    assert not conflicts(at(10), 120, at(12, 30), 60, buffer_min=30)


def test_separate_days():
    assert not conflicts(at(10), 120, at(10) + timedelta(days=1), 120, buffer_min=30)


def test_default_duration():
    assert default_duration([(3, 25), (12, 4)], minimum=60) == 135   # 75 + 48 = 123 → 135
    assert default_duration([], minimum=60) == 60


# ---------- переходы статусов ----------

def test_forward_with_skip_creates_steps():
    assert statuses.plan_transition("new", "scheduled", "manager") == [("new", "contacted"), ("contacted", "scheduled")]


def test_reject_from_any_but_paid():
    for s in ("new", "contacted", "scheduled", "done"):
        assert statuses.plan_transition(s, "rejected", "manager") == [(s, "rejected")]
    with pytest.raises(statuses.TransitionError) as e:
        statuses.plan_transition("paid", "rejected", "admin")
    assert e.value.code == "paid_is_final"


def test_back_only_admin_one_step():
    with pytest.raises(statuses.TransitionError) as e:
        statuses.plan_transition("scheduled", "contacted", "manager")
    assert e.value.code == "back_admin_only"
    assert statuses.plan_transition("scheduled", "contacted", "admin") == [("scheduled", "contacted")]
    with pytest.raises(statuses.TransitionError) as e:
        statuses.plan_transition("scheduled", "new", "admin")
    assert e.value.code == "back_one_step"


def test_paid_is_final_even_for_admin():
    with pytest.raises(statuses.TransitionError):
        statuses.plan_transition("paid", "done", "admin")


def test_master_only_done():
    assert statuses.plan_transition("scheduled", "done", "master") == [("scheduled", "done")]
    with pytest.raises(statuses.TransitionError):
        statuses.plan_transition("done", "paid", "master")


def test_restore_rejected_admin_only_previous():
    assert statuses.plan_transition("rejected", "contacted", "admin", "contacted") == [("rejected", "contacted")]
    with pytest.raises(statuses.TransitionError):
        statuses.plan_transition("rejected", "contacted", "manager", "contacted")
    with pytest.raises(statuses.TransitionError):
        statuses.plan_transition("rejected", "new", "admin", "contacted")


def test_missing_requirements():
    assert statuses.missing_for("scheduled", {"master_id": 1, "scheduled_at": None, "duration_min": 60}) == ["scheduled_at"]
    assert statuses.missing_for("contacted", {}) == []


# ---------- рабочее время ----------

WH = WorkHours.from_settings("1,2,3,4,5,6", "08:00", "20:00")


def berlin(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


def test_reminder_inside_hours():
    assert WH.add_minutes(berlin(2026, 12, 1, 10, 0), 15) == berlin(2026, 12, 1, 10, 15).astimezone(UTC)


def test_reminder_at_night_starts_next_morning():
    # Вторник 23:00 → среда 8:15
    assert WH.add_minutes(berlin(2026, 12, 1, 23, 0), 15) == berlin(2026, 12, 2, 8, 15).astimezone(UTC)


def test_reminder_crossing_end_of_day():
    # Вторник 19:50 → 10 мин сегодня, 5 мин завтра утром
    assert WH.add_minutes(berlin(2026, 12, 1, 19, 50), 15) == berlin(2026, 12, 2, 8, 5).astimezone(UTC)


def test_reminder_sunday_goes_to_monday():
    # Суббота 21:00 → понедельник 8:15 (воскресенье не рабочий)
    assert WH.add_minutes(berlin(2026, 12, 5, 21, 0), 15) == berlin(2026, 12, 7, 8, 15).astimezone(UTC)


def test_minutes_between():
    assert WH.minutes_between(berlin(2026, 12, 1, 10, 0), berlin(2026, 12, 1, 10, 12)) == 12
    assert WH.minutes_between(berlin(2026, 12, 1, 23, 0), berlin(2026, 12, 2, 8, 10)) == 10


# ---------- телефоны ----------

@pytest.mark.parametrize("raw", ["0176 1234567", "+49 176 1234567", "0049 176 1234567", "+49 (0)176-123 45 67", "01761234567"])
def test_phone_variants_are_same(raw):
    assert phones.normalize(raw) == "+491761234567"


@pytest.mark.parametrize("raw", ["", "abc", "123"])
def test_phone_invalid(raw):
    assert phones.normalize(raw) is None


def test_phone_search_digits():
    assert phones.search_digits("0176 12") == "17612"
    assert phones.search_digits("+49 176") == "176"
