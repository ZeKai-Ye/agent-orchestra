def _myers(a, b):
    """Myers O((N+M)D) shortest edit script; returns the list of (op, line)."""

    n, m = len(a), len(b)
    if n == 0:
        return [("+", line) for line in b]
    if m == 0:
        return [("-", line) for line in a]
    maximum = n + m
    v = {1: 0}
    trace = []
    for d in range(maximum + 1):
        trace.append(dict(v))
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v.get(k - 1, -1) < v.get(k + 1, -1)):
                x = v.get(k + 1, 0)
            else:
                x = v.get(k - 1, 0) + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[k] = x
            if x >= n and y >= m:
                return _backtrack(trace, a, b, d)
    raise AssertionError("unreachable")


def _backtrack(trace, a, b, depth):
    x, y = len(a), len(b)
    out = []
    for d in range(depth, -1, -1):
        v = trace[d]
        k = x - y
        if d == 0:
            while x > 0 and y > 0:
                out.append(("=", a[x - 1]))
                x -= 1
                y -= 1
            break
        if k == -d or (k != d and v.get(k - 1, -1) < v.get(k + 1, -1)):
            prev_k = k + 1
        else:
            prev_k = k - 1
        prev_x = v.get(prev_k, 0)
        prev_y = prev_x - prev_k
        while x > prev_x and y > prev_y:
            out.append(("=", a[x - 1]))
            x -= 1
            y -= 1
        if x == prev_x:
            out.append(("+", b[y - 1]))
            y -= 1
        else:
            out.append(("-", a[x - 1]))
            x -= 1
    out.reverse()
    return out


def _normalize(script):
    """Within each changed run, put deletions before insertions."""

    out, run = [], []
    for entry in script:
        if entry[0] == "=":
            out += [e for e in run if e[0] == "-"] + [e for e in run if e[0] == "+"]
            run = []
            out.append(entry)
        else:
            run.append(entry)
    out += [e for e in run if e[0] == "-"] + [e for e in run if e[0] == "+"]
    return out


def diff(a, b):
    return _normalize(_myers(list(a), list(b)))


def unified(a, b):
    return [(" " if op == "=" else op) + line for op, line in diff(a, b)]
