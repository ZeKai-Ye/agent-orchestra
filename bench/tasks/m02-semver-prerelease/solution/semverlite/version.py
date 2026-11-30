import re

PATTERN = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?")


def _parse(text: str):
    match = PATTERN.fullmatch(text)
    if not match:
        raise ValueError(f"not a semantic version: {text!r}")
    core = tuple(int(match.group(i)) for i in (1, 2, 3))
    pre = match.group(4)
    return core, (pre.split(".") if pre else None)


def _cmp(a, b) -> int:
    return (a > b) - (a < b)


def _cmp_pre(a, b) -> int:
    if a is None or b is None:
        return 0 if a is b else (1 if a is None else -1)
    for x, y in zip(a, b):
        xd, yd = x.isdigit(), y.isdigit()
        if xd and yd:
            c = _cmp(int(x), int(y))
        elif xd != yd:
            c = -1 if xd else 1
        else:
            c = _cmp(x, y)
        if c:
            return c
    return _cmp(len(a), len(b))


def compare(a: str, b: str) -> int:
    (ca, pa), (cb, pb) = _parse(a), _parse(b)
    return _cmp(ca, cb) or _cmp_pre(pa, pb)
