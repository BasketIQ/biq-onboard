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

    def test_stats(self):
        day = p.dt.date(2026, 12, 14)
        csv = "Date,Package Name,Country,Daily Device Installs\n"
        csv += "2026-12-13,com.chispahoop.app,ES,2\n2026-12-13,com.chispahoop.app,GB,3\n"
        self.assertEqual(p.statistics(day, lambda _: csv.encode("utf-16"))["devices"], 5)
        for bad in (csv.replace("GB", "ES"), csv.replace(".app", ".app.staging")):
            self.assertIn("error", p.statistics(day, lambda _: bad.encode()))

    def test_absence(self):
        def read(month):
            raise HTTPError("", 404, "", None, None)
        self.assertEqual(p.statistics(p.dt.date.today(), read), {"error": "no_report"})

    def test_no_error_leak(self):
        def read(url):
            raise ValueError("private")
        self.assertEqual(p.capture("pro", read)["tracks"]["production"], {"error": "ValueError"})

    def test_no_content(self):
        self.assertEqual(p.decode(204, b""), {"releases": []})
        with self.assertRaises(ValueError):
            p.decode(200, b"")
        with self.assertRaises(ValueError):
            p.decode(200, b"<html>")

    def test_scoped_diagnostics(self):
        import io
        for message, reason in [(b"quota exceeded", "quota"), (b"storage.objects.get", "object_read"),
                                (b"access_token_scope_insufficient", "scope")]:
            error = HTTPError("private", 403, "", None, io.BytesIO(b"private " + message))
            self.assertEqual(p.failure(error), {"http": 403, "reason": reason})


class StorageTests(unittest.TestCase):
    def test_scoped_discovery(self):
        from unittest.mock import patch
        from urllib.parse import parse_qs, urlsplit
        for response, code in [(b'{}', 404), (b'{"nextPageToken":"x"}', 403),
                               (b'{"items":[{"name":"x"}]}', 403)]:
            with patch.object(p, 'storage_read', side_effect=[
                    HTTPError('u', 403, '', None, None), response]) as read:
                with self.assertRaises(HTTPError) as raised:
                    p.download('202612')
                self.assertEqual(raised.exception.code, code)
                query = parse_qs(urlsplit(read.call_args.args[0]).query)
                self.assertEqual(query['prefix'], ['stats/installs/installs_com.chispahoop.app_202612_country.csv'])

    def test_no_assumption_on_denial(self):
        from unittest.mock import patch
        with patch.object(p, 'storage_read', side_effect=[
                HTTPError('u', 403, '', None, None), HTTPError('u', 403, '', None, None)]):
            result = p.statistics(p.dt.date(2026, 12, 14))
            self.assertEqual(result, {'http':403, 'phase':'list'})


class InstallTests(unittest.TestCase):
    def stats(self, rows, header="Date,Package Name,Country,Daily Device Installs"):
        return p.statistics(p.dt.date(2026, 12, 28), lambda _: (header+"\n"+rows).encode("utf-16-le"))

    def test_partial_day_never_undercounted(self):
        rows = ("2026-12-26,com.chispahoop.app,ES,0\n"
                "2026-12-27,com.chispahoop.app,GB,5\n"
                "2026-12-27,com.chispahoop.app,ES,\n"
                "2026-12-28,com.chispahoop.app,ES,9\n")
        result = self.stats(rows)
        self.assertEqual(result["history"], {"2026-12-26": 0})
        self.assertEqual(result["incomplete_days"], 1)

    def test_fixed_codes(self):
        self.assertEqual(self.stats("", "sensitive"), {"error":"missing_date"})
        self.assertEqual(self.stats("2026-12-27,com.chispahoop.app,ES,-"), {"error":"suppressed"})
        self.assertEqual(self.stats("2026-12-27,private,ES,2"), {"error":"package"})
        self.assertEqual(p.statistics(p.dt.date.today(), lambda _: b'\xff'), {"error":"encoding"})

    def test_scoped_report(self):
        day = p.dt.date(2026, 12, 28)
        raw = (b"Date,Country,Daily device installs,Daily device uninstalls,Daily device upgrades\n"
               b"2026-12-27,ES,2,0,1\n2026-12-27,GB,0,,3\n")
        with self.assertRaises(p.StatsError):
            p.installs(raw, '202612', day)
        out = p.installs(raw, '202612', day, scoped=True)
        self.assertEqual((out['devices'], out['upgrades']), (2, 4))
        self.assertNotIn('uninstalls', out)
        with self.assertRaises(p.StatsError):
            p.installs(raw.replace(b"Country", b"Package name,Country").replace(b",ES", b",other,ES"), '202612', day, scoped=True)
