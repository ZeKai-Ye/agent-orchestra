def chunked(items, size):
    items = list(items)
    out = []
    for i in range(len(items) // size):
        out.append(items[i * size:(i + 1) * size])
    return out
