def compare(a: str, b: str) -> int:
    def key(text):
        core, _, pre = text.partition("-")
        return tuple(int(x) for x in core.split(".")), pre

    ka, kb = key(a), key(b)
    return (ka > kb) - (ka < kb)
