def shipping(subtotal, *, pickup=False):
    if subtotal < 0:
        raise ValueError("Negative subtotal")
    if pickup:
        return 0
    if subtotal >= 50:
        return 0
    return 5
