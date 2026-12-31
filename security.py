"""IP blocking and the failed sign-in log for the admin Security page."""
import ipaddress
import random
import time
from datetime import datetime, timedelta, timezone

from flask import current_app
from flask_limiter.util import get_remote_address

from extensions import db
from models import BlockedIP, SecurityEvent

# Redis copy of the block list so every request can check it cheaply: ip -> expiry timestamp (0 = never).
BLOCK_CACHE = 'security:blocked_ips'
SYNCED_FIELD = '_synced'
EVENT_DAYS = 30


def _redis():
    return current_app.extensions['redis']


def client_ip():
    return get_remote_address() or '0.0.0.0'


def normalize_ip(value):
    """A single IPv4 or IPv6 address in standard form, or None."""
    try:
        return str(ipaddress.ip_address((value or '').strip()))
    except ValueError:
        return None


def _as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def sync_block_cache():
    r = _redis()
    now = datetime.now(timezone.utc)
    pipe = r.pipeline()
    pipe.delete(BLOCK_CACHE)
    pipe.hset(BLOCK_CACHE, SYNCED_FIELD, 1)
    for row in BlockedIP.query.all():
        if row.expires_at and _as_utc(row.expires_at) <= now:
            continue
        pipe.hset(BLOCK_CACHE, row.ip, _as_utc(row.expires_at).timestamp() if row.expires_at else 0)
    pipe.execute()


def is_blocked(ip):
    r = _redis()
    # Rebuilt from the database if Redis was emptied.
    if not r.hexists(BLOCK_CACHE, SYNCED_FIELD):
        sync_block_cache()
    expires = r.hget(BLOCK_CACHE, ip)
    if expires is None:
        return False
    return float(expires) == 0 or float(expires) > time.time()


def active_blocks():
    now = datetime.now(timezone.utc)
    rows = BlockedIP.query.order_by(BlockedIP.created_at.desc()).all()
    return [b for b in rows if not b.expires_at or _as_utc(b.expires_at) > now]


def block_ip(ip, reason, hours, admin_id):
    expires_at = datetime.now(timezone.utc) + timedelta(hours=hours) if hours else None
    row = db.session.get(BlockedIP, ip)
    if row is None:
        row = BlockedIP(ip=ip)
        db.session.add(row)
    row.reason, row.expires_at, row.created_by = reason, expires_at, admin_id
    row.created_at = datetime.now(timezone.utc)
    db.session.commit()
    sync_block_cache()


def unblock_ip(ip):
    row = db.session.get(BlockedIP, ip)
    if row is not None:
        db.session.delete(row)
        db.session.commit()
    sync_block_cache()


def record_failed_login(kind, identifier):
    db.session.add(SecurityEvent(kind=kind, ip=client_ip(), identifier=(identifier or '')[:100]))
    db.session.commit()
    # Now and then, drop entries older than EVENT_DAYS so the table stays small.
    if random.random() < 0.02:
        prune_events()


def prune_events():
    cutoff = datetime.now(timezone.utc) - timedelta(days=EVENT_DAYS)
    SecurityEvent.query.filter(SecurityEvent.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
