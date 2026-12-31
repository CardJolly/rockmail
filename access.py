"""Sign-in pause: while it's on, only admins and users with an active access pass can sign in."""
import math
from datetime import datetime, timedelta, timezone

from site_settings import get_settings, is_first_admin

PAUSED_FLASH = 'paused'  # flash category; the message itself is built from the admin's contact details


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def has_active_pass(user):
    return bool(user.access_until) and _utc(user.access_until) > datetime.now(timezone.utc)


def days_left(user):
    """Whole days left on the pass (rounded up), or None without an active pass."""
    if not has_active_pass(user):
        return None
    return math.ceil((_utc(user.access_until) - datetime.now(timezone.utc)) / timedelta(days=1))


def login_paused():
    return get_settings()['login_paused']


def may_sign_in(user):
    """True unless sign-in is paused and this user is neither an admin nor holding an active pass."""
    if not login_paused():
        return True
    return user.is_admin or is_first_admin(user) or has_active_pass(user)


def give_pass(user, days):
    # A new pass always starts fresh from now.
    user.access_until = datetime.now(timezone.utc) + timedelta(days=days)
