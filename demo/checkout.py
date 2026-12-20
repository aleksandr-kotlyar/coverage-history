def shipping(subtotal, *, pickup=False, express=False):
    if subtotal < 0:
        raise ValueError("Negative subtotal")
    if pickup:
        if express:
            raise ValueError("Express delivery requires a shipping address")
        return 0
    if express:
        if subtotal >= 100:
            return 0
        return 12
    if subtotal >= 50:
        return 0
    return 5
