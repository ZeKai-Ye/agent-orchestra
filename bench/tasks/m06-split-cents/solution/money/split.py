def split(total_cents, parts):
    if isinstance(total_cents, bool) or not isinstance(total_cents, int):
        raise ValueError("total must be an int number of cents")
    if parts < 1:
        raise ValueError("parts must be >= 1")
    sign = -1 if total_cents < 0 else 1
    base, extra = divmod(abs(total_cents), parts)
    return [sign * (base + (1 if i < extra else 0)) for i in range(parts)]
