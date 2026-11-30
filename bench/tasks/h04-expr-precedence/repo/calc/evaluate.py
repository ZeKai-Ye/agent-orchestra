import re


def evaluate(text):
    tokens = re.findall(r"\d+|[-+*/]", text)
    value = int(tokens[0])
    for op, num in zip(tokens[1::2], tokens[2::2]):
        num = int(num)
        if op == "+":
            value += num
        elif op == "-":
            value -= num
        elif op == "*":
            value *= num
        else:
            value /= num
    return value
