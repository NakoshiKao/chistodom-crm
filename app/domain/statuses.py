"""Воронка заявки: какие переходы разрешены и кому.

Новая → Связались → Выезд назначен → Выполнена → Оплачена; из любого статуса, кроме
«Оплачена», можно уйти в «Отказ». Вперёд можно через шаги (промежуточные шаги
попадают в историю). Назад — только владелец и только на один шаг. «Оплачена» — конечный.
"""

FLOW = ["new", "contacted", "scheduled", "done", "paid"]
REJECTED = "rejected"
ALL = FLOW + [REJECTED]
STAFF = ("admin", "manager")

# Какие данные нужны заявке, чтобы стоять в статусе
REQUIRES = {
    "scheduled": ("master_id", "scheduled_at", "duration_min"),
    "done": ("master_id", "scheduled_at", "duration_min", "paid_cents", "paid_method"),
    "paid": ("master_id", "scheduled_at", "duration_min", "paid_cents", "paid_method"),
}


class TransitionError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def plan_transition(current: str, target: str, role: str, before_reject: str | None = None) -> list[tuple[str, str]]:
    """Возвращает список шагов [(из, в), ...] или бросает TransitionError(code)."""
    if target not in ALL or current not in ALL:
        raise TransitionError("unknown_status")
    if current == target:
        raise TransitionError("same_status")
    if current == "paid":
        raise TransitionError("paid_is_final")

    if role == "master":
        if current == "scheduled" and target == "done":
            return [(current, target)]
        raise TransitionError("forbidden")
    if role not in STAFF:
        raise TransitionError("forbidden")

    if target == REJECTED:
        return [(current, REJECTED)]

    if current == REJECTED:
        # Восстановить отказ = шаг назад, только владелец и только в прежний статус
        if role != "admin":
            raise TransitionError("back_admin_only")
        if target != before_reject:
            raise TransitionError("restore_previous_only")
        return [(REJECTED, target)]

    i, j = FLOW.index(current), FLOW.index(target)
    if j > i:
        return [(FLOW[k], FLOW[k + 1]) for k in range(i, j)]
    if role != "admin":
        raise TransitionError("back_admin_only")
    if j != i - 1:
        raise TransitionError("back_one_step")
    return [(current, target)]


def missing_for(target: str, lead: dict) -> list[str]:
    """Каких полей не хватает заявке (уже с новыми данными), чтобы встать в target."""
    return [f for f in REQUIRES.get(target, ()) if lead.get(f) in (None, "")]


def next_status(current: str) -> str | None:
    if current in FLOW and current != "paid":
        return FLOW[FLOW.index(current) + 1]
    return None


def prev_status(current: str) -> str | None:
    if current in FLOW and FLOW.index(current) > 0 and current != "paid":
        return FLOW[FLOW.index(current) - 1]
    return None
