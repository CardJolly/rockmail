from datetime import datetime, timezone

from flask_login import UserMixin

from extensions import db, login_manager


def _utcnow():
    return datetime.now(timezone.utc)


@login_manager.user_loader
def load_user(user_id):
    # Session ids look like "5:2" (user 5, session version 2); older ones are just "5" (version 0).
    raw_id, _, raw_version = str(user_id).partition(':')
    if not raw_id.isdigit() or (raw_version and not raw_version.isdigit()):
        return None
    user = db.session.get(User, int(raw_id))
    if user is None or (user.session_version or 0) != int(raw_version or 0):
        return None
    return user


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), nullable=False)
    # Lowercased copy so "Jane" and "jane" can't both register.
    username_key = db.Column(db.String(20), unique=True, nullable=False, index=True)
    email = db.Column(db.String(254), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    email_verified_at = db.Column(db.DateTime(timezone=True), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    # Goes up on a password reset, which signs the account out on every device.
    session_version = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    is_admin = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    banned_at = db.Column(db.DateTime(timezone=True))
    ban_reason = db.Column(db.String(200))
    # While sign-in is paused, non-admins can only sign in until this time (an admin-given pass).
    access_until = db.Column(db.DateTime(timezone=True))

    mails = db.relationship('Mail', back_populates='user', cascade='all, delete-orphan', lazy='dynamic')

    def get_id(self):
        return f'{self.id}:{self.session_version or 0}'


class Mail(db.Model):
    __tablename__ = 'mails'
    __table_args__ = (db.Index('ix_mails_user_sent_at', 'user_id', 'sent_at'),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    sender_name = db.Column(db.String(60), nullable=False)
    subject = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500), nullable=False)
    avatar_url = db.Column(db.String(500))
    avatar_public_id = db.Column(db.String(255))
    sent_at = db.Column(db.DateTime(timezone=True), nullable=False)
    is_unread = db.Column(db.Boolean, nullable=False, default=False)
    # Off: the description shows only in the inbox list, not on the mail's own page.
    show_description = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Edited parts of the email body (order, event, tickets, payment); empty means the defaults.
    email_content = db.Column(db.JSON)
    # Deleting only hides a mail from its owner; admins still see it.
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    user = db.relationship('User', back_populates='mails')
    revisions = db.relationship('MailRevision', back_populates='mail', cascade='all, delete-orphan',
                                order_by='MailRevision.id')

    def snapshot(self):
        """Everything about the mail as it is now, for its history."""
        def iso(value):
            if value is None:
                return None
            value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
            return value.isoformat()
        return {
            'sender_name': self.sender_name,
            'subject': self.subject,
            'description': self.description,
            'avatar_url': self.avatar_url,
            'sent_at': iso(self.sent_at),
            'is_unread': self.is_unread,
            'show_description': self.show_description,
            'email_content': self.email_content,
        }


class MailRevision(db.Model):
    """One entry in a mail's history. For edits, snapshot is the mail just before the change."""
    __tablename__ = 'mail_revisions'

    id = db.Column(db.Integer, primary_key=True)
    mail_id = db.Column(db.Integer, db.ForeignKey('mails.id', ondelete='CASCADE'), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)  # edit, content, deleted, restored
    snapshot = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    mail = db.relationship('Mail', back_populates='revisions')


class SiteSetting(db.Model):
    __tablename__ = 'site_settings'

    key = db.Column(db.String(50), primary_key=True)
    value = db.Column(db.Text)


class AdminLog(db.Model):
    __tablename__ = 'admin_log'

    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
    action = db.Column(db.String(40), nullable=False)
    target_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
    detail = db.Column(db.String(300))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, index=True)

    admin = db.relationship('User', foreign_keys=[admin_id])
    target = db.relationship('User', foreign_keys=[target_user_id])


class SecurityEvent(db.Model):
    """A failed sign-in, shown to admins on the Security page."""
    __tablename__ = 'security_events'

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False)  # wrong_password, unknown_account, locked
    ip = db.Column(db.String(45), nullable=False, index=True)
    identifier = db.Column(db.String(100))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, index=True)


class BlockedIP(db.Model):
    __tablename__ = 'blocked_ips'

    ip = db.Column(db.String(45), primary_key=True)
    reason = db.Column(db.String(200))
    expires_at = db.Column(db.DateTime(timezone=True))  # None = until unblocked
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
