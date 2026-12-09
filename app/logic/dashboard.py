"""Цифры для дашборда владельца.

Конверсия — по заявкам, созданным за период (какая доля из них уже оплачена).
Выручка и средний чек — по дате оплаты внутри периода.
"""
from datetime import date, timedelta
from statistics import median

from app.logic.leads import SOURCES
from app.timeutil import from_db, local, range_utc


def compute(conn, d_from: date, d_to: date, work_hours, reminder_min: int = 15) -> dict:
    start, end = range_utc(d_from, d_to)

    cohort = conn.execute(
        "SELECT id, source, status, created_at, first_contact_at, reject_reason, paid_cents "
        "FROM leads WHERE created_at >= ? AND created_at < ?", (start, end)).fetchall()
    created = len(cohort)
    cohort_paid = sum(1 for r in cohort if r["status"] == "paid")

    paid_rows = conn.execute(
        "SELECT l.paid_cents, l.paid_at, l.master_id, u.name AS master_name FROM leads l "
        "LEFT JOIN users u ON u.id = l.master_id "
        "WHERE l.status = 'paid' AND l.paid_at >= ? AND l.paid_at < ?", (start, end)).fetchall()
    revenue = sum(r["paid_cents"] or 0 for r in paid_rows)
    paid_count = len(paid_rows)

    # Скорость ответа в рабочих минутах: от заявки до первого «Связались»
    response = [work_hours.minutes_between(from_db(r["created_at"]), from_db(r["first_contact_at"]))
                for r in cohort if r["first_contact_at"]]
    in_time = sum(1 for m in response if m <= reminder_min)

    by_source = []
    for src in SOURCES:
        rows = [r for r in cohort if r["source"] == src]
        paid = sum(1 for r in rows if r["status"] == "paid")
        by_source.append({"source": src, "leads": len(rows), "paid": paid,
                          "conversion": paid / len(rows) if rows else None})
    by_source.sort(key=lambda x: -x["leads"])

    reasons: dict[str, int] = {}
    for r in cohort:
        if r["status"] == "rejected":
            key = r["reject_reason"] or "?"
            reasons[key] = reasons.get(key, 0) + 1
    rejects = sorted(reasons.items(), key=lambda kv: -kv[1])

    status_counts = {}
    for r in cohort:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1

    masters: dict[int, dict] = {}
    for r in paid_rows:
        m = masters.setdefault(r["master_id"] or 0, {"name": r["master_name"] or "—", "jobs": 0, "revenue": 0})
        m["jobs"] += 1
        m["revenue"] += r["paid_cents"] or 0
    by_master = sorted(masters.values(), key=lambda m: -m["revenue"])

    days = {}
    cur = d_from
    while cur <= d_to:
        days[cur] = 0
        cur += timedelta(days=1)
    for r in paid_rows:
        day = local(r["paid_at"]).date()
        if day in days:
            days[day] += r["paid_cents"] or 0

    return {
        "from": d_from, "to": d_to,
        "created": created,
        "cohort_paid": cohort_paid,
        "conversion": cohort_paid / created if created else None,
        "revenue": revenue,
        "paid_count": paid_count,
        "avg_check": round(revenue / paid_count) if paid_count else None,
        "response_count": len(response),
        "response_in_time": in_time,
        "response_share": in_time / len(response) if response else None,
        "response_median": median(response) if response else None,
        "waiting": status_counts.get("new", 0),
        "by_source": by_source,
        "rejects": rejects,
        "rejected": status_counts.get("rejected", 0),
        "status_counts": status_counts,
        "by_master": by_master,
        "daily": list(days.items()),
    }


def rejection_report(conn, d_from: date, d_to: date) -> dict:
    """Отказы по дате отказа: причины, количество, доля и сумма, которую не заработали.
    Готовые причины ('preset:...') — по отдельности, свой текст — в группе «other» со списком текстов."""
    start, end = range_utc(d_from, d_to)
    rows = conn.execute(
        "SELECT l.id, l.reject_reason, COALESCE(l.total_cents, 0) AS cents, l.rejected_at, c.name AS client_name "
        "FROM leads l JOIN clients c ON c.id = l.client_id "
        "WHERE l.status = 'rejected' AND l.rejected_at >= ? AND l.rejected_at < ? ORDER BY l.rejected_at DESC",
        (start, end)).fetchall()
    paid = conn.execute("SELECT COUNT(*) FROM leads WHERE status = 'paid' AND paid_at >= ? AND paid_at < ?",
                        (start, end)).fetchone()[0]
    groups: dict[str, dict] = {}
    for r in rows:
        reason = (r["reject_reason"] or "").strip()
        if reason.startswith("preset:"):
            key = reason[7:]
        elif reason:
            key = "other"
        else:
            key = "none"
        g = groups.setdefault(key, {"key": key, "count": 0, "cents": 0, "no_price": 0, "texts": []})
        g["count"] += 1
        g["cents"] += r["cents"]
        if not r["cents"]:
            g["no_price"] += 1
        if key == "other":
            g["texts"].append({"lead_id": r["id"], "text": reason, "client_name": r["client_name"],
                               "rejected_at": r["rejected_at"]})
    total = len(rows)
    for g in groups.values():
        g["share"] = g["count"] / total if total else 0
    ordered = sorted(groups.values(), key=lambda g: (-g["count"], -g["cents"], g["key"]))
    return {
        "from": d_from, "to": d_to,
        "total": total,
        "cents": sum(g["cents"] for g in ordered),
        "no_price": sum(g["no_price"] for g in ordered),
        "paid": paid,
        # доля отказов среди закрытых за период: отказы / (отказы + оплаченные)
        "reject_rate": total / (total + paid) if total + paid else None,
        "groups": ordered,
    }


def export_rows(conn, d_from: date, d_to: date):
    start, end = range_utc(d_from, d_to)
    return conn.execute(
        "SELECT l.*, c.name AS client_name, c.phone AS client_phone, u.name AS master_name FROM leads l "
        "JOIN clients c ON c.id = l.client_id LEFT JOIN users u ON u.id = l.master_id "
        "WHERE l.created_at >= ? AND l.created_at < ? ORDER BY l.created_at", (start, end)).fetchall()
