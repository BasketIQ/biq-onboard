import unittest
from urllib.error import HTTPError

import report_play as p


class PlayTests(unittest.TestCase):
    def test_scoped(self):
        def read(url):
            self.assertIn("com.chispahoop.app.staging/", url)
            if "/qa/" in url:
                raise HTTPError(url, 404, "", None, None)
            if "/internal/" in url:
                return {"releases": [{"track": "internal", "releaseName": "private",
                        "releaseLifecycleState": "RELEASE_LIFECYCLE_STATE_PUBLISHED",
                        "activeArtifacts": [{"versionCode": "8"}]}]}
            return {}
        x = p.capture("staging", read)
        self.assertEqual(x["tracks"]["internal"], [{"codes": [8], "state": "PUBLISHED"}])
        self.assertNotIn("private", str(x))

    def test_reject_cross(self):
        doc = {"releases": [{"track": "other"}]}
        with self.assertRaises(ValueError):
            p.releases(p.PACKAGES["pro"], "internal", lambda url: doc)

    def test_no_retry_403(self):
        def read(url):
            self.assertNotIn("/internal/", url)
            raise HTTPError(url, 403, "", None, None)
        self.assertEqual(p.capture("pro", read)["tracks"]["internal"], {"http": 403})

    def test_loop(self):
        with self.assertRaises(ValueError):
            p.releases("test", "alpha", lambda url: {"nextPageToken": "repeat"})
