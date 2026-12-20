from rates import express_rate, standard_rate


def shipping(subtotal, *, pickup=False, express=False):
    if subtotal < 0:
        raise ValueError("Negative subtotal")
    if pickup:
        if express:
            raise ValueError("Express delivery requires a shipping address")
        return 0
    if express:
        return express_rate(subtotal)
    return standard_rate(subtotal)
