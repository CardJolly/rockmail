import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from decimal import Decimal

import cloudinary.exceptions
import cloudinary.uploader
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from PIL import Image, UnidentifiedImageError

import email_content
from extensions import db, limiter
from forms import ComposeForm, EmailContentForm
from models import Mail, MailRevision

bp = Blueprint('mail', __name__)

UNDO_SECONDS = 30
MAX_BULK_IDS = 500
ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP'}
MAX_IMAGE_PIXELS = 20_000_000
AVATAR_COLORS = ['#e94b78', '#f5a623', '#3366ff', '#00a86b', '#cc0000', '#8e44ad', '#16a085', '#d35400']


def as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@bp.app_template_filter('avatar_color')
def avatar_color(name):
    digest = hashlib.sha256(name.strip().lower().encode()).digest()
    return AVATAR_COLORS[digest[0] % len(AVATAR_COLORS)]


@bp.app_template_filter('initial')
def initial(name):
    for char in name:
        if char.isalnum():
            return char.upper()
    return '?'


@bp.app_template_filter('iso_utc')
def iso_utc(value):
    return as_utc(value).isoformat()


@bp.app_template_filter('mail_when')
def mail_when(value):
    # Server-side fallback (UTC); the browser rewrites it in the visitor's own time zone.
    value = as_utc(value)
    if value.date() == datetime.now(timezone.utc).date():
        return f"{value.strftime('%I').lstrip('0')}:{value:%M} {value:%p}"
    return f'{value:%b} {value.day}'


def _check_image(file_storage):
    try:
        with Image.open(file_storage.stream) as img:
            image_format = img.format
            width, height = img.size
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return False
    finally:
        file_storage.stream.seek(0)
    return image_format in ALLOWED_IMAGE_FORMATS and width * height <= MAX_IMAGE_PIXELS


def _upload_avatar(file_storage):
    result = cloudinary.uploader.upload(
        file_storage.stream,
        folder='rockmail/avatars',
        resource_type='image',
        transformation=[{'width': 128, 'height': 128, 'crop': 'fill', 'gravity': 'auto'}],
    )
    return result['secure_url'], result['public_id']


def _upload_event_photo(file_storage):
    result = cloudinary.uploader.upload(
        file_storage.stream,
        folder='rockmail/events',
        resource_type='image',
        transformation=[{'width': 640, 'crop': 'limit'}],
    )
    return result['secure_url'], result['public_id']


def _redis():
    return current_app.extensions['redis']


def _undo_key(token):
    return f'undo:mails:{current_user.id}:{token}'


def _get_own_mail(mail_id):
    mail = db.session.get(Mail, mail_id)
    if mail is None or mail.user_id != current_user.id or mail.deleted_at is not None:
        abort(404)
    return mail


def _record(mail, kind):
    """Save the mail as it is now into its history (before an edit, or at delete/restore)."""
    db.session.add(MailRevision(mail_id=mail.id, kind=kind, snapshot=mail.snapshot()))


def _render_inbox(form, compose_open=False, status=200, edit_mail=None):
    mails = (current_user.mails.filter(Mail.deleted_at.is_(None))
             .order_by(Mail.sent_at.desc(), Mail.id.desc()).all())
    return render_template(
        'search_bar.html',
        mails=mails,
        compose_form=form,
        compose_open=compose_open,
        edit_mail=edit_mail,
        undo=session.pop('undo', None),
    ), status


def _picture_from_form(form):
    """Upload the picked picture. Returns (url, public_id, error_status); all None when no picture was picked."""
    picture = form.picture.data
    if not (picture and picture.filename):
        return None, None, None
    if not _check_image(picture):
        form.picture.errors.append('That file is not a valid JPEG, PNG or WebP picture.')
        return None, None, 400
    try:
        url, public_id = _upload_avatar(picture)
    except (cloudinary.exceptions.Error, OSError):
        current_app.logger.exception('Cloudinary upload failed')
        form.picture.errors.append("We couldn't upload the picture. Please try again.")
        return None, None, 502
    return url, public_id, None


def _compose_limit_key():
    return f'compose:user:{getattr(current_user, "id", None)}'


def _selected_ids():
    ids = []
    for raw in request.form.getlist('ids')[:MAX_BULK_IDS]:
        if raw.isdigit():
            ids.append(int(raw))
    return ids


def _own_mails(ids):
    if not ids:
        return []
    return Mail.query.filter(Mail.user_id == current_user.id, Mail.id.in_(ids), Mail.deleted_at.is_(None)).all()


def _delete_with_undo(mails):
    """Hide the mails from their owner. Nothing is erased: admins still see them, and Undo un-hides them."""
    now = datetime.now(timezone.utc)
    for m in mails:
        m.deleted_at = now
        _record(m, 'deleted')
    db.session.commit()
    token = secrets.token_urlsafe(9)
    _redis().set(_undo_key(token), json.dumps([m.id for m in mails]), ex=UNDO_SECONDS)
    session['undo'] = {'token': token, 'count': len(mails)}


@bp.route('/')
@login_required
def index():
    return _render_inbox(ComposeForm())


@bp.route('/compose', methods=['POST'])
@login_required
@limiter.limit('30 per hour', key_func=_compose_limit_key)
def compose():
    form = ComposeForm()
    if not form.validate_on_submit():
        return _render_inbox(form, compose_open=True, status=400)

    avatar_url, avatar_public_id, error_status = _picture_from_form(form)
    if error_status:
        return _render_inbox(form, compose_open=True, status=error_status)

    db.session.add(Mail(
        user_id=current_user.id,
        sender_name=form.sender_name.data,
        subject=form.subject.data,
        description=form.description.data,
        avatar_url=avatar_url,
        avatar_public_id=avatar_public_id,
        sent_at=form.sent_at.parsed,
        is_unread=form.is_unread.data,
        show_description=form.show_description.data,
    ))
    db.session.commit()
    return redirect(url_for('mail.index'))


@bp.route('/mail/<int:mail_id>/edit', methods=['POST'])
@login_required
@limiter.limit('60 per hour', key_func=lambda: f'edit:user:{getattr(current_user, "id", None)}')
def edit_mail(mail_id):
    mail = _get_own_mail(mail_id)
    form = ComposeForm()
    if not form.validate_on_submit():
        return _render_inbox(form, compose_open=True, status=400, edit_mail=mail)

    new_url, new_public_id, error_status = _picture_from_form(form)
    if error_status:
        return _render_inbox(form, compose_open=True, status=error_status, edit_mail=mail)

    _record(mail, 'edit')
    # Old pictures stay in Cloudinary so the mail's history can still show them.
    if new_url:
        mail.avatar_url, mail.avatar_public_id = new_url, new_public_id
    elif form.remove_picture.data:
        mail.avatar_url = mail.avatar_public_id = None

    mail.sender_name = form.sender_name.data
    mail.subject = form.subject.data
    mail.description = form.description.data
    mail.sent_at = form.sent_at.parsed
    mail.is_unread = form.is_unread.data
    mail.show_description = form.show_description.data
    db.session.commit()
    return redirect(url_for('mail.index'))


def _render_mail(mail, form=None, sheet_open=False, status=200):
    saved = bool(mail.email_content)
    data = email_content.stored(mail) if saved else None
    if form is None:
        if saved:
            form_data = dict(data, price=email_content.to_decimal(data['price']))
            try:
                form_data['event_at'] = datetime.strptime(data['event_at'], email_content.EVENT_TIME_FORMAT)
            except (TypeError, ValueError):
                form_data['event_at'] = None
            form = EmailContentForm(data=form_data)
        else:
            # Nothing added yet: an empty form apart from its built-in defaults.
            form = EmailContentForm()
    return render_template(
        'mail_detail.html',
        mail=mail,
        content=email_content.for_display(mail) if saved else None,
        content_form=form,
        content_open=sheet_open,
        max_tickets=email_content.MAX_TICKETS,
        saved_event_photo=data['event_photo_url'] if saved else None,
    ), status


@bp.route('/mail/<int:mail_id>')
@login_required
def mail_detail(mail_id):
    mail = _get_own_mail(mail_id)
    if mail.is_unread:
        mail.is_unread = False
        db.session.commit()
    return _render_mail(mail)


@bp.route('/mail/<int:mail_id>/content', methods=['POST'])
@login_required
@limiter.limit('60 per hour', key_func=lambda: f'content:user:{getattr(current_user, "id", None)}')
def edit_content(mail_id):
    mail = _get_own_mail(mail_id)
    form = EmailContentForm()
    if not form.validate_on_submit():
        return _render_mail(mail, form, sheet_open=True, status=400)

    current = email_content.stored(mail)
    photo_url, photo_public_id = current['event_photo_url'], current['event_photo_public_id']
    photo = form.event_photo.data
    if photo and photo.filename:
        if not _check_image(photo):
            form.event_photo.errors.append('That file is not a valid JPEG, PNG or WebP picture.')
            return _render_mail(mail, form, sheet_open=True, status=400)
        try:
            new_url, new_public_id = _upload_event_photo(photo)
        except (cloudinary.exceptions.Error, OSError):
            current_app.logger.exception('Cloudinary upload failed')
            form.event_photo.errors.append("We couldn't upload the photo. Please try again.")
            return _render_mail(mail, form, sheet_open=True, status=502)
        photo_url, photo_public_id = new_url, new_public_id
    elif form.remove_event_photo.data:
        photo_url = photo_public_id = None

    _record(mail, 'content')
    # A new dict (not an in-place change) so SQLAlchemy sees the JSON column changed.
    mail.email_content = {
        'order_number': form.order_number.data,
        'event_title': form.event_title.data,
        'event_venue': form.event_venue.data.replace('\r\n', '\n'),
        'event_at': form.event_at.data.strftime(email_content.EVENT_TIME_FORMAT),
        'event_photo_url': photo_url,
        'event_photo_public_id': photo_public_id,
        'ticket_label': form.ticket_label.data,
        'tickets': [{k: t.form[k].data for k in ('title', 'section', 'row', 'seat')} for t in form.tickets],
        'seating': form.seating.data,
        'currency': form.currency.data,
        'price': str(form.price.data.quantize(Decimal('0.01'))),
    }
    db.session.commit()
    return redirect(url_for('mail.mail_detail', mail_id=mail.id))


@bp.route('/mail/<int:mail_id>/unread', methods=['POST'])
@login_required
def mark_unread(mail_id):
    mail = _get_own_mail(mail_id)
    mail.is_unread = True
    db.session.commit()
    return redirect(url_for('mail.index'))


@bp.route('/mail/<int:mail_id>/delete', methods=['POST'])
@login_required
def delete_mail(mail_id):
    _delete_with_undo([_get_own_mail(mail_id)])
    return redirect(url_for('mail.index'))


@bp.route('/mail/bulk/delete', methods=['POST'])
@login_required
def bulk_delete():
    mails = _own_mails(_selected_ids())
    if mails:
        _delete_with_undo(mails)
    return redirect(url_for('mail.index'))


@bp.route('/mail/bulk/mark', methods=['POST'])
@login_required
def bulk_mark():
    action = request.form.get('action')
    if action in ('read', 'unread'):
        for m in _own_mails(_selected_ids()):
            m.is_unread = action == 'unread'
        db.session.commit()
    return redirect(url_for('mail.index'))


@bp.route('/mail/restore/<token>', methods=['POST'])
@login_required
def restore_mails(token):
    raw = _redis().getdel(_undo_key(token))
    if raw is None:
        flash('Too late to undo. The emails were already deleted.', 'error')
        return redirect(url_for('mail.index'))

    ids = [i for i in json.loads(raw) if isinstance(i, int)]
    mails = Mail.query.filter(Mail.user_id == current_user.id, Mail.id.in_(ids),
                              Mail.deleted_at.isnot(None)).all() if ids else []
    for m in mails:
        m.deleted_at = None
        _record(m, 'restored')
    db.session.commit()
    return redirect(url_for('mail.index'))
