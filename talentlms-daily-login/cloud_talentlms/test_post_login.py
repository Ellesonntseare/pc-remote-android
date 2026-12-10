"""Offline browser tests of the dashboard view and partial result reporting."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import login
from test_login import BrowserTestCase


class DashboardFilterTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.screenshot = self.enterContext(patch.object(login, 'save_login_screenshot', return_value=True))
        self.enterContext(patch.object(login, 'FILTER_UI_TIMEOUT', 1500))

    def test_visible_label_covers_native_radio_and_selects_filter_once(self):
        self.page.goto(login.DASHBOARD)
        view = self.page.get_by_role('button', name='View', exact=True)
        view.click()
        covered_by_label = self.page.locator('#open').evaluate("""radio => {
            const r = radio.getBoundingClientRect();
            return getComputedStyle(radio).opacity === '0' &&
                document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
                  === document.querySelector('label[for=open]');
        }""")
        self.assertTrue(covered_by_label)
        view.click()
        result = login.finish_login(self.page)
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertTrue(self.page.locator('#open').is_checked())
        self.assertTrue(self.page.locator('#options').is_hidden())
        events = self.page.evaluate('fixtureEvents')
        self.assertEqual(events.count('click option label'), 1)
        self.assertEqual(events.count('select In progress'), 1)
        self.assertNotIn('course interaction', events)

    def test_filter_already_selected_remains_checked_and_menu_closes(self):
        self.page.goto(login.DASHBOARD)
        self.page.locator('#open').evaluate('radio => radio.checked = true')
        result = login.finish_login(self.page)
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertTrue(result['in_progress_selected'])
        self.assertTrue(self.page.locator('#open').is_checked())
        self.assertTrue(self.page.locator('#options').is_hidden())
        self.assertEqual(self.page.evaluate('fixtureEvents'), [
            'open filters', 'close filters', 'open filters', 'close filters',
        ])

    def test_training_landing_opens_dashboard_and_confirms_filter(self):
        self.open_training()
        self.screenshot.return_value = False
        result = login.finish_login(self.page)
        self.assertEqual(self.page.url, login.DASHBOARD)
        self.assertTrue(result['login_verified'])
        self.assertFalse(result['screenshot_saved'])
        self.assertTrue(result['in_progress_selected'])
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertNotIn('course interaction', self.page.evaluate('fixtureEvents'))

    def test_filter_that_resets_when_menu_closes_fails_and_preserves_login(self):
        self.page.goto(login.DASHBOARD)
        self.page.locator('#view').evaluate("""button => {
            button.addEventListener('click', () => {
              if (document.querySelector('#options').hidden)
                document.querySelector('input[name=status]').checked = true;
            });
        }""")
        result = login.finish_login(self.page)
        self.assertEqual(result['status'], 'FILTER_NOT_CONFIRMED')
        self.assertTrue(result['login_verified'])
        self.assertFalse(result['screenshot_saved'])
        self.screenshot.assert_not_called()
        self.assertFalse(result['in_progress_selected'])
        self.assertNotIn('course interaction', self.page.evaluate('fixtureEvents'))

    def test_missing_filter_is_a_nonzero_workflow_result_with_partial_progress(self):
        self.page.goto(login.DASHBOARD)
        self.page.locator('#open').evaluate('radio => radio.remove()')
        outcome = login.finish_login(self.page)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'result.json'
            path.write_text(json.dumps({'should_login': True}), encoding='utf-8')
            with patch.object(login, 'OUTPUT', path), patch.object(login, 'SCREENSHOT', Path(temp) / 'header.png'), \
                 patch.object(login, 'attempt_login', return_value=outcome), patch.dict(os.environ, {
                     'TALENTLMS_USERNAME': 'test-learner', 'TALENTLMS_PASSWORD': 'test-password',
                 }):
                self.assertEqual(login.main(), 1)
            result = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(result['status'], 'FILTER_NOT_CONFIRMED')
        self.assertTrue(result['login_verified'])
        self.assertFalse(result['screenshot_saved'])
        self.screenshot.assert_not_called()
        self.assertFalse(result['in_progress_selected'])
        self.assertNotIn('Synthetic private message', result['reason'])
        self.assertNotIn('course interaction', self.page.evaluate('fixtureEvents'))
