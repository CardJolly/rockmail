from datetime import datetime, timezone

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileSize
from wtforms import (BooleanField, DateTimeLocalField, DecimalField, FieldList, Form, FormField, HiddenField,
                     IntegerField, PasswordField, SelectField, StringField, TextAreaField)
from wtforms.validators import DataRequired, Email, EqualTo, InputRequired, Length, NumberRange, Regexp, ValidationError

from email_content import CURRENCIES, DEFAULT_TICKET_TITLE, DEFAULTS, EVENT_TIME_FORMAT, MAX_TICKETS

MAX_PICTURE_BYTES = 2 * 1024 * 1024


def _strip(value):
    return value.strip() if isinstance(value, str) else value


def _normalize_email(value):
    return value.strip().lower() if isinstance(value, str) else value


class RegisterForm(FlaskForm):
    username = StringField('Username', filters=[_strip], validators=[
        DataRequired(message='Enter a username.'),
        Length(min=3, max=20, message='Username must be 3 to 20 characters.'),
        Regexp(r'^[A-Za-z0-9_]+$', message='Use only letters, numbers and underscores.'),
    ])
    email = StringField('Email', filters=[_normalize_email], validators=[
        DataRequired(message='Enter your email address.'),
        Length(max=254),
        # check_deliverability looks up the domain's mail server, so made-up domains fail.
        Email(message='Enter a valid email address.', check_deliverability=True),
    ])
    password = PasswordField('Password', validators=[
        DataRequired(message='Enter a password.'),
        Length(min=10, max=128, message='Password must be 10 to 128 characters.'),
    ])
    confirm_password = PasswordField('Confirm password', validators=[
        DataRequired(message='Confirm your password.'),
        EqualTo('password', message='Passwords do not match.'),
    ])
    # Honeypot: hidden from people, filled in by bots.
    website = StringField('Website')


class LoginForm(FlaskForm):
    identifier = StringField('Username or email', filters=[_strip], validators=[
        DataRequired(message='Enter your username or email.'),
        Length(max=254),
    ])
    password = PasswordField('Password', validators=[
        DataRequired(message='Enter your password.'),
        Length(max=128),
    ])
    remember = BooleanField('Keep me signed in')
    website = StringField('Website')


class VerifyForm(FlaskForm):
    code = StringField('Verification code', filters=[_strip], validators=[
        DataRequired(message='Enter the 6-digit code.'),
        Regexp(r'^\d{6}$', message='Enter the 6-digit code.'),
    ])


class ResendForm(FlaskForm):
    pass


class ForgotPasswordForm(FlaskForm):
    email = StringField('Email', filters=[_normalize_email], validators=[
        DataRequired(message='Enter your email address.'),
        Length(max=254),
        Email(message='Enter a valid email address.'),
    ])
    # Honeypot: hidden from people, filled in by bots.
    website = StringField('Website')


class ResetPasswordForm(FlaskForm):
    code = StringField('Code from the email', filters=[_strip], validators=[
        DataRequired(message='Enter the 6-digit code.'),
        Regexp(r'^\d{6}$', message='Enter the 6-digit code.'),
    ])
    password = PasswordField('New password', validators=[
        DataRequired(message='Enter a new password.'),
        Length(min=10, max=128, message='Password must be 10 to 128 characters.'),
    ])
    confirm_password = PasswordField('Confirm new password', validators=[
        DataRequired(message='Confirm your new password.'),
        EqualTo('password', message='Passwords do not match.'),
    ])


class ComposeForm(FlaskForm):
    sender_name = StringField('Sender', filters=[_strip], validators=[
        DataRequired(message='Enter the sender name.'),
        Length(max=60, message='Sender name can be at most 60 characters.'),
    ])
    subject = StringField('Subject', filters=[_strip], validators=[
        DataRequired(message='Enter a subject.'),
        Length(max=120, message='Subject can be at most 120 characters.'),
    ])
    description = TextAreaField('Description', filters=[_strip], validators=[
        DataRequired(message='Enter a description.'),
        Length(max=500, message='Description can be at most 500 characters.'),
    ])
    picture = FileField('Picture', validators=[
        FileAllowed(['jpg', 'jpeg', 'png', 'webp'], 'Only JPEG, PNG or WebP pictures.'),
        FileSize(max_size=MAX_PICTURE_BYTES, message='Picture must be 2 MB or smaller.'),
    ])
    # Filled by the browser with the picked local date and time converted to UTC (ISO 8601).
    sent_at = HiddenField(validators=[DataRequired(message='Pick a date and time.')])
    is_unread = BooleanField('Mark as unread')
    show_description = BooleanField('Show description')
    # Edit only: drop the mail's current picture and go back to the coloured letter.
    remove_picture = BooleanField()

    def validate_sent_at(self, field):
        try:
            value = datetime.fromisoformat(field.data.replace('Z', '+00:00'))
        except ValueError:
            raise ValidationError('Pick a valid date and time.')
        if value.tzinfo is None or not 2000 <= value.year <= 2100:
            raise ValidationError('Pick a valid date and time.')
        field.parsed = value.astimezone(timezone.utc)


class TicketForm(Form):
    # A plain Form: the outer EmailContentForm already carries the CSRF token.
    title = StringField('Ticket title', default=DEFAULT_TICKET_TITLE, filters=[_strip], validators=[
        DataRequired(message='Enter the ticket title.'),
        Length(max=80, message='Ticket title can be at most 80 characters.'),
    ])
    section = StringField('Section', filters=[_strip], validators=[
        DataRequired(message='Enter the section.'), Length(max=12, message='At most 12 characters.'),
    ])
    row = StringField('Row', filters=[_strip], validators=[
        DataRequired(message='Enter the row.'), Length(max=12, message='At most 12 characters.'),
    ])
    seat = StringField('Seat', filters=[_strip], validators=[
        DataRequired(message='Enter the seat.'), Length(max=12, message='At most 12 characters.'),
    ])


class EmailContentForm(FlaskForm):
    order_number = StringField('Order number', filters=[_strip], validators=[
        DataRequired(message='Enter the order number.'),
        Length(max=30, message='Order number can be at most 30 characters.'),
    ])
    event_photo = FileField('Event photo', validators=[
        FileAllowed(['jpg', 'jpeg', 'png', 'webp'], 'Only JPEG, PNG or WebP pictures.'),
        FileSize(max_size=MAX_PICTURE_BYTES, message='Picture must be 2 MB or smaller.'),
    ])
    # Go back to the default event photo.
    remove_event_photo = BooleanField()
    event_title = StringField('Event name', filters=[_strip], validators=[
        DataRequired(message='Enter the event name.'),
        Length(max=80, message='Event name can be at most 80 characters.'),
    ])
    event_venue = TextAreaField('Venue', filters=[_strip], validators=[
        DataRequired(message='Enter the venue.'),
        Length(max=120, message='Venue can be at most 120 characters.'),
    ])
    event_at = DateTimeLocalField('Date and time', format=EVENT_TIME_FORMAT, validators=[
        InputRequired(message='Pick the event date and time.'),
    ])
    ticket_label = StringField('Ticket label', default=DEFAULTS['ticket_label'], filters=[_strip], validators=[
        DataRequired(message='Enter the ticket label.'),
        Length(max=40, message='Ticket label can be at most 40 characters.'),
    ])
    # Anything past MAX_TICKETS in the request is dropped by WTForms.
    tickets = FieldList(FormField(TicketForm), min_entries=1, max_entries=MAX_TICKETS)
    seating = StringField('Seating description', default=DEFAULTS['seating'], filters=[_strip], validators=[
        DataRequired(message='Enter the seating description.'),
        Length(max=80, message='Seating description can be at most 80 characters.'),
    ])
    currency = SelectField('Currency', default=DEFAULTS['currency'],
                           choices=[(code, label) for code, (label, _, _) in CURRENCIES.items()])
    price = DecimalField('Price per ticket', places=2, validators=[
        InputRequired(message='Enter the price per ticket.'),
        NumberRange(min=0, max=999999.99, message='Enter a price from 0 to 999,999.99.'),
    ])

    def validate_event_at(self, field):
        if field.data and not 2000 <= field.data.year <= 2100:
            raise ValidationError('Pick a valid date and time.')


class AdminActionForm(FlaskForm):
    """Ban, unban, make admin and the like: just the CSRF token."""


class BanForm(FlaskForm):
    reason = StringField('Reason (optional)', filters=[_strip], validators=[
        Length(max=200, message='Reason can be at most 200 characters.'),
    ])


class SiteSettingsForm(FlaskForm):
    site_name = StringField('Site name', filters=[_strip], validators=[
        DataRequired(message='Enter the site name.'),
        Length(max=40, message='Site name can be at most 40 characters.'),
    ])
    # Shown inside every email on the mail page.
    logo = FileField('Email logo', validators=[
        FileAllowed(['jpg', 'jpeg', 'png', 'webp'], 'Only JPEG, PNG or WebP pictures.'),
        FileSize(max_size=MAX_PICTURE_BYTES, message='Logo must be 2 MB or smaller.'),
    ])
    remove_logo = BooleanField()
    # Shown above the sign-in and register forms.
    auth_logo = FileField('Sign-in page logo', validators=[
        FileAllowed(['jpg', 'jpeg', 'png', 'webp'], 'Only JPEG, PNG or WebP pictures.'),
        FileSize(max_size=MAX_PICTURE_BYTES, message='Logo must be 2 MB or smaller.'),
    ])
    remove_auth_logo = BooleanField()
    app_icon = FileField('App icon', validators=[
        FileAllowed(['jpg', 'jpeg', 'png', 'webp'], 'Only JPEG, PNG or WebP pictures.'),
        FileSize(max_size=MAX_PICTURE_BYTES, message='App icon must be 2 MB or smaller.'),
    ])
    remove_app_icon = BooleanField()


class SecuritySwitchesForm(FlaskForm):
    maintenance_on = BooleanField('Maintenance mode')
    maintenance_message = TextAreaField('Message for visitors', filters=[_strip], validators=[
        Length(max=300, message='Message can be at most 300 characters.'),
    ])
    registration_paused = BooleanField('Pause new sign-ups')
    resets_paused = BooleanField('Pause password resets')
    login_paused = BooleanField('Pause sign-in')


class PauseContactForm(FlaskForm):
    contact_name = StringField('Contact name', filters=[_strip], validators=[
        Length(max=40, message='Contact name can be at most 40 characters.'),
    ])
    contact_app = StringField('Contact app', filters=[_strip], validators=[
        Length(max=40, message='Contact app can be at most 40 characters.'),
    ])
    contact_link = StringField('Link (optional)', filters=[_strip], validators=[
        Length(max=200, message='Link can be at most 200 characters.'),
        Regexp(r'^(https?://\S+)?$', message='Enter a full link starting with https://, or leave it empty.'),
    ])


class PassDaysForm(FlaskForm):
    days = IntegerField('Days', validators=[
        InputRequired(message='Enter a number of days.'),
        NumberRange(min=1, max=365, message='Pick from 1 to 365 days.'),
    ])


class AccessPassForm(FlaskForm):
    # Choices are the admin's pass lengths, filled in by the view.
    days = SelectField('Pass length', coerce=int, choices=[])


BLOCK_DURATIONS = [('1', '1 hour'), ('24', '24 hours'), ('168', '7 days'), ('0', 'Until I unblock it')]


class BlockIPForm(FlaskForm):
    ip = StringField('IP address', filters=[_strip], validators=[
        DataRequired(message='Enter an IP address.'), Length(max=45),
    ])
    duration = SelectField('For', choices=BLOCK_DURATIONS, default='24')
    reason = StringField('Reason (optional)', filters=[_strip], validators=[
        Length(max=200, message='Reason can be at most 200 characters.'),
    ])
