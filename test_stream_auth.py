import base64
import hashlib
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

import stream_auth


SCOPES = {
    "twitch": "channel:manage:broadcast",
    "kick": "channel:read channel:write",
    "youtube": "https://www.googleapis.com/auth/youtube.force-ssl",
}


@unittest.skipUnless(os.name == "nt", "Windows DPAPI")
class AuthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}))
        self.auth = stream_auth.Auth()
        self.browser_requests = []
        self.http_requests = []
        self.token_responses = []
        self.validations = []
        self.callback_error = False
        self.enterContext(patch("stream_auth.webbrowser.open", self.consent_browser))
        self.enterContext(patch("stream_auth.urlopen", self.provider))
        self.addCleanup(self.auth.close)

    def consent_browser(self, url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.browser_requests.append((urlsplit(url).hostname, query))
        redirect = urlsplit(query["redirect_uri"])
        # Queue requests like a browser. The service starts accepting after open returns.
        for path, state in [("/favicon.ico", "wrong"), (redirect.path or "/", "wrong"),
                            (redirect.path or "/", query["state"])]:
            result = {"state": state, "code": "incorrect-code" if state == "wrong" else "mock-code"}
            if self.callback_error:
                result = {"state": state, "error": "access_denied"}
            conn = http.client.HTTPConnection("127.0.0.1", redirect.port, timeout=3)
            conn.request("GET", path + "?" + urlencode(result), headers={"Host": redirect.netloc})
            self.addCleanup(conn.close)
        return True

    def provider(self, request, **kwargs):
        form = {k: v[0] for k, v in parse_qs((request.data or b"").decode()).items()}
        self.http_requests.append((request.full_url, request.get_header("Authorization"), form))
        if request.full_url == "https://id.twitch.tv/oauth2/validate":
            result = self.validations.pop(0) if self.validations else {
                "client_id": "mock-id", "user_id": "92", "login": "mock",
                "scopes": ["channel:manage:broadcast"], "expires_in": 3600}
        else:
            result = self.token_responses.pop(0)
            if isinstance(result, Exception):
                raise result
        return io.BytesIO(json.dumps(result).encode())

    def grant(self, platform, expires=3600):
        self.token_responses.append({"token_type": "Bearer", "access_token": "fake-access",
                                     "refresh_token": "fake-refresh", "expires_in": expires,
                                     "scope": SCOPES[platform]})
        secret = "" if platform == "twitch" else "private-client-secret"
        self.auth.configure(platform, "mock-id", secret)
        self.auth.connect(platform)

    def test_registration_exchange_and_encrypted_storage_for_all_providers(self):
        for platform, host, token_endpoint in [
            ("kick", "id.kick.com", "https://id.kick.com/oauth/token"),
            ("twitch", "id.twitch.tv", "https://id.twitch.tv/oauth2/token"),
            ("youtube", "accounts.google.com", "https://oauth2.googleapis.com/token"),
        ]:
            with self.subTest(platform=platform):
                self.assertEqual(self.auth.credentials(platform), ("", ""))
                self.assertFalse(self.auth.connected(platform))
                self.grant(platform)
                self.assertTrue(self.auth.connected(platform))
                self.assertEqual(self.auth.session(platform), ("fake-access", "mock-id"))
                actual_host, q = self.browser_requests[-1]
                self.assertEqual(actual_host, host)
                self.assertEqual(q["scope"], SCOPES[platform])
                self.assertEqual(q["code_challenge_method"], "S256")
                self.assertGreaterEqual(len(q["state"]), 32)
                self.assertNotIn("client_secret", q)
                form = next(f for url, _, f in self.http_requests if url == token_endpoint)
                self.assertEqual(form["grant_type"], "authorization_code")
                self.assertEqual(form["code"], "mock-code")
                self.assertEqual(form["redirect_uri"], q["redirect_uri"])
                digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip("="), q["code_challenge"])
                if platform == "twitch":
                    self.assertNotIn("client_secret", form)
                    self.assertIn(("https://id.twitch.tv/oauth2/validate", "OAuth fake-access", {}), self.http_requests)
                else:
                    self.assertEqual(form["client_secret"], "private-client-secret")
                if platform == "youtube":
                    self.assertEqual(urlsplit(q["redirect_uri"]).hostname, "127.0.0.1")
                    self.assertEqual(q["access_type"], "offline")
                else:
                    self.assertEqual(q["redirect_uri"], stream_auth.SETUP[platform]["redirect"])
                protected = next(self.root.rglob(platform + ".dpapi")).read_bytes()
                self.assertNotIn(b"private-client-secret", protected)
                self.assertNotIn(b"fake-access", protected)
                self.assertNotIn(b"fake-refresh", protected)
        self.assertEqual(len({q["state"] for _, q in self.browser_requests}), 3)

    def test_missing_kick_secret_cannot_launch_consent(self):
        with self.assertRaisesRegex(stream_auth.AuthError, "Client Secret"):
            self.auth.configure("kick", "abc", "")
            self.auth.connect("kick")
        self.assertFalse(self.browser_requests)

    def test_denied_reconnect_preserves_grant_but_changed_client_drops_it(self):
        self.grant("kick")
        self.callback_error = True
        with self.assertRaises(stream_auth.AuthError):
            self.auth.connect("kick")
        self.auth.configure("kick", "mock-id", "private-client-secret")
        self.assertTrue(self.auth.connected("kick"))
        self.auth.configure("kick", "different-id", "private-client-secret")
        self.assertFalse(self.auth.connected("kick"))

    def test_cancelled_client_change_keeps_previous_credentials_and_session(self):
        self.grant("kick")
        self.callback_error = True
        with self.assertRaises(stream_auth.AuthError):
            self.auth.connect("kick", credentials=("new-id", "new-secret"))
        self.assertEqual(self.auth.credentials("kick"), ("mock-id", "private-client-secret"))
        self.assertEqual(self.auth.session("kick"), ("fake-access", "mock-id"))

    def test_successful_client_change_commits_new_credentials_and_session_together(self):
        self.grant("kick")
        self.token_responses.append({"access_token": "next-access", "refresh_token": "next-refresh",
                                     "expires_in": 3600, "scope": SCOPES["kick"]})

        def provider(request, **kwargs):
            self.assertEqual(self.auth.session("kick"), ("fake-access", "mock-id"))
            self.assertEqual(self.auth.credentials("kick"), ("mock-id", "private-client-secret"))
            return self.provider(request, **kwargs)

        with patch("stream_auth.urlopen", provider):
            self.auth.connect("kick", credentials=(" new-id ", " new-secret "))
        self.assertEqual(self.browser_requests[-1][1]["client_id"], "new-id")
        self.assertEqual(self.http_requests[-1][2]["client_secret"], "new-secret")
        self.assertEqual(self.auth.credentials("kick"), ("new-id", "new-secret"))
        self.assertEqual(self.auth.session("kick"), ("next-access", "new-id"))

    def test_first_connection_with_pending_credentials_preserves_intervening_change(self):
        self.token_responses.append({"access_token": "new-access", "refresh_token": "new-refresh",
                                     "expires_in": 3600})

        def provider(request, **kwargs):
            self.auth.configure("kick", "another-client", "another-secret")
            return self.provider(request, **kwargs)

        with patch("stream_auth.urlopen", provider), self.assertRaises(stream_auth.AuthError):
            self.auth.connect("kick", credentials=("new-id", "new-secret"))
        self.assertEqual(self.auth.credentials("kick"), ("another-client", "another-secret"))
        self.assertFalse(self.auth.connected("kick"))

    def test_expiry_and_single_retry_rotate_the_persisted_refresh_token(self):
        self.grant("kick", expires=10)
        self.token_responses.extend([
            {"access_token": "new-one", "refresh_token": "rotated", "expires_in": 3600},
            {"access_token": "new-two", "expires_in": 3600},
        ])
        another = stream_auth.Auth()
        self.addCleanup(another.close)
        self.assertEqual(another.session("kick"), ("new-one", "mock-id"))
        self.assertEqual(self.auth.session("kick", rejected_token="fake-access"), ("new-one", "mock-id"))
        self.assertEqual(self.auth.session("kick", rejected_token="new-one"), ("new-two", "mock-id"))
        forms = [f for _, _, f in self.http_requests if f.get("grant_type") == "refresh_token"]
        self.assertEqual([f["refresh_token"] for f in forms], ["fake-refresh", "rotated"])

    def test_revoked_refresh_disconnects_and_transient_error_preserves_grant(self):
        self.grant("youtube")
        for status, name in [(503, "unavailable"), (400, "invalid_grant")]:
            body = io.BytesIO(json.dumps({"error": name, "error_description": "fake-refresh"}).encode())
            self.token_responses.append(HTTPError("https://oauth2.googleapis.com/token", status, "response", {}, body))
            with self.assertRaises(stream_auth.AuthError) as caught:
                self.auth.session("youtube", rejected_token="fake-access")
            self.assertNotIn("fake-refresh", str(caught.exception))
            self.assertEqual(self.auth.connected("youtube"), status == 503)
        self.assertEqual(self.auth.credentials("youtube"), ("mock-id", "private-client-secret"))

    def test_corrupt_dpapi_never_overwrites_existing_credentials(self):
        self.auth.configure("kick", "mock-id", "private-client-secret")
        record = next(self.root.rglob("kick.dpapi"))
        record.write_bytes(b"broken")
        with self.assertRaises(stream_auth.AuthError):
            self.auth.configure("kick", "different", "new-secret")
        self.assertEqual(record.read_bytes(), b"broken")

    def test_twitch_revalidates_after_an_hour_and_discards_unusable_grant(self):
        self.grant("twitch")
        self.validations.append({"client_id": "other-client", "user_id": "92", "login": "mock",
                                 "scopes": ["channel:manage:broadcast"], "expires_in": 3600})
        with patch("stream_auth.time.monotonic", return_value=stream_auth.time.monotonic() + 3601):
            with self.assertRaises(stream_auth.AuthError):
                self.auth.session("twitch")
        self.assertFalse(self.auth.connected("twitch"))
        self.assertEqual(self.auth.credentials("twitch"), ("mock-id", ""))

    def test_starting_with_saved_twitch_grant_validates_it(self):
        self.grant("twitch")
        self.auth.close()
        validated = threading.Event()

        def provider(request, **kwargs):
            result = self.provider(request, **kwargs)
            validated.set()
            return result

        with patch("stream_auth.urlopen", provider):
            restarted = stream_auth.Auth()
            try:
                self.assertTrue(validated.wait(3))
            finally:
                restarted.close()


if __name__ == "__main__":
    unittest.main()
