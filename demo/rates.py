def express_rate(subtotal, weekend):
    if weekend:
        if subtotal >= 100:
            return 6
        return 18
    if subtotal >= 100:
        return 0
    return 12


def standard_rate(subtotal):
    if subtotal >= 50:
        return 0
    return 5
