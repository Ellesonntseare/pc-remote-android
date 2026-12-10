"""Verify browser sign-in, then select the In progress dashboard view.

Use only GitHub Actions Secrets for credentials. Never log credentials,
session cookies or private course information. A verified page screenshot,
with the profile masked, is saved only as a short-lived workflow artifact.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

HOST = 'intersect-alfharon.talentlms.com'
DASHBOARD = 'https://' + HOST + '/plus/dashboard'
FILTER_UI_TIMEOUT = 15000
TARGET = 'https://intersect-alfharon.talentlms.com/plus/my/training'
LOGIN = 'https://intersect-alfharon.talentlms.com/plus/login?redirect=%2Fmy%2Ftraining'
OUTPUT = Path(__file__).with_name('result.json')
SCREENSHOT = Path(__file__).with_name('login-success.png')


class LoginError(Exception):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def safe_portal_url(url: str) -> bool:
    parsed = urlparse(url)
    return (parsed.scheme == 'https' and parsed.hostname == HOST
            and parsed.port in (None, 443)
            and parsed.username is None and parsed.password is None)


def safe_training_url(url: str) -> bool:
    parsed = urlparse(url)
    return safe_portal_url(url) and (
        parsed.path.rstrip('/') == '/plus/my/training' or
        parsed.path.startswith('/plus/my/training/')
    )


def safe_account_url(url: str) -> bool:
    return safe_portal_url(url) and urlparse(url).path.rstrip('/') in (
        '/plus/my/training', '/plus/dashboard',
    )


def first_visible(page, css_selectors):
    for selector in css_selectors:
        locator = page.locator(selector)
        for i in range(min(locator.count(), 12)):
            item = locator.nth(i)
            if item.is_visible() and item.is_enabled():
                return item
    return None


def page_account_verified(page) -> bool:
    if not safe_account_url(page.url):
        return False
    try:
        if first_visible(page, ['input[type="password"]']):
            return False
        # The heading is configurable/localized. The private account menu is a
        # stable TalentLMS component and also exists when no courses are assigned.
        # Read only the React app: body text can include a noscript fallback.
        app_text = page.locator('#app').inner_text(timeout=3000)
        return bool(app_text.strip()) and first_visible(page, [
            '[data-testid="profile-menu"]', '#profile-menu',
        ]) is not None
    except Exception:
        return False


def wait_until_verified(page, wait_seconds: int = 45) -> bool:
    until = time.monotonic() + wait_seconds
    while time.monotonic() < until:
        if page_account_verified(page):
            return True
        # Playwright must keep dispatching browser events while React loads.
        page.wait_for_timeout(500)
    return False


SESSION_CHECK = r"""async (host) => {
    const result = {profile_ok: false, status: 0, retryable: false};
    if (location.origin !== 'https://' + host) return result;
    const token = localStorage.getItem('access_token');
    if (!token) return {...result, retryable: true};
    const role = localStorage.getItem('default_role') || 'learner';
    const headers = {Authorization: 'Bearer ' + token, 'Current-Role': role};
    try {
        const response = await fetch('/rest-api/v1/users/me', {
            headers, credentials: 'same-origin', redirect: 'error',
            cache: 'no-store', signal: AbortSignal.timeout(10000),
        });
        result.status = response.status;
        result.retryable = response.status === 429 || response.status >= 500;
        if (response.status !== 200) return result;
        const data = (await response.json())._data;
        result.profile_ok = Boolean(data && typeof data === 'object' && data.id);
    } catch (_) {
        result.retryable = result.status === 0;
    }
    // Tokens, profile details and course data stay inside the browser.
    return result;
}"""


def authenticated_session_verified(page) -> bool:
    if not safe_account_url(page.url):
        return False
    # Login is independent of course enrollment/access. A server-verified
    # profile is required on both supported private pages.
    for attempt in range(3):
        if not safe_account_url(page.url):
            return False
        result = page.evaluate(SESSION_CHECK, HOST)
        if result.get('profile_ok') is True:
            return True
        if not result.get('retryable'):
            break
        if attempt < 2:
            page.wait_for_timeout(1000)
    print('Profile session verification not confirmed (HTTP status: '
          + str(result.get('status', 0)) + ').')
    return False


def verify_after_reload(page) -> bool:
    page.reload(wait_until='domcontentloaded', timeout=45000)
    return wait_until_verified(page) and authenticated_session_verified(page)


def save_login_screenshot(page) -> bool:
    """Called only after the authenticated account has passed verification."""
    try:
        if not page_account_verified(page):
            return False
        # Screenshot only the native account navigation. This public repository
        # must never receive course cards, announcements or the learner's name.
        page.locator('#main-header').screenshot(
            path=str(SCREENSHOT), animations='disabled',
            mask=[page.locator('[data-testid="profile-menu"], #profile-menu')],
            mask_color='#30343b', timeout=15000,
        )
        return True
    except Exception:
        # A screenshot failure must not turn a proven login into a login failure.
        print('Verified login screenshot could not be saved.')
        return False


def filter_diagnostics(page) -> dict:
    """Snapshot only state and counts of the expected dashboard controls."""
    try:
        if not safe_portal_url(page.url):
            return {'on_portal': False}
        view = page.get_by_role('button', name='View', exact=True)
        option = page.get_by_role('radio', name='In progress', exact=True)
        native = page.locator('input[type=radio][id="open"]')
        return {
            'at_dashboard': urlparse(page.url).path.rstrip('/') == '/plus/dashboard',
            'view_matches': view.count(),
            'view_visible': view.filter(visible=True).count(),
            'view_aria_expanded': view.and_(page.locator('[aria-expanded="true"]')).count(),
            'option_matches': option.count(),
            'option_visible': option.filter(visible=True).count(),
            'option_checked': page.get_by_role('radio', name='In progress', exact=True, checked=True).count(),
            'native_option_count': native.count(),
            'native_option_visible': native.filter(visible=True).count(),
            'native_option_checked': native.and_(page.locator(':checked')).count(),
            'option_label_visible': page.locator('label[for="open"]').filter(visible=True).count(),
        }
    except Exception:
        return {'snapshot_available': False}


def select_in_progress(page):
    phase = 'dashboard_navigation'
    try:
        if page.url.rstrip('/') != DASHBOARD:
            page.goto(DASHBOARD, wait_until='domcontentloaded', timeout=45000)
        phase = 'dashboard_verification'
        if not wait_until_verified(page) or page.url.rstrip('/') != DASHBOARD:
            raise LoginError('DASHBOARD_UNAVAILABLE', 'The authenticated dashboard did not open.')
        view = page.get_by_role('button', name='View', exact=True)
        option = page.get_by_role('radio', name='In progress', exact=True).and_(
            page.locator('input#open[type=radio]'))
        phase = 'open_view'
        view.click(timeout=FILTER_UI_TIMEOUT)
        phase = 'read_initial_option'
        if not option.is_checked(timeout=FILTER_UI_TIMEOUT):
            # TalentLMS's styled label covers the transparent native radio.
            phase = 'verify_option_label'
            label = page.locator('label[for="open"]').filter(visible=True)
            expect(label).to_have_text('In progress', timeout=FILTER_UI_TIMEOUT)
            phase = 'click_option_label'
            label.click(timeout=FILTER_UI_TIMEOUT)
        phase = 'confirm_checked_option'
        expect(option).to_be_checked(timeout=FILTER_UI_TIMEOUT)
        phase = 'close_after_selection'
        if option.is_visible():
            view.click(timeout=FILTER_UI_TIMEOUT)
        phase = 'confirm_first_close'
        option.wait_for(state='hidden', timeout=FILTER_UI_TIMEOUT)
        # Reopen the menu and read the selection back without selecting it again.
        phase = 'reopen_view'
        view.click(timeout=FILTER_UI_TIMEOUT)
        phase = 'read_checked_option'
        expect(option).to_be_checked(timeout=FILTER_UI_TIMEOUT)
        phase = 'close_after_verification'
        view.click(timeout=FILTER_UI_TIMEOUT)
        phase = 'confirm_final_close'
        option.wait_for(state='hidden', timeout=FILTER_UI_TIMEOUT)
        phase = 'verify_final_dashboard'
        if not safe_portal_url(page.url) or urlparse(page.url).path.rstrip('/') != '/plus/dashboard':
            raise LoginError('DASHBOARD_UNAVAILABLE', 'The authenticated dashboard did not remain open.')
    except Exception as error:
        code = error.code if isinstance(error, LoginError) else 'FILTER_NOT_CONFIRMED'
        reason = error.reason if isinstance(error, LoginError) else 'The In progress filter could not be confirmed.'
        details = {'phase': phase, 'error_class': type(error).__name__, **filter_diagnostics(page)}
        raise LoginError(code, reason + ' Filter diagnostics: ' + json.dumps(details, sort_keys=True)) from None


def finish_login(page) -> dict:
    outcome = dict(login_verified=True, screenshot_saved=save_login_screenshot(page),
                   in_progress_selected=False)
    try:
        select_in_progress(page)
        outcome.update(status='SUCCESS', in_progress_selected=True,
                       reason='Verified login and confirmed the In progress dashboard view.')
    except LoginError as error:
        outcome.update(status=error.code, reason=error.reason)
    except Exception:
        # Playwright errors can include private page content.
        outcome.update(status='FILTER_NOT_CONFIRMED', reason='The In progress filter could not be confirmed.')
    return outcome


def safe_diagnostics(page) -> str:
    """Only booleans, never page text, tokens, profile or course information."""
    try:
        flags = page.evaluate(r"""() => ({
            app_has_text: Boolean(document.querySelector('#app')?.innerText.trim()),
            account_menu_present: Boolean(document.querySelector('#profile-menu')),
            session_token_present: Boolean(localStorage.getItem('access_token')),
            javascript_fallback_in_body: document.body.innerText.toLowerCase()
                .includes('you need to enable javascript'),
            at_my_courses: location.pathname.replace(/\/$/, '') === '/plus/my/courses',
            at_profile: location.pathname.replace(/\/$/, '') === '/plus/my/profile',
            at_dashboard: location.pathname.replace(/\/$/, '') === '/plus/dashboard',
            at_training: location.pathname.replace(/\/$/, '') === '/plus/my/training',
            at_classic_account_page: location.pathname.startsWith('/my/'),
            required_fields_present: Boolean(document.querySelector('input[required], [aria-required="true"]')),
        })""")
        return ' Diagnostic flags: ' + json.dumps(flags, sort_keys=True)
    except Exception:
        return ' Diagnostic flags unavailable.'


def safe_page_category(page):
    """Report only a coarse page category; never include URL query, text or credentials."""
    parsed = urlparse(page.url)
    if not safe_portal_url(page.url):
        return 'EXTERNAL_AUTH'
    route = parsed.path.lower().rstrip('/')
    if route == '/plus/my/training':
        return 'TRAINING'
    if '/login' in route or 'signin' in route or 'ssologin' in route:
        return 'LOGIN'
    if route.startswith('/plus/my/') or route.startswith('/my/') or route.startswith('/plus/dashboard'):
        return 'OTHER_ACCOUNT_PAGE'
    return 'OTHER_TALENTLMS_PAGE'


def authentication_signals(page):
    """Only boolean signals; never save screenshots, DOM, cookies or user data."""
    try:
        text = page.locator('body').inner_text(timeout=2500).lower()
    except Exception:
        text = ''
    invalid = any(term in text for term in (
        'incorrect username', 'incorrect password', 'wrong password',
        'invalid username or password', 'invalid credentials',
        'username or password is incorrect', 'email or password is incorrect',
        'credentials do not match', 'login failed', 'authentication failed',
    ))
    challenge = any(term in text for term in (
        'captcha', 'verification code', 'two-factor authentication',
        'authenticator app', 'check your inbox', 'security code',
        'one-time password', 'verify your identity',
    ))
    try:
        password_visible = first_visible(page, ['input[type="password"]']) is not None
    except Exception:
        password_visible = False
    return invalid, challenge, password_visible


def fail_with_diagnostics(page):
    category = safe_page_category(page)
    invalid, challenge, password_visible = authentication_signals(page)
    if invalid:
        raise LoginError('CREDENTIALS_REJECTED', 'TalentLMS displayed an incorrect-credentials message. Verify GitHub secret values.')
    if challenge:
        raise LoginError('HUMAN_VERIFICATION', 'TalentLMS requested an interactive verification step.')
    if category == 'EXTERNAL_AUTH':
        raise LoginError('EXTERNAL_AUTH_REQUIRED', 'Sign-in redirected to an external authentication service. The stored TalentLMS password was not sent there.')
    if category == 'LOGIN':
        raise LoginError('STILL_AT_LOGIN', 'The browser remained at the TalentLMS sign-in page after submission (password field visible: ' + ('yes' if password_visible else 'no') + '). Check username, password, or sign-in requirements.')
    if category == 'TRAINING':
        raise LoginError('TRAINING_PAGE_UNRECOGNIZED', 'My Training did not pass the authenticated interface and protected session checks.' + safe_diagnostics(page))
    raise LoginError('REDIRECT_NOT_VERIFIED', 'The browser ended at ' + category + ' instead of a verified My Training page.' + safe_diagnostics(page))


def find_credentials_fields(page):
    username = first_visible(page, [
        'input[autocomplete="username"]', 'input[type="email"]',
        'input[name="username" i]', 'input[name="email" i]',
        'input[id*="user" i]', 'input[placeholder*="email" i]',
        'input[placeholder*="user" i]', 'input[type="text"]',
    ])
    password = first_visible(page, ['input[type="password"]'])
    return username, password


def submit(page, password):
    button = first_visible(page, [
        'button[type="submit"]', 'input[type="submit"]',
        'button:has-text("Log in")', 'button:has-text("Login")',
        'button:has-text("Sign in")',
    ])
    if button is not None:
        button.click(timeout=10000)
    else:
        password.press('Enter')


def attempt_login(username: str, password: str) -> dict:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=['--no-sandbox'])
        context = browser.new_context(viewport={'width': 1280, 'height': 800}, accept_downloads=False)
        try:
            context.set_default_timeout(10000)
            page = context.new_page()
            page.goto(TARGET, wait_until='domcontentloaded', timeout=45000)
            if wait_until_verified(page, 8):
                if verify_after_reload(page):
                    return finish_login(page)
            if not first_visible(page, ['input[type="password"]']):
                page.goto(LOGIN, wait_until='domcontentloaded', timeout=45000)
                for _ in range(20):
                    if first_visible(page, ['input[type="password"]']):
                        break
                    page.wait_for_timeout(400)
            if safe_page_category(page) == 'EXTERNAL_AUTH':
                raise LoginError('EXTERNAL_AUTH_REQUIRED', 'Login redirected to a different identity provider. Credentials were not entered into that provider.')
            username_field, password_field = find_credentials_fields(page)
            if username_field is None or password_field is None:
                raise LoginError('FORM_UNAVAILABLE', 'The portal did not show a standard username/password form (possibly SSO).')
            if not safe_portal_url(page.url):
                raise LoginError('EXTERNAL_AUTH_REQUIRED', 'Credentials were not entered outside the configured TalentLMS portal.')
            username_field.fill(username)
            password_field.fill(password)
            submit(page, password_field)
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                if page_account_verified(page):
                    if verify_after_reload(page):
                        return finish_login(page)
                    raise LoginError('SESSION_NOT_VERIFIED', 'The account page opened, but its reloaded interface and protected session could not be verified.' + safe_diagnostics(page))
                category = safe_page_category(page)
                invalid, challenge, password_visible = authentication_signals(page)
                if invalid:
                    raise LoginError('CREDENTIALS_REJECTED', 'TalentLMS displayed an incorrect-credentials message. Verify the saved GitHub secrets.')
                if challenge:
                    raise LoginError('HUMAN_VERIFICATION', 'TalentLMS requested an interactive verification step.')
                if category == 'EXTERNAL_AUTH':
                    raise LoginError('EXTERNAL_AUTH_REQUIRED', 'Login redirected to a different identity provider. Cannot send saved credentials outside the configured TalentLMS domain.')
                # Allow React to finish its normal Home redirect. Repeatedly
                # navigating back to My Training prevents that page from settling.
                page.wait_for_timeout(1000)
            fail_with_diagnostics(page)
        finally:
            context.close()
            browser.close()


def main() -> int:
    SCREENSHOT.unlink(missing_ok=True)
    result = json.loads(OUTPUT.read_text(encoding='utf-8'))
    result.update(login_verified=False, screenshot_saved=False, in_progress_selected=False)
    if not result['should_login']:
        return 0
    username = os.getenv('TALENTLMS_USERNAME', '').strip()
    password = os.getenv('TALENTLMS_PASSWORD', '')
    if not username or not password:
        result.update(status='SETUP_REQUIRED', reason='TalentLMS GitHub Actions secrets have not been configured.')
    else:
        try:
            result.update(attempt_login(username, password))
        except LoginError as error:
            result.update(status=error.code, reason=error.reason)
        except Exception:
            # Avoid raw exception messages: Playwright can include private page content.
            result.update(status='BROWSER_ERROR', reason='The browser or website encountered an unexpected error.')
    result['checked_at'] = datetime.now(ZoneInfo('Africa/Johannesburg')).isoformat(timespec='seconds')
    OUTPUT.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(f"Login check: {result['status']}. {result['reason']}")
    return 0 if result['status'] == 'SUCCESS' else 1


if __name__ == '__main__':
    raise SystemExit(main())

