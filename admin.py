"""Admin pages: dashboard, users, every mail (deleted and edited ones too), site settings, activity log."""
from datetime import datetime, timedelta, timezone
from functools import wraps
from types import SimpleNamespace

import cloudinary.exceptions
import cloudinary.uploader
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from PIL import Image
from sqlalchemy import func, or_

import access
import email_content
import security
import site_settings
from auth import MAX_LOGIN_FAILURES
from extensions import db
from forms import (AccessPassForm, AdminActionForm, BanForm, BlockIPForm, PassDaysForm, PauseContactForm,
                   SecuritySwitchesForm, SiteSettingsForm)
from mail import _check_image, as_utc
from models import AdminLog, Mail, MailRevision, SecurityEvent, User

bp = Blueprint('admin', __name__, url_prefix='/admin')

USERS_PER_PAGE = 50
LOG_PER_PAGE = 100


def admin_required(view):
    # Non-admins get "not found", so the admin pages don't advertise themselves.
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            abort(404)
        return view(*args, **kwargs)
    return wrapper


@bp.app_template_filter('admin_time')
def admin_time(value):
    if value is None:
        return ''
    value = as_utc(value)
    return f"{value:%b} {value.day}, {value.year} {value.strftime('%I').lstrip('0')}:{value:%M} {value:%p} UTC"


def _log(action, target=None, detail=None):
    db.session.add(AdminLog(admin_id=current_user.id, action=action,
                            target_user_id=target.id if target else None, detail=detail))


def _get_user(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    return user


def _protected(user, action):
    """The ADMIN_EMAIL account and your own account can't be banned or demoted."""
    if site_settings.is_first_admin(user):
        flash(f"The main admin account can't be {action}.", 'error')
        return True
    if user.id == current_user.id:
        flash("You can't do that to your own account.", 'error')
        return True
    return False


def _back_to_user(user):
    return redirect(url_for('admin.user_detail', user_id=user.id))


# ---------------------------------------------------------------- Dashboard

@bp.route('/')
@admin_required
def dashboard():
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    stats = {
        'users': User.query.count(),
        'new_users': User.query.filter(User.created_at >= week_ago).count(),
        'mails': Mail.query.filter(Mail.deleted_at.is_(None)).count(),
        'deleted_mails': Mail.query.filter(Mail.deleted_at.isnot(None)).count(),
        'banned': User.query.filter(User.banned_at.isnot(None)).count(),
        'admins': User.query.filter(User.is_admin.is_(True)).count(),
    }
    recent_users = User.query.order_by(User.created_at.desc()).limit(5).all()
    recent_log = AdminLog.query.order_by(AdminLog.id.desc()).limit(8).all()
    return render_template('admin/dashboard.html', stats=stats, recent_users=recent_users, recent_log=recent_log)


# ---------------------------------------------------------------- Users

@bp.route('/users')
@admin_required
def users():
    q = (request.args.get('q') or '').strip()[:100]
    page = max(request.args.get('page', 1, type=int), 1)
    mail_counts = (db.session.query(Mail.user_id, func.count(Mail.id).label('n'))
                   .group_by(Mail.user_id).subquery())
    query = (db.session.query(User, func.coalesce(mail_counts.c.n, 0))
             .outerjoin(mail_counts, mail_counts.c.user_id == User.id))
    if q:
        like = f"%{q.lower().replace('%', '').replace('_', '')}%"
        query = query.filter(or_(User.username_key.like(like), User.email.like(like)))
    total = query.count()
    rows = query.order_by(User.created_at.desc()).offset((page - 1) * USERS_PER_PAGE).limit(USERS_PER_PAGE).all()
    return render_template('admin/users.html', rows=rows, q=q, page=page, total=total, days_left=access.days_left,
                           pages=max(1, -(-total // USERS_PER_PAGE)))


@bp.route('/users/<int:user_id>')
@admin_required
def user_detail(user_id):
    user = _get_user(user_id)
    edit_counts = dict(db.session.query(MailRevision.mail_id, func.count(MailRevision.id))
                       .join(Mail).filter(Mail.user_id == user.id, MailRevision.kind.in_(('edit', 'content')))
                       .group_by(MailRevision.mail_id).all())
    mails = user.mails.order_by(Mail.sent_at.desc(), Mail.id.desc()).all()
    r = current_app.extensions['redis']
    failures_key = f'login:failures:{user.id}'
    locked_minutes = None
    if int(r.get(failures_key) or 0) >= MAX_LOGIN_FAILURES:
        locked_minutes = max(1, -(-r.ttl(failures_key) // 60))
    return render_template(
        'admin/user.html', user=user, mails=mails, edit_counts=edit_counts, locked_minutes=locked_minutes,
        access_form=_access_form(), days_left=access.days_left(user), login_paused=access.login_paused(),
        action_form=AdminActionForm(), ban_form=BanForm(),
        protected=site_settings.is_first_admin(user) or user.id == current_user.id,
        is_main_admin=site_settings.is_first_admin(user),
    )


@bp.route('/users/<int:user_id>/ban', methods=['POST'])
@admin_required
def ban_user(user_id):
    user = _get_user(user_id)
    form = BanForm()
    if not form.validate_on_submit():
        flash(form.reason.errors[0] if form.reason.errors else 'Please try again.', 'error')
        return _back_to_user(user)
    if _protected(user, 'banned'):
        return _back_to_user(user)
    user.banned_at = datetime.now(timezone.utc)
    user.ban_reason = form.reason.data or None
    _log('ban', user, form.reason.data or None)
    db.session.commit()
    flash(f'{user.username} is banned.', 'success')
    return _back_to_user(user)


@bp.route('/users/<int:user_id>/unban', methods=['POST'])
@admin_required
def unban_user(user_id):
    user = _get_user(user_id)
    if AdminActionForm().validate_on_submit() and user.banned_at:
        user.banned_at = None
        user.ban_reason = None
        _log('unban', user)
        db.session.commit()
        flash(f'{user.username} is unbanned.', 'success')
    return _back_to_user(user)


@bp.route('/users/<int:user_id>/make-admin', methods=['POST'])
@admin_required
def make_admin(user_id):
    user = _get_user(user_id)
    if not AdminActionForm().validate_on_submit():
        return _back_to_user(user)
    if user.banned_at:
        flash('Unban this account before making it an admin.', 'error')
    elif not user.is_admin:
        user.is_admin = True
        _log('make_admin', user)
        db.session.commit()
        flash(f'{user.username} is now an admin.', 'success')
    return _back_to_user(user)


@bp.route('/users/<int:user_id>/remove-admin', methods=['POST'])
@admin_required
def remove_admin(user_id):
    user = _get_user(user_id)
    if not AdminActionForm().validate_on_submit() or _protected(user, 'demoted'):
        return _back_to_user(user)
    if user.is_admin:
        user.is_admin = False
        _log('remove_admin', user)
        db.session.commit()
        flash(f'{user.username} is no longer an admin.', 'success')
    return _back_to_user(user)


@bp.route('/users/<int:user_id>/sign-out', methods=['POST'])
@admin_required
def sign_out_user(user_id):
    user = _get_user(user_id)
    if not AdminActionForm().validate_on_submit():
        return _back_to_user(user)
    if user.id == current_user.id:
        flash("Use Sign out in the menu to sign yourself out.", 'error')
        return _back_to_user(user)
    user.session_version = (user.session_version or 0) + 1
    _log('sign_out', user)
    db.session.commit()
    flash(f'{user.username} is signed out on every device.', 'success')
    return _back_to_user(user)


def _pass_choices():
    return [(d, f'{d} day{"s" if d != 1 else ""}') for d in site_settings.get_settings()['access_pass_days']]


def _access_form():
    form = AccessPassForm()
    form.days.choices = _pass_choices()
    return form


@bp.route('/users/<int:user_id>/access', methods=['POST'])
@admin_required
def give_access(user_id):
    user = _get_user(user_id)
    form = _access_form()
    # Only the pass lengths on the admin's list are accepted.
    if not form.validate_on_submit():
        flash('Pick one of the pass lengths.', 'error')
        return _back_to_user(user)
    had_pass = access.has_active_pass(user)
    access.give_pass(user, form.days.data)
    _log('change_access' if had_pass else 'grant_access', user, f'{form.days.data} days')
    db.session.commit()
    flash(f'{user.username} has access for {form.days.data} days, starting now.', 'success')
    return _back_to_user(user)


@bp.route('/users/<int:user_id>/access/revoke', methods=['POST'])
@admin_required
def revoke_access(user_id):
    user = _get_user(user_id)
    if AdminActionForm().validate_on_submit() and user.access_until:
        user.access_until = None
        _log('revoke_access', user)
        db.session.commit()
        flash(f"{user.username}'s access pass is revoked.", 'success')
    return _back_to_user(user)


@bp.route('/users/<int:user_id>/unlock', methods=['POST'])
@admin_required
def unlock_user(user_id):
    user = _get_user(user_id)
    if AdminActionForm().validate_on_submit():
        current_app.extensions['redis'].delete(f'login:failures:{user.id}')
        _log('unlock', user)
        db.session.commit()
        flash(f'{user.username} can sign in again.', 'success')
    return _back_to_user(user)


# ---------------------------------------------------------------- Mails

def _as_mail(snapshot, mail):
    """A past version of a mail, shaped like a Mail so the normal mail card can show it."""
    sent_at = snapshot.get('sent_at')
    return SimpleNamespace(
        id=mail.id,
        sender_name=snapshot.get('sender_name', ''),
        subject=snapshot.get('subject', ''),
        description=snapshot.get('description', ''),
        avatar_url=snapshot.get('avatar_url'),
        sent_at=datetime.fromisoformat(sent_at) if sent_at else mail.sent_at,
        is_unread=snapshot.get('is_unread', False),
        show_description=snapshot.get('show_description', False),
        email_content=snapshot.get('email_content'),
    )


def _render_admin_mail(mail, shown, revision=None):
    edits = [r for r in mail.revisions if r.kind in ('edit', 'content')]
    return render_template(
        'admin/mail.html',
        owner=mail.user,
        real_mail=mail,
        mail=shown,
        owner_name=mail.user.username,
        content=email_content.for_display(shown) if shown.email_content else None,
        revisions=list(reversed(mail.revisions)),
        edit_count=len(edits),
        revision=revision,
    )


@bp.route('/mails/<int:mail_id>')
@admin_required
def mail_view(mail_id):
    mail = db.session.get(Mail, mail_id)
    if mail is None:
        abort(404)
    return _render_admin_mail(mail, mail)


@bp.route('/mails/<int:mail_id>/history/<int:revision_id>')
@admin_required
def mail_revision(mail_id, revision_id):
    revision = db.session.get(MailRevision, revision_id)
    if revision is None or revision.mail_id != mail_id:
        abort(404)
    return _render_admin_mail(revision.mail, _as_mail(revision.snapshot, revision.mail), revision)


# ---------------------------------------------------------------- Settings

def _upload_logo(file_storage, folder='rockmail/brand'):
    result = cloudinary.uploader.upload(
        file_storage.stream,
        folder=folder,
        resource_type='image',
        transformation=[{'width': 480, 'crop': 'limit'}],
    )
    return result['secure_url'], result['public_id']


MIN_APP_ICON_PX = 192


def _upload_app_icon(file_storage):
    # Stored as uploaded; every size is cut from it by Cloudinary (see pwa.app_icons).
    result = cloudinary.uploader.upload(file_storage.stream, folder='rockmail/app-icon', resource_type='image')
    return result['public_id']


def _image_size(file_storage):
    try:
        with Image.open(file_storage.stream) as img:
            return img.size
    finally:
        file_storage.stream.seek(0)


def _render_settings(form, status=200):
    current = site_settings.get_settings()
    return render_template('admin/settings.html', form=form, logo_url=current['logo_url'],
                           auth_logo_url=current['auth_logo_url'], min_icon=MIN_APP_ICON_PX), status


@bp.route('/settings', methods=['GET', 'POST'])
@admin_required
def settings():
    current = site_settings.get_settings()
    form = SiteSettingsForm(data={'site_name': current['site_name']} if request.method == 'GET' else None)
    if not form.validate_on_submit():
        return _render_settings(form, 400 if request.method == 'POST' else 200)

    def picked(field):
        return field.data if field.data and field.data.filename else None

    logo, auth_logo, icon = picked(form.logo), picked(form.auth_logo), picked(form.app_icon)

    # Check every picture before uploading anything, so a bad one saves nothing.
    for field, file in ((form.logo, logo), (form.auth_logo, auth_logo)):
        if file and not _check_image(file):
            field.errors.append('That file is not a valid JPEG, PNG or WebP picture.')
    if icon:
        if not _check_image(icon):
            form.app_icon.errors.append('That file is not a valid JPEG, PNG or WebP picture.')
        elif min(_image_size(icon)) < MIN_APP_ICON_PX:
            form.app_icon.errors.append(
                f'The app icon must be at least {MIN_APP_ICON_PX}x{MIN_APP_ICON_PX} pixels (512x512 looks best).')
    if form.logo.errors or form.auth_logo.errors or form.app_icon.errors:
        return _render_settings(form, 400)

    changes = {'site_name': form.site_name.data}
    uploading = None
    try:
        if logo:
            uploading = form.logo
            changes['logo_url'], changes['logo_public_id'] = _upload_logo(logo)
        if auth_logo:
            uploading = form.auth_logo
            changes['auth_logo_url'], changes['auth_logo_public_id'] = _upload_logo(auth_logo, 'rockmail/brand-signin')
        if icon:
            uploading = form.app_icon
            changes['app_icon_public_id'] = _upload_app_icon(icon)
    except (cloudinary.exceptions.Error, OSError):
        current_app.logger.exception('Settings upload failed')
        uploading.errors.append("We couldn't upload the picture. Please try again.")
        return _render_settings(form, 502)
    if not logo and form.remove_logo.data:
        changes['logo_url'] = changes['logo_public_id'] = None
    if not auth_logo and form.remove_auth_logo.data:
        changes['auth_logo_url'] = changes['auth_logo_public_id'] = None
    if not icon and form.remove_app_icon.data:
        changes['app_icon_public_id'] = None

    notes = []
    if changes['site_name'] != current['site_name']:
        notes.append(f"name: {current['site_name']} -> {changes['site_name']}")
    if 'logo_url' in changes:
        notes.append('email logo removed' if changes['logo_url'] is None else 'new email logo')
    if 'auth_logo_url' in changes:
        notes.append('sign-in logo removed' if changes['auth_logo_url'] is None else 'new sign-in logo')
    if 'app_icon_public_id' in changes:
        notes.append('app icon back to default' if changes['app_icon_public_id'] is None else 'new app icon')
    site_settings.save_settings(**changes)
    if notes:
        _log('settings', detail='; '.join(notes)[:300])
        db.session.commit()
    flash('Settings saved.', 'success')
    return redirect(url_for('admin.settings'))


# ---------------------------------------------------------------- Security

def _render_security(switches_form=None, block_form=None, contact_form=None, days_form=None, status=200):
    settings = site_settings.get_settings()
    if switches_form is None:
        switches_form = SecuritySwitchesForm(data={k: settings[k] for k in (
            'maintenance_on', 'maintenance_message', 'registration_paused', 'resets_paused', 'login_paused')})
    if contact_form is None:
        contact_form = PauseContactForm(data={
            'contact_name': settings['pause_contact_name'],
            'contact_app': settings['pause_contact_app'],
            'contact_link': settings['pause_contact_link'],
        })
    pass_holders = (User.query.filter(User.access_until > datetime.now(timezone.utc), User.is_admin.is_(False))
                    .order_by(User.access_until).all())
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    top_ips = (db.session.query(SecurityEvent.ip, func.count(SecurityEvent.id).label('n'),
                                func.max(SecurityEvent.created_at))
               .filter(SecurityEvent.created_at >= since)
               .group_by(SecurityEvent.ip).order_by(func.count(SecurityEvent.id).desc()).limit(10).all())
    events = SecurityEvent.query.order_by(SecurityEvent.id.desc()).limit(50).all()
    blocks = security.active_blocks()
    return render_template(
        'admin/security.html',
        switches_form=switches_form,
        block_form=block_form or BlockIPForm(),
        action_form=AdminActionForm(),
        top_ips=top_ips,
        blocked_ips={b.ip for b in blocks},
        events=events,
        blocks=blocks,
        failed_24h=sum(n for _, n, _ in top_ips) if top_ips else 0,
        my_ip=security.client_ip(),
        contact_form=contact_form,
        days_form=days_form or PassDaysForm(),
        pass_days=settings['access_pass_days'],
        pass_holders=pass_holders,
    ), status


@bp.route('/security')
@admin_required
def security_page():
    security.prune_events()
    return _render_security()


@bp.route('/security/switches', methods=['POST'])
@admin_required
def security_switches():
    form = SecuritySwitchesForm()
    if not form.validate_on_submit():
        return _render_security(switches_form=form, status=400)
    before = site_settings.get_settings()
    new = {
        'maintenance_on': '1' if form.maintenance_on.data else '',
        'maintenance_message': form.maintenance_message.data or None,
        'registration_paused': '1' if form.registration_paused.data else '',
        'resets_paused': '1' if form.resets_paused.data else '',
        'login_paused': '1' if form.login_paused.data else '',
    }
    labels = {'maintenance_on': 'maintenance mode', 'registration_paused': 'sign-up pause',
              'resets_paused': 'password reset pause', 'login_paused': 'sign-in pause'}
    changes = [f"{label} {'on' if new[key] else 'off'}" for key, label in labels.items()
               if bool(new[key]) != before[key]]
    site_settings.save_settings(**new)
    if changes:
        _log('switches', detail=', '.join(changes))
        db.session.commit()
    flash('Saved.', 'success')
    return redirect(url_for('admin.security_page'))


@bp.route('/security/contact', methods=['POST'])
@admin_required
def security_contact():
    form = PauseContactForm()
    if not form.validate_on_submit():
        return _render_security(contact_form=form, status=400)
    site_settings.save_settings(
        pause_contact_name=form.contact_name.data or None,
        pause_contact_app=form.contact_app.data or None,
        pause_contact_link=form.contact_link.data or None,
    )
    detail = ' on '.join(x for x in (form.contact_name.data, form.contact_app.data) if x) or 'cleared'
    _log('pause_contact', detail=detail[:300])
    db.session.commit()
    flash('Contact details saved.', 'success')
    return redirect(url_for('admin.security_page'))


@bp.route('/security/pass-days', methods=['POST'])
@admin_required
def pass_days_add():
    form = PassDaysForm()
    if not form.validate_on_submit():
        return _render_security(days_form=form, status=400)
    days = site_settings.get_settings()['access_pass_days']
    if form.days.data in days:
        flash(f'{form.days.data} days is already on the list.', 'error')
    else:
        site_settings.save_settings(access_pass_days=','.join(str(d) for d in sorted(days + [form.days.data])))
        _log('pass_days', detail=f'added {form.days.data} days')
        db.session.commit()
        flash(f'{form.days.data} days added.', 'success')
    return redirect(url_for('admin.security_page'))


@bp.route('/security/pass-days/remove', methods=['POST'])
@admin_required
def pass_days_remove():
    days = site_settings.get_settings()['access_pass_days']
    value = request.form.get('days', type=int)
    if not AdminActionForm().validate_on_submit() or value not in days:
        return redirect(url_for('admin.security_page'))
    if len(days) == 1:
        flash('Keep at least one pass length.', 'error')
        return redirect(url_for('admin.security_page'))
    site_settings.save_settings(access_pass_days=','.join(str(d) for d in days if d != value))
    _log('pass_days', detail=f'removed {value} days')
    db.session.commit()
    flash(f'{value} days removed. Passes already given keep their end date.', 'success')
    return redirect(url_for('admin.security_page'))


@bp.route('/security/block', methods=['POST'])
@admin_required
def security_block():
    form = BlockIPForm()
    if not form.validate_on_submit():
        return _render_security(block_form=form, status=400)
    ip = security.normalize_ip(form.ip.data)
    if ip is None:
        form.ip.errors.append('Enter a single IP address, like 203.0.113.7.')
        return _render_security(block_form=form, status=400)
    if ip == security.normalize_ip(security.client_ip()):
        form.ip.errors.append("That's your own IP address. Blocking it would lock you out.")
        return _render_security(block_form=form, status=400)
    hours = int(form.duration.data)
    security.block_ip(ip, form.reason.data or None, hours, current_user.id)
    _log('block_ip', detail=f"{ip} ({dict(form.duration.choices)[form.duration.data]})"
         + (f': {form.reason.data}' if form.reason.data else ''))
    db.session.commit()
    flash(f'{ip} is blocked.', 'success')
    return redirect(url_for('admin.security_page'))


@bp.route('/security/unblock', methods=['POST'])
@admin_required
def security_unblock():
    ip = security.normalize_ip(request.form.get('ip'))
    if AdminActionForm().validate_on_submit() and ip:
        security.unblock_ip(ip)
        _log('unblock_ip', detail=ip)
        db.session.commit()
        flash(f'{ip} is unblocked.', 'success')
    return redirect(url_for('admin.security_page'))


# ---------------------------------------------------------------- Activity log

@bp.route('/log')
@admin_required
def activity_log():
    page = max(request.args.get('page', 1, type=int), 1)
    query = AdminLog.query.order_by(AdminLog.id.desc())
    total = query.count()
    entries = query.offset((page - 1) * LOG_PER_PAGE).limit(LOG_PER_PAGE).all()
    return render_template('admin/log.html', entries=entries, page=page,
                           pages=max(1, -(-total // LOG_PER_PAGE)))
