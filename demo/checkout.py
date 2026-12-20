from rates import express_rate, insurance_rate, standard_rate


def shipping(subtotal, *, pickup=False, express=False, weekend=False, insured=False):
    if subtotal < 0:
        raise ValueError("Negative subtotal")
    if weekend and pickup:
        raise ValueError("Pickup is unavailable on weekends")
    if weekend and not express:
        raise ValueError("Weekend delivery requires express shipping")
    if pickup:
        if insured:
            raise ValueError("Pickup does not require shipping insurance")
        if express:
            raise ValueError("Express delivery requires a shipping address")
        return 0
    rate = express_rate(subtotal, weekend) if express else standard_rate(subtotal)
    return rate + insurance_rate(subtotal) if insured else rate
