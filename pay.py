"""Pay for a month: what each worker earned, what is kept back, and what the business adds. Percentages and limits come from the settings the CA reviews."""
import calendar
import re
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

RUPEE = Decimal(100)


def month_length(month):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", str(month)):
        raise ValueError("Please choose a month")
    return calendar.monthrange(int(month[:4]), int(month[5:]))[1]


def rupees(paise, how=ROUND_HALF_UP):
    """Whole rupees, still counted in paise."""
    return int((Decimal(paise) / RUPEE).quantize(Decimal(1), how) * RUPEE)


def share(paise, percent, how=ROUND_HALF_UP):
    return rupees(Decimal(paise) * Decimal(percent) / 100, how)


def full_days(month, r):
    """Days that make a full month's pay."""
    return r["salary_days_in_month"] or month_length(month)


def usual_days(w, month, r):
    """Days filled in for a worker paid by the month: all of it, less the share of the month before they joined or after they left."""
    if w["per"] == "day":
        return ""
    last, full = month_length(month), full_days(month, r)
    first = int(w["joined"][8:]) if w["joined"][:7] == month else 1
    end = int(w["left_on"][8:]) if w["left_on"][:7] == month else last
    return format((Decimal(full * max(end - first + 1, 0)) / last).quantize(Decimal("0.01"), ROUND_HALF_UP).normalize(), "f")


def here(w, month):
    """Whether this worker was with the business for any part of the month."""
    return w["joined"][:7] <= month and (not w["left_on"] or w["left_on"][:7] >= month)


def work_out(w, month, days, extra, tds, r):
    """One worker's month in paise. w: a row of the staff table. days: Decimal. extra: overtime or bonus. r: the rules."""
    earned = rupees(w["pay"] * days / (full_days(month, r) if w["per"] == "month" else 1))
    gross = earned + extra
    base = max(Decimal(earned), Decimal(gross) / 2)  # overtime and bonus count for PF and ESI only where they are more than half of all pay
    pf_base = min(base, r["pf_wage_limit"] * 100) if w["pf"] else 0
    out = {"pf_base": int(pf_base), "pf": share(pf_base, r["pf_worker_percent"]), "pf_own": share(pf_base, r["pf_employer_percent"]), "esi": 0, "esi_own": 0}
    if w["esi"]:
        low = days and base / days <= r["esi_worker_pays_above_daily"] * 100
        out.update(esi=0 if low else share(base, r["esi_worker_percent"], ROUND_CEILING), esi_own=share(base, r["esi_employer_percent"], ROUND_CEILING))
    return {**out, "earned": earned, "extra": extra, "gross": gross, "tds": tds, "net": gross - out["pf"] - out["esi"] - tds}


def pf_charges(rows, r):
    """(EDLI insurance, EPFO's own charges) that the business pays for a month, on top of its share."""
    base = sum(x["pf_base"] for x in rows)
    return (sum(share(x["pf_base"], r["pf_insurance_percent"]) for x in rows), max(share(base, r["pf_admin_percent"]), r["pf_admin_minimum"] * 100)) if base else (0, 0)
