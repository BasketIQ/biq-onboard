import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from production_release_gate import validate_event, validate_receipt


class ProductionReleaseGateTest(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.event = {
            "action": "published",
            "release": {"tag_name": "v1.0.0", "draft": False, "prerelease": False},
        }

    def test_accepts_stable_publication_for_exact_checkout(self):
        self.assertEqual(validate_event("release", self.event, self.sha, self.sha), "v1.0.0")

    def test_rejects_unapproved_paths(self):
        for event_name in ("workflow_dispatch", "workflow_call", "push"):
            with self.subTest(event_name=event_name), self.assertRaises(ValueError):
                validate_event(event_name, self.event, self.sha, self.sha)

    def test_rejects_draft_prerelease_and_nonservice_tags(self):
        for field, value in (
            ("draft", True), ("prerelease", True), ("tag_name", "latest"),
            ("tag_name", "picker-v2.2.0"), ("tag_name", "v1.0.0-build.1"),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                event = copy.deepcopy(self.event)
                event["release"][field] = value
                validate_event("release", event, self.sha, self.sha)

    def test_rejects_edits_and_wrong_checkout(self):
        with self.assertRaises(ValueError):
            validate_event("release", self.event, self.sha, "b" * 40)
        with self.assertRaises(ValueError):
            validate_event("release", {**self.event, "action": "edited"}, self.sha, self.sha)

    def test_receipt_requires_exact_staging_release_evidence(self):
        receipt = {
            "source_sha": self.sha, "environment": "staging",
            "project": "spain-nextgen-staging", "service": "biq-onboard-staging",
            "smoke_passed": True, "image_digest": "sha256:" + "a" * 64,
            "revision": "biq-onboard-staging-001", "run_id": 123,
        }
        validate_receipt(receipt, self.sha)
        for key, value in (
            ("source_sha", "b" * 40), ("environment", "production"),
            ("project", "basketiq-app-prod"), ("service", "biq-onboard-scratch"),
            ("smoke_passed", False), ("image_digest", "latest"),
            ("revision", "biq-onboard-001"), ("run_id", True),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_receipt({**receipt, key: value}, self.sha)


if __name__ == "__main__":
    unittest.main()
