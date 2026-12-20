def express_rate(subtotal):
    if subtotal >= 100:
        return 0
    return 12


def standard_rate(subtotal):
    if subtotal >= 50:
        return 0
    return 5
