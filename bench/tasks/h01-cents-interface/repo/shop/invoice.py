def render(cart):
    lines = []
    for sku, qty in cart.lines.items():
        lines.append(f"{sku} x{qty} ${cart.catalog.price_of(sku) * qty}")
    lines.append(f"TOTAL ${cart.total()}")
    return "\n".join(lines)
