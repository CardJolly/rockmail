"""Installable app (PWA): manifest, service worker, offline page, favicon and app icons."""
import hashlib
import json
import os

import cloudinary
from flask import Blueprint, current_app, make_response, redirect, render_template, send_from_directory, url_for

import site_settings

bp = Blueprint('pwa', __name__)

THEME_COLOR = '#1e1f21'
# Files the offline page needs, stored when the app is installed. Signed-in pages are never stored.
OFFLINE_ASSETS = ('icons/icon-192.png', 'icons/favicon-32.png')


def _cloudinary_icon(public_id, size, inner=None):
    """A square PNG of the admin's app icon on the theme colour, made by Cloudinary."""
    background = 'rgb:' + THEME_COLOR.lstrip('#')
    steps = []
    if inner:
        steps.append({'width': inner, 'height': inner, 'crop': 'pad', 'background': background})
    steps.append({'width': size, 'height': size, 'crop': 'pad', 'background': background})
    return cloudinary.CloudinaryImage(public_id).build_url(transformation=steps, format='png', secure=True)


def app_icons():
    """URLs of every icon size: the admin-uploaded app icon, or the default RockMail shield."""
    public_id = site_settings.get_settings().get('app_icon_public_id')
    if public_id:
        return {
            'is_default': False,
            'favicon32': _cloudinary_icon(public_id, 32),
            'favicon48': _cloudinary_icon(public_id, 48),
            'apple': _cloudinary_icon(public_id, 180, inner=140),
            'icon192': _cloudinary_icon(public_id, 192, inner=160),
            'icon512': _cloudinary_icon(public_id, 512, inner=420),
            # Android crops maskable icons into shapes; keep the picture in the middle.
            'maskable512': _cloudinary_icon(public_id, 512, inner=300),
        }
    static = lambda name: url_for('static', filename=f'icons/{name}')  # noqa: E731
    return {
        'is_default': True,
        'favicon32': static('favicon-32.png'),
        'favicon48': static('favicon.ico'),
        'apple': static('apple-touch-icon.png'),
        'icon192': static('icon-192.png'),
        'icon512': static('icon-512.png'),
        'maskable512': static('maskable-512.png'),
    }


@bp.app_context_processor
def inject_app_icons():
    return {'app_icons': app_icons(), 'theme_color': THEME_COLOR}


@bp.route('/manifest.webmanifest')
def manifest():
    settings = site_settings.get_settings()
    icons = app_icons()
    name = settings['site_name']
    data = {
        'id': '/',
        'name': name,
        'short_name': name[:12],
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': THEME_COLOR,
        'theme_color': THEME_COLOR,
        'icons': [
            {'src': icons['icon192'], 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': icons['icon512'], 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': icons['maskable512'], 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    resp = make_response(json.dumps(data))
    resp.mimetype = 'application/manifest+json'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


def _static_version():
    """Changes whenever a static file or the app icon changes, so phones fetch fresh files."""
    digest = hashlib.sha256()
    static_dir = current_app.static_folder
    for folder, _, files in sorted(os.walk(static_dir)):
        for name in sorted(files):
            path = os.path.join(folder, name)
            stat = os.stat(path)
            digest.update(f'{os.path.relpath(path, static_dir)}:{stat.st_size}:{int(stat.st_mtime)}'.encode())
    digest.update((site_settings.get_settings().get('app_icon_public_id') or '').encode())
    return digest.hexdigest()[:12]


@bp.route('/sw.js')
def service_worker():
    js = render_template(
        'sw.js',
        version=_static_version(),
        offline_url=url_for('pwa.offline'),
        precache=[url_for('pwa.offline')] + [url_for('static', filename=a) for a in OFFLINE_ASSETS],
    )
    resp = make_response(js)
    resp.mimetype = 'text/javascript'
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


@bp.route('/offline')
def offline():
    return render_template('offline.html')


@bp.route('/favicon.ico')
def favicon():
    icons = app_icons()
    if not icons['is_default']:
        return redirect(icons['favicon48'])
    return send_from_directory(os.path.join(current_app.static_folder, 'icons'), 'favicon.ico',
                               mimetype='image/vnd.microsoft.icon', max_age=86400)
