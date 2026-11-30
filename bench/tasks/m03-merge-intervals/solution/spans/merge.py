def merge(intervals):
    items = []
    for start, end in intervals:
        if start > end:
            raise ValueError(f"invalid interval ({start}, {end})")
        items.append((start, end))
    out = []
    for start, end in sorted(items):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out
