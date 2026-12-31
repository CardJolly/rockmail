import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlparse

import requests
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from disposable_email_domains import blocklist as DISPOSABLE_DOMAINS
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_limiter.util import get_remote_address
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError

from emails import EmailSendError, send_password_reset_code, send_verification_code
from extensions import db, limiter
from forms import ForgotPasswordForm, LoginForm, RegisterForm, ResendForm, ResetPasswordForm, VerifyForm
from models import User
import access
import security
from site_settings import get_settings, is_first_admin

bp = Blueprint('auth', __name__)
password_hasher = PasswordHasher()
# Checked against when the account doesn't exist, so the reply takes as long as a real check.
DUMMY_PASSWORD_HASH = password_hasher.hash(secrets.token_urlsafe(16))

MAX_LOGIN_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60

PENDING_TTL = 15 * 60
CODE_TTL = 10 * 60
MAX_CODE_ATTEMPTS = 5
RESEND_COOLDOWN = 60
MAX_CODES_PER_EMAIL_PER_HOUR = 5
MAX_CODES_PER_IP_PER_DAY = 10
MIN_FORM_SECONDS = 2


def _redis():
    return current_app.extensions['redis']


def _pending_key(email):
    return f'reg:pending:{email}'


def _attempts_key(email):
    return f'reg:attempts:{email}'


def _cooldown_key(email):
    return f'reg:cooldown:{email}'


def _hash_code(email, code):
    key = current_app.config['SECRET_KEY'].encode()
    return hmac.new(key, f'{email}:{code}'.encode(), hashlib.sha256).hexdigest()


def _cooldown_remaining(email):
    return max(_redis().ttl(_cooldown_key(email)), 0)


def _within_limit(key, limit, window_seconds):
    pipe = _redis().pipeline()
    pipe.incr(key)
    pipe.expire(key, window_seconds, nx=True)
    count, _ = pipe.execute()
    return count <= limit


def _take_code_quota(email):
    return (
        _within_limit(f'reg:codes:email:{email}', MAX_CODES_PER_EMAIL_PER_HOUR, 3600)
        and _within_limit(f'reg:codes:ip:{get_remote_address()}', MAX_CODES_PER_IP_PER_DAY, 86400)
    )


def _is_breached_password(password):
    sha1 = hashlib.sha1(password.encode()).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]
    try:
        resp = requests.get(
            f'https://api.pwnedpasswords.com/range/{prefix}',
            headers={'Add-Padding': 'true'},
            timeout=3,
        )
        resp.raise_for_status()
    except requests.RequestException:
        current_app.logger.warning('Breached-password check unavailable; allowing password')
        return False
    for line in resp.text.splitlines():
        hash_suffix, _, count = line.partition(':')
        if hash_suffix == suffix and int(count) > 0:
            return True
    return False


def _send_new_code(email, pending):
    code = f'{secrets.randbelow(1_000_000):06d}'
    send_verification_code(email, pending['username'], code, CODE_TTL // 60)
    pending['code_hash'] = _hash_code(email, code)
    pending['code_expires_at'] = time.time() + CODE_TTL
    r = _redis()
    pipe = r.pipeline()
    pipe.set(_pending_key(email), json.dumps(pending), ex=PENDING_TTL)
    pipe.delete(_attempts_key(email))
    pipe.set(_cooldown_key(email), 1, ex=RESEND_COOLDOWN)
    pipe.execute()


def _load_pending(email):
    raw = _redis().get(_pending_key(email))
    return json.loads(raw) if raw else None


def _safe_next_url(target):
    if not target or '\\' in target or not target.startswith('/') or target.startswith('//'):
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return None
    return target


def _paused(switch, heading, text):
    """Shows a notice instead of the page while an admin has paused it."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if get_settings()[switch]:
                return render_template('paused.html', heading=heading, text=text), 503
            return view(*args, **kwargs)
        return wrapper
    return decorator


registration_open = _paused('registration_paused', 'Sign-ups are paused',
                            "We're not taking new accounts right now. Please try again later.")
resets_open = _paused('resets_paused', 'Password resets are paused',
                      'Password resets are switched off for now. Please try again later.')


def sign_out():
    """Sign out and wipe the session, keeping Flask-Login's note to delete the "keep me signed in" cookie.
    Clearing the session after logout_user() would otherwise drop that note and the cookie would sign them back in."""
    logout_user()
    session.clear()
    session['_remember'] = 'clear'


def signed_out_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user.is_authenticated:
            return redirect(url_for('mail.index'))
        return view(*args, **kwargs)
    return wrapper


def _find_user(identifier):
    if '@' in identifier:
        return User.query.filter_by(email=identifier.lower()).first()
    return User.query.filter_by(username_key=identifier.lower()).first()


def _password_matches(password_hash, password):
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


@bp.route('/login', methods=['GET', 'POST'])
@limiter.limit('10 per 15 minutes', methods=['POST'])
@signed_out_only
def login():
    form = LoginForm()

    if request.method == 'POST' and form.website.data:
        flash('Something went wrong. Please try again.', 'error')
        return render_template('login.html', form=form), 400

    if form.validate_on_submit():
        r = _redis()
        user = _find_user(form.identifier.data)
        failures_key = f'login:failures:{user.id}' if user else None

        if user and int(r.get(failures_key) or 0) >= MAX_LOGIN_FAILURES:
            minutes = max(1, -(-r.ttl(failures_key) // 60))
            flash(
                f'Too many wrong passwords. Try again in {minutes} minute{"s" if minutes != 1 else ""}.',
                'error',
            )
            security.record_failed_login('locked', form.identifier.data)
            return render_template('login.html', form=form), 429

        if user is None:
            _password_matches(DUMMY_PASSWORD_HASH, form.password.data)
            valid = False
        else:
            valid = _password_matches(user.password_hash, form.password.data)

        if not valid:
            if user:
                pipe = r.pipeline()
                pipe.incr(failures_key)
                pipe.expire(failures_key, LOGIN_LOCK_SECONDS)
                pipe.execute()
            security.record_failed_login('wrong_password' if user else 'unknown_account', form.identifier.data)
            flash('Incorrect username/email or password.', 'error')
            return render_template('login.html', form=form), 401

        r.delete(failures_key)
        if user.banned_at:
            flash('This account has been suspended.', 'error')
            return render_template('login.html', form=form), 403
        if not access.may_sign_in(user):
            flash('paused', access.PAUSED_FLASH)
            return render_template('login.html', form=form), 403

        if password_hasher.check_needs_rehash(user.password_hash):
            user.password_hash = password_hasher.hash(form.password.data)
            db.session.commit()

        next_url = _safe_next_url(request.args.get('next'))
        session.clear()
        login_user(user, remember=form.remember.data)
        return redirect(next_url or url_for('mail.index'))

    return render_template('login.html', form=form)


@bp.route('/logout', methods=['POST'])
@login_required
def logout():
    sign_out()
    return redirect(url_for('auth.login'))


@bp.route('/register', methods=['GET', 'POST'])
@registration_open
@limiter.limit('5 per hour', methods=['POST'])
@signed_out_only
def register():
    form = RegisterForm()

    if request.method == 'GET':
        session['register_form_at'] = time.time()
        return render_template('register.html', form=form)

    started_at = session.get('register_form_at')
    if form.website.data or started_at is None or time.time() - started_at < MIN_FORM_SECONDS:
        session['register_form_at'] = time.time()
        flash('Something went wrong. Please try again.', 'error')
        return render_template('register.html', form=form), 400

    if not form.validate():
        return render_template('register.html', form=form), 400

    username = form.username.data
    email = form.email.data
    password = form.password.data
    has_errors = False

    if email.rsplit('@', 1)[1] in DISPOSABLE_DOMAINS:
        form.email.errors.append('Disposable email addresses are not allowed.')
        has_errors = True
    elif User.query.filter_by(email=email).first():
        form.email.errors.append('This email is already registered.')
        has_errors = True

    if User.query.filter_by(username_key=username.lower()).first():
        form.username.errors.append('This username is taken.')
        has_errors = True

    if not has_errors and _is_breached_password(password):
        form.password.errors.append(
            'This password has appeared in a data breach. Please choose a different one.'
        )
        has_errors = True

    if has_errors:
        return render_template('register.html', form=form), 400

    wait = _cooldown_remaining(email)
    if wait:
        flash(f'Please wait {wait} seconds before requesting another code.', 'error')
        return render_template('register.html', form=form), 429

    if not _take_code_quota(email):
        flash('Too many verification codes requested. Please try again later.', 'error')
        return render_template('register.html', form=form), 429

    pending = {
        'username': username,
        'password_hash': password_hasher.hash(password),
    }
    try:
        _send_new_code(email, pending)
    except EmailSendError:
        flash("We couldn't send the verification email. Please try again.", 'error')
        return render_template('register.html', form=form), 502

    session.pop('register_form_at', None)
    session['pending_email'] = email
    return redirect(url_for('auth.verify'))


@bp.route('/verify', methods=['GET', 'POST'])
@registration_open
@limiter.limit('10 per 10 minutes', methods=['POST'])
@signed_out_only
def verify():
    email = session.get('pending_email')
    if not email:
        return redirect(url_for('auth.register'))

    pending = _load_pending(email)
    if pending is None:
        session.pop('pending_email', None)
        flash('Your sign-up expired. Please register again.', 'error')
        return redirect(url_for('auth.register'))

    form = VerifyForm()
    if form.validate_on_submit():
        r = _redis()
        attempts_key = _attempts_key(email)
        pipe = r.pipeline()
        pipe.incr(attempts_key)
        pipe.expire(attempts_key, PENDING_TTL)
        attempts, _ = pipe.execute()

        if attempts > MAX_CODE_ATTEMPTS:
            form.code.errors.append('Too many wrong attempts. Please request a new code.')
        elif time.time() > pending['code_expires_at']:
            form.code.errors.append('This code has expired. Please request a new code.')
        elif not hmac.compare_digest(pending['code_hash'], _hash_code(email, form.code.data)):
            left = MAX_CODE_ATTEMPTS - attempts
            if left:
                form.code.errors.append(f'Wrong code. {left} attempt{"s" if left != 1 else ""} left.')
            else:
                form.code.errors.append('Wrong code. Please request a new code.')
        else:
            user = User(
                username=pending['username'],
                username_key=pending['username'].lower(),
                email=email,
                password_hash=pending['password_hash'],
                email_verified_at=datetime.now(timezone.utc),
            )
            user.is_admin = is_first_admin(user)
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                r.delete(_pending_key(email), attempts_key, _cooldown_key(email))
                session.pop('pending_email', None)
                flash('That username or email was just taken. Please register again.', 'error')
                return redirect(url_for('auth.register'))

            r.delete(_pending_key(email), attempts_key, _cooldown_key(email))
            session.clear()
            if not access.may_sign_in(user):
                # The account exists now, but sign-in is paused for it.
                flash('Your email is verified.', 'success')
                flash('paused', access.PAUSED_FLASH)
                return redirect(url_for('auth.login'))
            login_user(user)
            return redirect(url_for('mail.index'))

    return render_template(
        'verify.html',
        form=form,
        resend_form=ResendForm(),
        email=email,
        cooldown=_cooldown_remaining(email),
    )


@bp.route('/verify/resend', methods=['POST'])
@registration_open
@limiter.limit('5 per hour')
def resend_code():
    if not ResendForm().validate_on_submit():
        return redirect(url_for('auth.verify'))

    email = session.get('pending_email')
    pending = _load_pending(email) if email else None
    if pending is None:
        session.pop('pending_email', None)
        flash('Your sign-up expired. Please register again.', 'error')
        return redirect(url_for('auth.register'))

    wait = _cooldown_remaining(email)
    if wait:
        flash(f'Please wait {wait} seconds before requesting another code.', 'error')
    elif not _take_code_quota(email):
        flash('Too many verification codes requested. Please try again later.', 'error')
    else:
        try:
            _send_new_code(email, pending)
            flash('A new code has been sent.', 'success')
        except EmailSendError:
            flash("We couldn't send the verification email. Please try again.", 'error')

    return redirect(url_for('auth.verify'))


# ---------------------------------------------------------------- Forgot password
# Every step answers the same way whether or not the email has an account,
# so this can't be used to find out who is registered.

RESET_TTL = 15 * 60


def _reset_key(email):
    return f'reset:pending:{email}'


def _reset_attempts_key(email):
    return f'reset:attempts:{email}'


def _reset_cooldown_key(email):
    return f'reset:cooldown:{email}'


def _reset_cooldown_remaining(email):
    return max(_redis().ttl(_reset_cooldown_key(email)), 0)


def _take_reset_quota(email):
    return (
        _within_limit(f'reset:codes:email:{email}', MAX_CODES_PER_EMAIL_PER_HOUR, 3600)
        and _within_limit(f'reset:codes:ip:{get_remote_address()}', MAX_CODES_PER_IP_PER_DAY, 86400)
    )


def _issue_reset_code(email):
    """Send a code if the email has an account. Returns False only when the wait/quota stops it."""
    if _reset_cooldown_remaining(email) or not _take_reset_quota(email):
        return False
    r = _redis()
    # Cooldown is set for every email, registered or not, so the wait looks the same.
    r.set(_reset_cooldown_key(email), 1, ex=RESEND_COOLDOWN)
    user = User.query.filter_by(email=email).first()
    if user is None:
        return True
    code = f'{secrets.randbelow(1_000_000):06d}'
    try:
        send_password_reset_code(email, user.username, code, CODE_TTL // 60)
    except EmailSendError:
        # Logged in send_password_reset_code; the reply stays the same so nothing leaks.
        return True
    pipe = r.pipeline()
    pipe.set(_reset_key(email), json.dumps({
        'user_id': user.id,
        'code_hash': _hash_code(f'reset:{email}', code),
        'code_expires_at': time.time() + CODE_TTL,
    }), ex=RESET_TTL)
    pipe.delete(_reset_attempts_key(email))
    pipe.execute()
    return True


@bp.route('/forgot', methods=['GET', 'POST'])
@resets_open
@limiter.limit('5 per hour', methods=['POST'])
@signed_out_only
def forgot_password():
    form = ForgotPasswordForm()

    if request.method == 'GET':
        session['forgot_form_at'] = time.time()
        return render_template('forgot_password.html', form=form)

    started_at = session.get('forgot_form_at')
    if form.website.data or started_at is None or time.time() - started_at < MIN_FORM_SECONDS:
        session['forgot_form_at'] = time.time()
        flash('Something went wrong. Please try again.', 'error')
        return render_template('forgot_password.html', form=form), 400

    if not form.validate():
        return render_template('forgot_password.html', form=form), 400

    email = form.email.data
    wait = _reset_cooldown_remaining(email)
    if wait:
        flash(f'Please wait {wait} seconds before requesting another code.', 'error')
        return render_template('forgot_password.html', form=form), 429
    if not _issue_reset_code(email):
        flash('Too many codes requested. Please try again later.', 'error')
        return render_template('forgot_password.html', form=form), 429

    session.pop('forgot_form_at', None)
    session['reset_email'] = email
    flash("If that email has an account, we've sent a 6-digit code.", 'success')
    return redirect(url_for('auth.reset_password'))


@bp.route('/forgot/reset', methods=['GET', 'POST'])
@resets_open
@limiter.limit('10 per 10 minutes', methods=['POST'])
@signed_out_only
def reset_password():
    email = session.get('reset_email')
    if not email:
        return redirect(url_for('auth.forgot_password'))

    form = ResetPasswordForm()
    if form.validate_on_submit():
        r = _redis()
        attempts_key = _reset_attempts_key(email)
        pipe = r.pipeline()
        pipe.incr(attempts_key)
        pipe.expire(attempts_key, RESET_TTL)
        attempts, _ = pipe.execute()

        raw = r.get(_reset_key(email))
        pending = json.loads(raw) if raw else None
        code_ok = bool(pending) and hmac.compare_digest(
            pending['code_hash'], _hash_code(f'reset:{email}', form.code.data)
        )

        if attempts > MAX_CODE_ATTEMPTS:
            form.code.errors.append('Too many wrong attempts. Please request a new code.')
        elif pending and code_ok and time.time() > pending['code_expires_at']:
            form.code.errors.append('This code has expired. Please request a new code.')
        elif not code_ok:
            # Same message for a wrong code, an expired one and an email with no account.
            left = MAX_CODE_ATTEMPTS - attempts
            if left:
                form.code.errors.append(f'Wrong code. {left} attempt{"s" if left != 1 else ""} left.')
            else:
                form.code.errors.append('Wrong code. Please request a new code.')
        elif _is_breached_password(form.password.data):
            # The code stays valid so they can try another password.
            r.decr(attempts_key)
            form.password.errors.append(
                'This password has appeared in a data breach. Please choose a different one.'
            )
        else:
            user = db.session.get(User, pending['user_id'])
            if user is None or user.email != email:
                r.delete(_reset_key(email), attempts_key)
                session.pop('reset_email', None)
                flash('This reset link is no longer valid. Please start again.', 'error')
                return redirect(url_for('auth.forgot_password'))

            user.password_hash = password_hasher.hash(form.password.data)
            # Signs out every device, including "keep me signed in" cookies.
            user.session_version = (user.session_version or 0) + 1
            db.session.commit()

            r.delete(_reset_key(email), attempts_key, _reset_cooldown_key(email), f'login:failures:{user.id}')
            session.clear()
            flash('Password updated. Sign in with your new password.', 'success')
            return redirect(url_for('auth.login'))

    return render_template(
        'reset_password.html',
        form=form,
        resend_form=ResendForm(),
        email=email,
        cooldown=_reset_cooldown_remaining(email),
        minutes=CODE_TTL // 60,
    )


@bp.route('/forgot/resend', methods=['POST'])
@resets_open
@limiter.limit('5 per hour')
def forgot_resend():
    email = session.get('reset_email')
    if not email:
        return redirect(url_for('auth.forgot_password'))
    if not ResendForm().validate_on_submit():
        return redirect(url_for('auth.reset_password'))

    wait = _reset_cooldown_remaining(email)
    if wait:
        flash(f'Please wait {wait} seconds before requesting another code.', 'error')
    elif not _issue_reset_code(email):
        flash('Too many codes requested. Please try again later.', 'error')
    else:
        flash("If that email has an account, we've sent a new code.", 'success')
    return redirect(url_for('auth.reset_password'))
