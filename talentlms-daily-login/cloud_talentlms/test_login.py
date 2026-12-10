"""Browser regression checks with synthetic accounts and intercepted endpoints."""
import json
import os
import struct
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

import login


TEST_TOKEN = 'synthetic-test-token'

DASHBOARD_FILTER = """
    <style>
      #open {width:13px;height:13px;margin:0;opacity:0}
      label[for=open] {position:relative;display:inline-block}
      label[for=open]::before {content:'';position:absolute;left:-12px;top:0;
                               width:20px;height:20px;background:gray}
    </style>
    <button id="view">View</button>
    <fieldset id="options" hidden>
      <label><input name="status" type="radio" checked>All</label>
      <input name="status" id="open" type="radio"><label for="open">In progress</label>
    </fieldset>
    <button>Start course</button><button>Resume course</button>
    <script>
      window.fixtureEvents = [];
      function record(action) {
        fixtureEvents.push(action);
        window.notifyFixtureEvent?.(action);
      }
      document.querySelector('#view').onclick = () => {
        const options = document.querySelector('#options');
        options.hidden = !options.hidden;
        record(options.hidden ? 'close filters' : 'open filters');
      };
      document.querySelector('#open').onchange = () => record('select In progress');
      document.querySelector('label[for=open]').onclick = () => record('click option label');
      document.addEventListener('click', event => {
        if (event.target.matches('button') && event.target.textContent.endsWith('course'))
          record('course interaction');
      });
    </script>
"""


class BrowserTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        options = {'headless': True}
        if os.getenv('TEST_BROWSER_EXECUTABLE'):
            options['executable_path'] = os.environ['TEST_BROWSER_EXECUTABLE']
        cls.browser = cls.playwright.chromium.launch(**options)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(offline=True, service_workers='block')
        self.page = self.context.new_page()
        self.profile_status = 200
        self.profile_data = {'id': 123}
        self.training_status = 200
        self.training_data = []
        self.external_requests = []
        self.token = True
        self.menu = True
        self.context.route('**/*', self.route)

    def tearDown(self):
        self.context.close()

    def route(self, route):
        url = route.request.url
        if not url.startswith('https://' + login.HOST + '/'):
            self.external_requests.append(url)
            route.abort()
        elif url.startswith('https://' + login.HOST + '/rest-api/'):
            if route.request.header_value('Authorization') != 'Bearer ' + TEST_TOKEN:
                route.fulfill(status=401, json={'error': 'Unauthorized'})
            elif url.endswith('/rest-api/v1/users/me/training'):
                route.fulfill(status=self.training_status, json={'_data': self.training_data})
            elif url.endswith('/rest-api/v1/users/me'):
                route.fulfill(status=self.profile_status, json={'_data': self.profile_data})
            else:
                route.fulfill(status=404, json={})
        else:
            token_script = f"localStorage.setItem('access_token', '{TEST_TOKEN}');" if self.token else ''
            menu = ('<button id="profile-menu" data-testid="profile-menu" '
                    'style="width:160px;height:32px;background:blue">I-akhawunti</button>'
                    if self.menu else '')
            route.fulfill(content_type='text/html', body=(
                '<style>body{margin:0}#main-header{width:600px;height:60px;background:#eee}'
                'main{width:700px;height:400px;background:magenta}</style>'
                '<div>You need to enable JavaScript to run this app.</div>'
                '<div id="app"><header id="main-header" role="banner">'
                f'<section data-testid="topbar-menu">Home {menu}</section></header>'
                f'<main><h1>Funda</h1><p>Synthetic private message</p>{DASHBOARD_FILTER}</main></div>'
                f'<script>{token_script}</script>'
            ))

    def open_training(self):
        self.page.goto(login.TARGET)


class LoginBrowserTests(BrowserTestCase):
    def test_sign_in_submits_credentials_and_checks_profile_after_dashboard_reload(self):
        self.token = False  # Only successful credential submission can issue this token.
        credentials = {'username': 'synthetic-learner', 'password': 'synthetic-password'}
        events = []
        submissions = []
        form_html = """
            <form>
              <input name="username" autocomplete="username">
              <input name="password" type="password">
              <button type="submit">Log in</button>
            </form>
            <script>
              document.querySelector('form').onsubmit = async (event) => {
                event.preventDefault();
                const response = await fetch('/fixture/session', {
                  method: 'POST',
                  headers: {'Content-Type': 'application/json'},
                  body: JSON.stringify(Object.fromEntries(new FormData(event.target))),
                });
                if (!response.ok) return;
                const data = await response.json();
                localStorage.setItem('access_token', data.token);
                setTimeout(() => location.assign('/plus/dashboard'), 150);
              };
            </script>
        """

        def submit_credentials(route):
            events.append('submit')
            submissions.append(route.request.post_data_json)
            if route.request.method == 'POST' and submissions[-1] == credentials:
                route.fulfill(json={'token': TEST_TOKEN})
            else:
                route.fulfill(status=401, json={})

        def dashboard(route):
            events.append('dashboard')
            route.fallback()

        def profile(route):
            events.append('profile')
            route.fallback()

        def capture(page):
            events.append('screenshot')
            self.assertEqual(page.url, 'https://' + login.HOST + '/plus/dashboard')
            return True

        self.context.route('**/plus/my/training', lambda route: route.fulfill(
            content_type='text/html',
            body=f'<script>location.replace({json.dumps(login.LOGIN)})</script>'))
        self.context.route('**/plus/login*', lambda route: route.fulfill(
            content_type='text/html', body=form_html))
        self.context.route('**/fixture/session', submit_credentials)
        self.context.route('**/plus/dashboard', dashboard)
        self.context.route('**/rest-api/v1/users/me', profile)
        self.context.expose_function('notifyFixtureEvent', lambda action: events.append(action))
        # Inject the routed browser context at launch. Production opens the page,
        # finds and fills the fields, submits, reloads, and makes the API request.
        launcher = Mock()
        launcher.chromium.launch.return_value.new_context.return_value = self.context
        with patch.object(login, 'sync_playwright', return_value=nullcontext(launcher)), \
             patch.object(login, 'save_login_screenshot', side_effect=capture):
            result = login.attempt_login(credentials['username'], credentials['password'])
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertTrue(result['login_verified'])
        self.assertTrue(result['screenshot_saved'])
        self.assertTrue(result['in_progress_selected'])
        self.assertEqual(submissions, [credentials])
        self.assertEqual(events, [
            'submit', 'dashboard', 'dashboard', 'profile', 'screenshot', 'open filters',
            'click option label', 'select In progress', 'close filters', 'open filters', 'close filters',
        ])
        self.assertEqual(self.external_requests, [])

    def test_localized_heading_and_empty_training_verify_after_reload(self):
        self.open_training()
        self.assertTrue(login.page_account_verified(self.page))
        self.assertTrue(login.verify_after_reload(self.page))

    def test_training_redirect_to_home_is_a_verified_login(self):
        self.context.route('**/plus/my/training', lambda route: route.fulfill(
            content_type='text/html', body="<script>location.replace('/plus/dashboard')</script>"))
        # Home replaces My Training for this account; separate training access
        # must not be confused with whether the user is signed in.
        self.training_status = 403
        self.open_training()
        self.page.wait_for_url('**/plus/dashboard')
        self.assertTrue(self.page.url.endswith('/plus/dashboard'))
        self.assertTrue(login.verify_after_reload(self.page))

    def test_home_with_expired_session_is_rejected(self):
        self.profile_status = 401
        self.page.goto('https://' + login.HOST + '/plus/dashboard')
        self.assertFalse(login.verify_after_reload(self.page))

    def test_other_account_routes_are_not_accepted(self):
        self.page.goto('https://' + login.HOST + '/plus/my/profile')
        self.assertFalse(login.page_account_verified(self.page))

    def test_matching_url_and_course_words_do_not_prove_login(self):
        self.menu = False
        self.open_training()
        self.page.locator('h1').evaluate("x => x.textContent = 'My Training Courses'")
        self.assertFalse(login.page_account_verified(self.page))

    def test_account_menu_without_token_does_not_prove_login(self):
        self.token = False
        self.open_training()
        self.assertFalse(login.authenticated_session_verified(self.page))

    def test_incorrect_bearer_token_does_not_prove_login(self):
        self.open_training()
        self.page.evaluate("localStorage.setItem('access_token', 'wrong-token')")
        self.assertFalse(login.authenticated_session_verified(self.page))

    def test_expired_session_is_rejected(self):
        self.profile_status = 401
        self.open_training()
        self.assertFalse(login.verify_after_reload(self.page))

    def test_training_access_is_optional_for_login_verification(self):
        self.training_status = 403
        self.open_training()
        self.assertTrue(login.authenticated_session_verified(self.page))

    def test_forbidden_profile_is_rejected(self):
        self.profile_status = 403
        self.open_training()
        self.assertFalse(login.authenticated_session_verified(self.page))

    def test_html_profile_response_is_rejected(self):
        self.context.route('**/rest-api/v1/users/me', lambda route: route.fulfill(
            content_type='text/html', body='<html>Sign in</html>'))
        self.open_training()
        self.assertFalse(login.authenticated_session_verified(self.page))

    def test_profile_without_account_id_is_rejected(self):
        self.profile_data = {}
        self.open_training()
        self.assertFalse(login.authenticated_session_verified(self.page))

    def test_protected_requests_do_not_follow_external_redirects(self):
        self.context.route('**/rest-api/v1/users/me', lambda route: route.fulfill(
            status=302, headers={'Location': 'https://outside.example/profile'}))
        self.open_training()
        self.assertFalse(login.authenticated_session_verified(self.page))
        self.assertEqual([], self.external_requests)

    def test_password_prompt_is_not_a_verified_session(self):
        self.open_training()
        self.page.locator('#app').evaluate("x => x.insertAdjacentHTML('beforeend', '<input type=password>')")
        self.assertFalse(login.page_account_verified(self.page))

    def test_diagnostics_expose_only_booleans(self):
        self.open_training()
        detail = login.safe_diagnostics(self.page)
        self.assertNotIn('synthetic-test-token', detail)
        flags = json.loads(detail.split('Diagnostic flags: ', 1)[1])
        self.assertTrue(all(isinstance(value, bool) for value in flags.values()))

    def test_verified_screenshot_crops_header_and_masks_profile(self):
        self.open_training()
        self.assertTrue(login.verify_after_reload(self.page))
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'success.png'
            with patch.object(login, 'SCREENSHOT', output):
                self.assertTrue(login.save_login_screenshot(self.page))
                before = output.read_bytes()
                self.assertTrue(before.startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertEqual(struct.unpack('>II', before[16:24]), (600, 60))
                # Alter both private regions. A crop including the message or
                # exposing the profile name or color would produce different pixels.
                self.page.locator('main').evaluate("""e => {
                    e.style.background = 'cyan';
                    e.textContent = 'Another private account message';
                }""")
                self.page.locator('#profile-menu').evaluate("""e => {
                    e.style.background = 'lime';
                    e.textContent = 'Private Learner Name';
                }""")
                self.assertTrue(login.save_login_screenshot(self.page))
                self.assertEqual(output.read_bytes(), before)
                # Prove the visible authenticated navigation is really captured.
                self.page.locator('#main-header').evaluate("e => e.style.background = 'orange'")
                self.assertTrue(login.save_login_screenshot(self.page))
                self.assertNotEqual(output.read_bytes(), before)

    def test_anonymous_page_is_not_screenshotted(self):
        self.menu = False
        self.open_training()
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'success.png'
            with patch.object(login, 'SCREENSHOT', output):
                self.assertFalse(login.save_login_screenshot(self.page))
            self.assertFalse(output.exists())

    def test_external_origin_is_rejected(self):
        for url in ('http://' + login.HOST + '/plus/my/training',
                    'https://' + login.HOST + '.example/plus/my/training',
                    'https://' + login.HOST + ':444/plus/my/training',
                    'https://user:password@' + login.HOST + '/plus/my/training'):
            with self.subTest(url=url):
                self.assertFalse(login.safe_training_url(url))


if __name__ == '__main__':
    unittest.main(verbosity=2)
