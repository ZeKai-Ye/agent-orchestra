def median(values):
    ordered = sorted(values)
    if not ordered:
        raise ValueError("median of empty data")
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2
