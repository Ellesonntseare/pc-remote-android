"""Browser regression checks with synthetic accounts and intercepted endpoints."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import login


class LoginBrowserTests(unittest.TestCase):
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
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.profile_status = 200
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
        elif '/rest-api/v1/users/me/training' in url:
            route.fulfill(status=self.training_status, json={'_data': self.training_data})
        elif '/rest-api/v1/users/me' in url:
            route.fulfill(status=self.profile_status, json={'_data': {'id': 123}})
        else:
            token_script = "localStorage.setItem('access_token', 'synthetic-test-token');" if self.token else ''
            menu = '<button id="profile-menu" data-testid="profile-menu">I-akhawunti</button>' if self.menu else ''
            route.fulfill(content_type='text/html', body=(
                '<div>You need to enable JavaScript to run this app.</div>'
                f'<div id="app"><main><h1>Funda</h1>{menu}</main></div>'
                f'<script>{token_script}</script>'
            ))

    def open_training(self):
        self.page.goto(login.TARGET)

    def test_localized_heading_and_empty_training_verify_after_reload(self):
        self.open_training()
        self.assertTrue(login.page_account_verified(self.page))
        self.assertTrue(login.verify_after_reload(self.page))

    def test_training_redirect_to_home_is_a_verified_login(self):
        self.context.route('**/plus/my/training', lambda route: route.fulfill(
            status=302, headers={'Location': 'https://' + login.HOST + '/plus/dashboard'}))
        # Home replaces My Training for this account; separate training access
        # must not be confused with whether the user is signed in.
        self.training_status = 403
        self.open_training()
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

    def test_expired_session_is_rejected(self):
        self.profile_status = 401
        self.open_training()
        self.assertFalse(login.verify_after_reload(self.page))

    def test_training_access_is_required(self):
        self.training_status = 403
        self.open_training()
        self.assertFalse(login.authenticated_session_verified(self.page))

    def test_unexpected_training_response_is_rejected(self):
        self.training_data = {'message': 'not a training response'}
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

    def test_verified_page_screenshot_is_saved(self):
        self.open_training()
        self.assertTrue(login.verify_after_reload(self.page))
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'success.png'
            with patch.object(login, 'SCREENSHOT', output):
                self.assertTrue(login.save_login_screenshot(self.page))
            self.assertTrue(output.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))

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
