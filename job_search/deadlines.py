from datetime import date, datetime, timedelta, timezone


IST = timezone(timedelta(hours=5, minutes=30), "IST")


def local_deadline(value):
    """Interpret provider dates and timestamps in the workspace timezone."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        try:
            deadline = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
        return deadline.astimezone(IST) if deadline.utcoffset() is not None else deadline.replace(tzinfo=IST)


def deadline_passed(value, now):
    deadline = local_deadline(value)
    if deadline is None:
        return False
    if isinstance(deadline, datetime):
        return now > deadline
    return now.astimezone(IST).date() > deadline
