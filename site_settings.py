"""Site-wide settings the admin can change (site name, logo, switches, sign-in pause)."""
import os

from flask import g

from extensions import db
from models import SiteSetting

DEFAULT_SITE_NAME = 'RockMail'
KEYS = ('site_name', 'logo_url', 'logo_public_id',
        'maintenance_on', 'maintenance_message', 'registration_paused', 'resets_paused',
        'login_paused', 'pause_contact_name', 'pause_contact_app', 'pause_contact_link', 'access_pass_days',
        'app_icon_public_id', 'auth_logo_url', 'auth_logo_public_id')
SWITCHES = ('maintenance_on', 'registration_paused', 'resets_paused', 'login_paused')
DEFAULT_PASS_DAYS = (14, 30)
MAX_PASS_DAYS = 365


def parse_pass_days(raw):
    days = sorted({int(d) for d in (raw or '').split(',') if d.strip().isdigit() and 1 <= int(d) <= MAX_PASS_DAYS})
    return days or list(DEFAULT_PASS_DAYS)


def get_settings():
    """All settings, read once per request."""
    if 'site_settings' not in g:
        values = {row.key: row.value for row in SiteSetting.query.filter(SiteSetting.key.in_(KEYS))}
        values.setdefault('site_name', None)
        values.setdefault('logo_url', None)
        values.setdefault('logo_public_id', None)
        values.setdefault('maintenance_message', None)
        for key in ('pause_contact_name', 'pause_contact_app', 'pause_contact_link', 'app_icon_public_id',
                    'auth_logo_url', 'auth_logo_public_id'):
            values.setdefault(key, None)
        values['access_pass_days'] = parse_pass_days(values.get('access_pass_days'))
        for key in SWITCHES:
            values[key] = values.get(key) == '1'
        values['site_name'] = values['site_name'] or DEFAULT_SITE_NAME
        g.site_settings = values
    return g.site_settings


def site_name():
    return get_settings()['site_name']


def save_settings(**values):
    for key, value in values.items():
        if key not in KEYS:
            raise KeyError(key)
        row = db.session.get(SiteSetting, key)
        if row is None:
            db.session.add(SiteSetting(key=key, value=value))
        else:
            row.value = value
    db.session.commit()
    g.pop('site_settings', None)


def first_admin_email():
    """The account set in ADMIN_EMAIL is always an admin and can't be demoted or banned."""
    return (os.environ.get('ADMIN_EMAIL') or '').strip().lower() or None


def is_first_admin(user):
    email = first_admin_email()
    return bool(email and user.email == email)
