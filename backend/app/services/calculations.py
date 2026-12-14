from datetime import date
from decimal import Decimal, InvalidOperation, getcontext
from typing import Iterable

getcontext().prec = 40
D = Decimal


def safety_margin(price: Decimal, anchor: Decimal) -> Decimal | None:
    return None if anchor <= 0 else D(1) - price / anchor


def upside(price: Decimal, anchor: Decimal) -> Decimal | None:
    return None if price <= 0 else anchor / price - 1


def discount_cap(anchor: Decimal, required: Decimal) -> Decimal | None:
    return None if anchor <= 0 else anchor * (D(1) - required)


def _year_fraction(start: date, end: date) -> Decimal:
    return D((end - start).days) / D(365)


def xnpv(rate: Decimal, cashflows: Iterable[tuple[date, Decimal]]) -> Decimal:
    flows = list(cashflows)
    if not flows:
        raise ValueError("现金流为空")
    start = min(day for day, _ in flows)
    if rate <= -1:
        raise ValueError("年化收益率须大于 -100%")
    return sum((amount / ((D(1) + rate) ** _year_fraction(start, day)) for day, amount in flows), D(0))


def xirr(cashflows: Iterable[tuple[date, Decimal]]) -> Decimal | None:
    flows = [(day, D(amount)) for day, amount in cashflows if amount]
    if len(flows) < 2 or not any(v < 0 for _, v in flows) or not any(v > 0 for _, v in flows):
        return None
    if len({day for day, _ in flows}) < 2:
        return None
    rate = D("0.1")
    try:
        for _ in range(80):
            value = xnpv(rate, flows)
            if abs(value) < D("1e-20"):
                return rate
            start = min(day for day, _ in flows)
            derivative = sum(
                (-_year_fraction(start, day) * amount / ((D(1) + rate) ** (_year_fraction(start, day) + 1)))
                for day, amount in flows
            )
            if derivative == 0:
                break
            candidate = rate - value / derivative
            if candidate <= D("-0.999999") or candidate > D("1000") or not candidate.is_finite():
                break
            rate = candidate
    except (InvalidOperation, OverflowError, ZeroDivisionError):
        pass
    # Bracket a sign-changing root. Multiple-sign-change cashflows may be ambiguous; reject them.
    grid = [D("-0.9999"), D("-0.99"), D("-0.9"), D("-0.5"), D("-0.2"), D("0"), D("0.1"), D("0.5"), D("1"), D("2"), D("5"), D("10"), D("100")]
    roots: list[Decimal] = []
    try:
        for low, high in zip(grid, grid[1:]):
            fl, fh = xnpv(low, flows), xnpv(high, flows)
            if fl == 0:
                roots.append(low)
                continue
            if fl * fh > 0:
                continue
            for _ in range(200):
                mid = (low + high) / 2
                fm = xnpv(mid, flows)
                if abs(fm) < D("1e-18"):
                    break
                if fl * fm <= 0:
                    high, fh = mid, fm
                else:
                    low, fl = mid, fm
            roots.append((low + high) / 2)
    except (InvalidOperation, OverflowError, ZeroDivisionError):
        return None
    unique = []
    for root in roots:
        if not any(abs(root - old) < D("1e-8") for old in unique):
            unique.append(root)
    return unique[0] if len(unique) == 1 else None


def max_purchase_price(buy_date: date, future_cashflows: Iterable[tuple[date, Decimal]], target_return: Decimal, buy_fee: Decimal = D(0)) -> Decimal | None:
    flows = list(future_cashflows)
    if not flows or any(day <= buy_date for day, _ in flows) or buy_fee <= -1 or target_return <= -1:
        return None
    try:
        present_value = sum((amount / ((D(1) + target_return) ** _year_fraction(buy_date, day)) for day, amount in flows), D(0))
        return present_value / (D(1) + buy_fee)
    except (ValueError, InvalidOperation, OverflowError):
        return None


def eligible_dividend(buy_date: date, ex_date: date, pay_date: date, amount: Decimal) -> tuple[Decimal, date | None]:
    """Ex-date purchases have no entitlement; payment timing uses the real pay date."""
    return (amount, pay_date) if buy_date < ex_date else (D(0), None)


def prediction_variance(actual: Decimal, predicted: Decimal) -> dict[str, Decimal | None]:
    difference = actual - predicted
    return {"difference": difference, "rate": None if predicted == 0 else difference / abs(predicted)}


def convert_amount(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    scales = {"元": D(1), "千元": D(1000), "万元": D(10000), "百万元": D(1000000), "亿元": D(100000000)}
    if from_unit not in scales or to_unit not in scales:
        raise ValueError("不支持的金额单位")
    return value * scales[from_unit] / scales[to_unit]


def ttm(full_year: Decimal, prior_interim: Decimal, current_interim: Decimal) -> Decimal:
    return full_year - prior_interim + current_interim
