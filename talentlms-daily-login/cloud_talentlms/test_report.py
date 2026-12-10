import unittest

import report


class ScreenshotReportTests(unittest.TestCase):
    run_url = 'https://github.com/example/app/actions/runs/123'
    result = {'date': '2026-12-10', 'status': 'SUCCESS', 'screenshot_saved': True}

    def test_uploaded_screenshot_links_to_the_actual_artifact(self):
        url = self.run_url + '/artifacts/456'
        text = report.report_text(self.result, self.run_url, url)
        self.assertIn('](' + url + ')', text)
        self.assertIn('navigation only', text)

    def test_capture_without_upload_does_not_claim_a_download(self):
        text = report.report_text(self.result, self.run_url)
        self.assertIn('upload was not confirmed', text)
        self.assertNotIn('Download TalentLMS', text)

    def test_foreign_artifact_and_failed_login_are_not_published_as_proof(self):
        text = report.report_text(self.result, self.run_url, 'https://other.example/file')
        self.assertNotIn('other.example', text)
        text = report.report_text(dict(self.result, status='CREDENTIALS_REJECTED'),
                                  self.run_url, self.run_url + '/artifacts/456')
        self.assertNotIn('Download TalentLMS', text)


if __name__ == '__main__':
    unittest.main()
