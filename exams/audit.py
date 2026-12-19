"""The wider audit log: one line per change to students, fees, marks, guardians and expenses (who, what, when).

Payments are also written to the older FeeLog (see fees.log_payment); this log is the whole picture."""
from .models import AuditLog


def record(by, area, action, target="", target_id=None, detail=""):
    return AuditLog.objects.create(by=by if getattr(by, "pk", None) else None, by_name=getattr(by, "username", "") or "system", area=area, action=action,
                                   target=str(target)[:200], target_id=target_id, detail=str(detail)[:800])
