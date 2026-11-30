VALUES = [(1000, "M"), (500, "D"), (100, "C"), (50, "L"), (10, "X"), (5, "V"), (1, "I")]


def to_roman(number: int) -> str:
    out = ""
    for value, symbol in VALUES:
        while number >= value:
            out += symbol
            number -= value
    return out
