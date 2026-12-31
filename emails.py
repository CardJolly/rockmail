import requests
import resend
from flask import current_app, render_template

from site_settings import site_name


class EmailSendError(Exception):
    pass


def send_password_reset_code(to_email, username, code, minutes):
    try:
        resend.Emails.send({
            'from': current_app.config['RESEND_FROM_EMAIL'],
            'to': [to_email],
            'subject': f'{code} is your {site_name()} password reset code',
            'html': render_template(
                'emails/verification_code.html', username=username, code=code, minutes=minutes,
                intro=f'Use this code to reset your {site_name()} password:',
                footer="If you didn't ask to reset your password, you can ignore this email. Your password won't change.",
            ),
            'text': (
                f'Hi {username},\n\n'
                f'Your {site_name()} password reset code is {code}. It expires in {minutes} minutes.\n\n'
                "If you didn't ask to reset your password, you can ignore this email. Your password won't change."
            ),
        })
    except (resend.exceptions.ResendError, requests.RequestException) as exc:
        current_app.logger.exception('Sending password reset email failed')
        raise EmailSendError from exc


def send_verification_code(to_email, username, code, minutes):
    try:
        resend.Emails.send({
            'from': current_app.config['RESEND_FROM_EMAIL'],
            'to': [to_email],
            'subject': f'{code} is your {site_name()} verification code',
            'html': render_template(
                'emails/verification_code.html', username=username, code=code, minutes=minutes
            ),
            'text': (
                f'Hi {username},\n\n'
                f'Your {site_name()} verification code is {code}. It expires in {minutes} minutes.\n\n'
                f"If you didn't create a {site_name()} account, you can ignore this email."
            ),
        })
    except (resend.exceptions.ResendError, requests.RequestException) as exc:
        current_app.logger.exception('Sending verification email failed')
        raise EmailSendError from exc
