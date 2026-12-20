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


def insurance_rate(subtotal):
    if subtotal > 200:
        return 8
    return 3


def signature_rate(subtotal):
    if subtotal >= 300:
        return 0
    return 4


def gift_rate(subtotal):
    if subtotal >= 150:
        return 0
    return 2
