def diff(a, b):
    return [("-", line) for line in a] + [("+", line) for line in b]


def unified(a, b):
    return [(" " if op == "=" else op) + line for op, line in diff(a, b)]
