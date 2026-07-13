import unittest
import hashlib
from unittest.mock import patch

import grok_register_ttk as app


class DummyResponse:
    def __init__(self, payload=None, status_code=200, reason=""):
        self._payload = payload or {}
        self.status_code = status_code
        self.reason = reason
        self.text = ""

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP Error {self.status_code}: {self.reason}")

    def json(self):
        return self._payload


class Grok2ApiRemotePoolTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()

    def tearDown(self):
        app.config = self.original_config

    def test_remote_pool_falls_back_to_admin_api_prefix_when_root_tokens_add_is_404(self):
        app.config.update({
            "grok2api_remote_base": "https://grok.example.com",
            "grok2api_remote_app_key": "app-secret",
            "grok2api_pool_name": "ssoBasic",
        })
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            if url == "https://grok.example.com/tokens/add":
                return DummyResponse(status_code=404)
            return DummyResponse({"status": "success", "count": 1})

        with patch.object(app, "add_token_to_grok2api_v3", return_value=None), \
                patch.object(app, "http_post", side_effect=fake_post):
            ok = app.add_token_to_grok2api_remote_pool("sso=abc123", email="a@example.com")

        self.assertTrue(ok)
        self.assertEqual([url for url, _ in calls], [
            "https://grok.example.com/tokens/add",
            "https://grok.example.com/admin/api/tokens/add",
        ])
        self.assertEqual(calls[-1][1]["params"], {"app_key": "app-secret"})
        self.assertEqual(calls[-1][1]["json"], {
            "tokens": ["abc123"],
            "pool": "basic",
            "tags": ["auto-register"],
        })

    def test_remote_pool_does_not_duplicate_admin_api_prefix_when_base_already_points_to_admin_api(self):
        app.config.update({
            "grok2api_remote_base": "https://grok.example.com/admin/api",
            "grok2api_remote_app_key": "app-secret",
            "grok2api_pool_name": "ssoSuper",
        })
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            return DummyResponse({"status": "success", "count": 1})

        with patch.object(app, "add_token_to_grok2api_v3", return_value=None), \
                patch.object(app, "http_post", side_effect=fake_post):
            ok = app.add_token_to_grok2api_remote_pool("sso=super123", email="a@example.com")

        self.assertTrue(ok)
        self.assertEqual([url for url, _ in calls], [
            "https://grok.example.com/admin/api/tokens/add",
        ])
        self.assertEqual(calls[0][1]["json"]["pool"], "super")

    def test_remote_pool_full_save_fallback_tries_admin_api_tokens_path(self):
        app.config.update({
            "grok2api_remote_base": "https://grok.example.com",
            "grok2api_remote_app_key": "app-secret",
            "grok2api_pool_name": "ssoBasic",
        })
        get_calls = []
        post_calls = []

        def fake_post(url, **kwargs):
            post_calls.append((url, kwargs))
            if url.endswith("/tokens/add"):
                return DummyResponse(status_code=404)
            if url == "https://grok.example.com/admin/api/tokens":
                return DummyResponse({"status": "success"})
            return DummyResponse(status_code=404)

        def fake_get(url, **kwargs):
            get_calls.append((url, kwargs))
            if url == "https://grok.example.com/admin/api/tokens":
                return DummyResponse({"tokens": {"ssoBasic": []}})
            return DummyResponse(status_code=404)

        with patch.object(app, "add_token_to_grok2api_v3", return_value=None), \
                patch.object(app, "http_post", side_effect=fake_post), \
                patch.object(app, "http_get", side_effect=fake_get):
            ok = app.add_token_to_grok2api_remote_pool("sso=fallback123", email="a@example.com")

        self.assertTrue(ok)
        self.assertEqual([url for url, _ in get_calls], [
            "https://grok.example.com/tokens",
            "https://grok.example.com/admin/api/tokens",
        ])
        self.assertEqual(post_calls[-1][0], "https://grok.example.com/admin/api/tokens")
        self.assertEqual(post_calls[-1][1]["json"], {
            "ssoBasic": [{"token": "fallback123", "tags": ["auto-register"], "note": "a@example.com"}],
        })

    def test_v3_logs_in_and_imports_sso_as_multipart_file(self):
        app.config.update({"grok2api_remote_username": "admin"})
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/api/admin/v1/auth/login"):
                return DummyResponse({
                    "data": {"tokens": {"accessToken": "admin-jwt"}},
                })
            return DummyResponse()

        import_response = DummyResponse()
        import_response.text = (
            'event: progress\ndata: {"completed":1,"total":1}\n\n'
            'event: complete\ndata: {"created":1,"updated":0,"synced":1,"syncFailed":0}\n\n'
        )
        convert_response = DummyResponse()
        convert_response.text = (
            'event: complete\ndata: {"created":1,"linked":1,"skipped":0,"failed":0,"synced":1,"syncFailed":0}\n\n'
        )

        def fake_post_with_import(url, **kwargs):
            if url.endswith("/accounts/web/import"):
                calls.append((url, kwargs))
                return import_response
            if url.endswith("/accounts/web/convert-to-build"):
                calls.append((url, kwargs))
                return convert_response
            return fake_post(url, **kwargs)

        web_name = "Grok Web " + hashlib.sha256(b"sso-token").hexdigest()[:8]
        list_response = DummyResponse({
            "data": {"items": [{"id": "42", "provider": "grok_web", "name": web_name}]},
        })
        with patch.object(app, "http_post", side_effect=fake_post_with_import), \
                patch.object(app, "http_get", return_value=list_response):
            ok = app.add_token_to_grok2api_v3(
                "https://grok.example.com", "admin-password", "sso-token", email="user@example.com"
            )

        self.assertTrue(ok)
        self.assertEqual(calls[0][1]["json"], {"username": "admin", "password": "admin-password"})
        self.assertEqual(calls[1][1]["headers"]["Authorization"], "Bearer admin-jwt")
        self.assertIn("multipart", calls[1][1])
        self.assertEqual(calls[2][1]["json"], {"ids": ["42"]})

    def test_v3_fails_when_imported_web_account_cannot_be_located(self):
        login_response = DummyResponse({"data": {"tokens": {"accessToken": "admin-jwt"}}})
        import_response = DummyResponse()
        import_response.text = (
            'event: complete\ndata: {"created":1,"updated":0,"synced":1,"syncFailed":0}\n\n'
        )
        with patch.object(app, "http_post", side_effect=[login_response, import_response]), \
                patch.object(app, "http_get", return_value=DummyResponse({"data": {"items": []}})):
            with self.assertRaisesRegex(RuntimeError, "未找到待转换账号"):
                app.add_token_to_grok2api_v3(
                    "https://grok.example.com", "admin-password", "sso-token"
                )

    def test_v3_returns_none_when_login_endpoint_is_missing(self):
        with patch.object(app, "http_post", return_value=DummyResponse(status_code=404)):
            result = app.add_token_to_grok2api_v3(
                "https://legacy.example.com", "app-key", "token"
            )
        self.assertIsNone(result)

    def test_v3_rejects_invalid_admin_credentials_without_legacy_fallback(self):
        response = DummyResponse({"error": {"code": "invalidCredentials"}}, status_code=401)
        with patch.object(app, "http_post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "管理员登录失败"):
                app.add_token_to_grok2api_v3(
                    "https://grok.example.com", "wrong-password", "token"
                )

    def test_v3_sse_error_is_raised(self):
        with self.assertRaisesRegex(RuntimeError, "invalid token"):
            app._parse_grok2api_v3_sse(
                'event: error\ndata: {"code":"authImportFailed","message":"invalid token"}\n\n'
            )


if __name__ == "__main__":
    unittest.main()
