import os
from datetime import timedelta

import cloudinary
import redis
import resend
from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix

import access
import models  # noqa: F401  (registers the tables for create_all)
import security
import site_settings
from admin import bp as admin_bp
from auth import bp as auth_bp, sign_out
from extensions import csrf, db, limiter, login_manager
from mail import bp as mail_bp
from pwa import bp as pwa_bp

load_dotenv()


def _database_url():
    url = os.environ.get('DATABASE_URL', 'sqlite:///rockmail.db')
    # Railway gives postgres:// or postgresql://; tell SQLAlchemy to use the psycopg (v3) driver.
    for prefix in ('postgres://', 'postgresql://'):
        if url.startswith(prefix):
            return 'postgresql+psycopg://' + url[len(prefix):]
    return url


# create_all() makes missing tables but never changes existing ones, so new columns are added here.
NEW_COLUMNS = {
    'mails': {
        'show_description': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'email_content': 'JSON',
        'deleted_at': 'TIMESTAMP WITH TIME ZONE',
    },
    'users': {
        'session_version': 'INTEGER NOT NULL DEFAULT 0',
        'is_admin': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'banned_at': 'TIMESTAMP WITH TIME ZONE',
        'ban_reason': 'VARCHAR(200)',
        'access_until': 'TIMESTAMP WITH TIME ZONE',
    },
}


def _add_missing_columns():
    inspector = db.inspect(db.engine)
    for table, columns in NEW_COLUMNS.items():
        existing = {c['name'] for c in inspector.get_columns(table)}
        for name, definition in columns.items():
            if name not in existing:
                with db.engine.begin() as conn:
                    conn.execute(db.text(f'ALTER TABLE {table} ADD COLUMN {name} {definition}'))


def _ensure_first_admin():
    email = site_settings.first_admin_email()
    if not email:
        return
    user = models.User.query.filter_by(email=email).first()
    if user and (not user.is_admin or user.banned_at):
        user.is_admin = True
        user.banned_at = None
        user.ban_reason = None
        db.session.commit()


def create_app():
    app = Flask(__name__)
    secure_cookies = os.environ.get('SESSION_COOKIE_SECURE') == '1'
    app.config.update(
        SECRET_KEY=os.environ['SECRET_KEY'],
        SQLALCHEMY_DATABASE_URI=_database_url(),
        RATELIMIT_STORAGE_URI=os.environ['REDIS_URL'],
        RESEND_FROM_EMAIL=os.environ['RESEND_FROM_EMAIL'],
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=secure_cookies,
        REMEMBER_COOKIE_DURATION=timedelta(days=30),
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE='Lax',
        REMEMBER_COOKIE_SECURE=secure_cookies,
        # Room for a 2 MB picture plus the rest of the compose form.
        MAX_CONTENT_LENGTH=3 * 1024 * 1024,
    )

    # Behind a host like Railway, set TRUST_PROXY_HOPS=1 so rate limits see the real visitor IP.
    proxy_hops = int(os.environ.get('TRUST_PROXY_HOPS', '0'))
    if proxy_hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxy_hops, x_proto=proxy_hops)

    resend.api_key = os.environ['RESEND_API_KEY']
    cloudinary.config(
        cloud_name=os.environ['CLOUDINARY_CLOUD_NAME'],
        api_key=os.environ['CLOUDINARY_API_KEY'],
        api_secret=os.environ['CLOUDINARY_API_SECRET'],
        secure=True,
    )
    app.extensions['redis'] = redis.from_url(os.environ['REDIS_URL'], decode_responses=True)

    db.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)
    app.register_blueprint(auth_bp)
    app.register_blueprint(mail_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(pwa_bp)

    # Pages a non-admin can still reach during maintenance, so admins can sign in.
    # The app files (manifest, service worker, offline page, icon) stay reachable too, so installs keep working.
    MAINTENANCE_OPEN = {'auth.login', 'auth.logout', 'pwa.manifest', 'pwa.service_worker', 'pwa.offline', 'pwa.favicon'}

    @app.before_request
    def guard_requests():
        if request.endpoint == 'static':
            return None

        if security.is_blocked(security.client_ip()):
            return render_template('blocked.html'), 403

        if current_user.is_authenticated and current_user.banned_at:
            sign_out()
            flash('This account has been suspended.', 'error')
            return redirect(url_for('auth.login'))

        # Sign-in paused: anyone signed in without admin rights or an active pass is signed out.
        if current_user.is_authenticated and not access.may_sign_in(current_user):
            sign_out()
            flash('paused', access.PAUSED_FLASH)
            return redirect(url_for('auth.login'))

        settings = site_settings.get_settings()
        is_admin = current_user.is_authenticated and current_user.is_admin
        if settings['maintenance_on'] and not is_admin and request.endpoint not in MAINTENANCE_OPEN:
            return render_template('maintenance.html', message=settings['maintenance_message']), 503
        return None

    def _back_to_page():
        if request.endpoint == 'auth.resend_code':
            return redirect(url_for('auth.verify'))
        if request.endpoint == 'auth.forgot_resend':
            return redirect(url_for('auth.reset_password'))
        if request.endpoint in ('auth.logout', 'mail.compose'):
            return redirect(url_for('mail.index'))
        return redirect(request.full_path if request.query_string else request.path)

    @app.errorhandler(429)
    def rate_limited(_error):
        flash('Too many attempts. Please wait a while and try again.', 'error')
        return _back_to_page()

    @app.errorhandler(CSRFError)
    def csrf_failed(_error):
        flash('Your session expired. Please try again.', 'error')
        return _back_to_page()

    @app.context_processor
    def inject_branding():
        settings = site_settings.get_settings()
        return {
            'site_name': settings['site_name'],
            'brand_logo_url': settings['logo_url'],        # inside emails on the mail page
            'auth_logo_url': settings['auth_logo_url'],    # above the sign-in and register forms
            'maintenance_on': settings['maintenance_on'],
            'pause_contact': {
                'name': settings['pause_contact_name'],
                'app': settings['pause_contact_app'],
                'link': settings['pause_contact_link'],
            },
            'access_days_left': access.days_left,
        }

    @app.errorhandler(413)
    def too_large(_error):
        flash('That upload is too large. Pictures must be 2 MB or smaller.', 'error')
        return _back_to_page()

    with app.app_context():
        db.create_all()
        _add_missing_columns()
        _ensure_first_admin()
        security.sync_block_cache()
        # gunicorn --preload runs this once and then forks workers; each worker must open its own
        # database connections, so close the ones used for the startup jobs.
        db.engine.dispose()

    return app


app = create_app()

if __name__ == '__main__':
    app.run(debug=True)
