import base64
import json
import unittest
from unittest.mock import Mock

from sandbox.supabase.preview import MEMBER_KEYS, ROOM_KEYS, config_for, verify_local_mapping
from scripts.security.local_db import Blocked

BASELINE = "a" * 64
URL = "http://127.0.0.1:54321"
KEY = "sb_publishable_fixture"
MAPPING = {
    "reviewed": True, "baseline_sha256": BASELINE,
    "rooms": {key: key.lower() for key in ROOM_KEYS},
    "members": {key: key for key in MEMBER_KEYS},
}


def fixture_jwt(role):
    claims = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return "fixture." + claims + ".invalidsignature"


class SupabasePreviewTests(unittest.TestCase):
    def test_local_and_legacy_anon_public_keys(self):
        self.assertEqual(config_for(URL, KEY, MAPPING)["url"], URL)
        self.assertEqual(config_for(URL, fixture_jwt("anon"), MAPPING)["fields"]["rooms"],
                         MAPPING["rooms"])

    def test_remote_address_and_privileged_keys_rejected(self):
        for url in ("https://dev.supabase.co", "http://127.0.0.1:54321/dev",
                    "http://127.0.0.1:54321@dev.supabase.co", "http://127.0.0.1:65536"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                config_for(url, KEY, MAPPING)
        for key in ("sb_secret_fixture", fixture_jwt("service_role"), "not.a.jwt",
                    "abc./.def", ".e30."):
            with self.subTest(key=key), self.assertRaises(ValueError):
                config_for(URL, key, MAPPING)

    def test_unreviewed_or_unsafe_columns_are_rejected(self):
        for mapping in ({**MAPPING, "reviewed": False}, {**MAPPING, "baseline_sha256": "<placeholder>"},
                        {**MAPPING, "members": {**MAPPING["members"], "name": "*,actor"}}):
            with self.assertRaises(ValueError):
                config_for(URL, KEY, mapping)

    def test_preview_requires_same_restored_baseline_and_columns(self):
        db = Mock()
        config = config_for(URL, KEY, MAPPING)
        db.rows.return_value = [{"sha256": "b" * 64, "verified": True}]
        with self.assertRaises(Blocked):
            verify_local_mapping(db, config, BASELINE)
        valid_marker = [{"sha256": BASELINE, "verified": True}]
        db.rows.side_effect = [valid_marker, []]
        with self.assertRaises(Blocked):
            verify_local_mapping(db, config, BASELINE)
        db.rows.side_effect = [
            valid_marker,
            [{"column_name": name} for name in MAPPING["rooms"].values()],
            [{"column_name": name} for name in MAPPING["members"].values()],
        ]
        verify_local_mapping(db, config, BASELINE)
