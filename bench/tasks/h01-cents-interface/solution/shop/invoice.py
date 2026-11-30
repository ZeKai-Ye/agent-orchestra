def dollars(cents: int) -> str:
    whole, rest = divmod(cents, 100)
    return f"${whole:,}.{rest:02d}"


def render(cart):
    lines = [f"{sku} x{qty} {dollars(cart.catalog.price_of(sku) * qty)}" for sku, qty in cart.lines.items()]
    lines.append(f"TOTAL {dollars(cart.total())}")
    return "\n".join(lines)
