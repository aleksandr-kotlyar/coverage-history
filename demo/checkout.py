from rates import express_rate, standard_rate


def shipping(subtotal, *, pickup=False, express=False, weekend=False):
    if subtotal < 0:
        raise ValueError("Negative subtotal")
    if weekend and pickup:
        raise ValueError("Pickup is unavailable on weekends")
    if weekend and not express:
        raise ValueError("Weekend delivery requires express shipping")
    if pickup:
        if express:
            raise ValueError("Express delivery requires a shipping address")
        return 0
    if express:
        return express_rate(subtotal, weekend)
    return standard_rate(subtotal)
