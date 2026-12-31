"""The editable parts of a mail's email body (order, event, tickets, payment)."""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_TICKETS = 5
DEFAULT_TICKET_TITLE = 'Lower Bowl Seating, Seated Tickets'
EVENT_TIME_FORMAT = '%Y-%m-%dT%H:%M'

# code: (label in the dropdown, symbol shown in the email, decimal places)
CURRENCIES = {
    'GBP': ('£ British pound (GBP)', '£', 2),
    'USD': ('$ US dollar (USD)', '$', 2),
    'EUR': ('€ Euro (EUR)', '€', 2),
    'NGN': ('₦ Nigerian naira (NGN)', '₦', 2),
    'CAD': ('CA$ Canadian dollar (CAD)', 'CA$', 2),
    'AUD': ('A$ Australian dollar (AUD)', 'A$', 2),
    'JPY': ('¥ Japanese yen (JPY)', '¥', 0),
    'CNY': ('CN¥ Chinese yuan (CNY)', 'CN¥', 2),
    'INR': ('₹ Indian rupee (INR)', '₹', 2),
    'CHF': ('CHF Swiss franc (CHF)', 'CHF ', 2),
}

# Fallbacks for any value missing from a saved email (the page shows nothing until one is saved).
DEFAULTS = {
    'order_number': '00000000',
    'event_title': 'RockMail - Party After Dark',
    'event_venue': 'Co-op Live,\nManchester',
    'event_at': '2025-06-08T19:30',
    'event_photo_url': None,
    'event_photo_public_id': None,
    'ticket_label': 'Mobile Tickets',
    'tickets': [
        {'title': 'Lower Bowl Seating, Seated Tickets', 'section': '103', 'row': '10', 'seat': '11'},
        {'title': 'Lower Level Seating, Seated Tickets', 'section': '103', 'row': '10', 'seat': '12'},
    ],
    'seating': 'Lower Bowl Seating, Seated Tickets',
    'currency': 'GBP',
    'price': '290.00',
}


def stored(mail):
    """The mail's saved values on top of the defaults."""
    data = dict(DEFAULTS)
    data.update({k: v for k, v in (mail.email_content or {}).items() if k in DEFAULTS})
    if data['currency'] not in CURRENCIES:
        data['currency'] = DEFAULTS['currency']
    data['tickets'] = list(data['tickets'])[:MAX_TICKETS] or list(DEFAULTS['tickets'])
    return data


def money(amount, currency):
    _, symbol, places = CURRENCIES[currency]
    quant = Decimal(1).scaleb(-places)
    value = Decimal(amount).quantize(quant, rounding=ROUND_HALF_UP)
    return f'{symbol}{value:,.{places}f}'


def to_decimal(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(DEFAULTS['price'])


def for_display(mail):
    """Everything the mail page needs, with the count, price and total worked out here."""
    data = stored(mail)
    count = len(data['tickets'])
    price = to_decimal(data['price'])
    try:
        when = datetime.strptime(data['event_at'], EVENT_TIME_FORMAT)
    except (TypeError, ValueError):
        when = datetime.strptime(DEFAULTS['event_at'], EVENT_TIME_FORMAT)
    data.update(
        count=count,
        event_date_text=f'{when:%a, %b} {when.day}, {when.year}',
        event_time_text=f"@ {when.strftime('%I').lstrip('0')}:{when:%M} {when:%p}",
        unit_price_text=money(price, data['currency']),
        total_text=money(price * count, data['currency']),
    )
    return data
