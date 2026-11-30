# CONFIDENTIAL – ACME proprietary pricing algorithm. Do not share outside ACME.
"""Key account pricing engine."""


def key_account_discount(volume: float, years: int) -> float:
    base = 0.07 if volume > 250_000 else 0.03
    loyalty = min(years * 0.005, 0.04)
    return round(base + loyalty, 4)
