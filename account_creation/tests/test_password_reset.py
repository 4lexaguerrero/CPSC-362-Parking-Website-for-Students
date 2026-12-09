import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from app import create_app
from account_creation.account_creation.accountlogic import AccountService
from account_creation.account_creation.parking import SQLiteParkingRepository
from account_creation.account_creation.storage import SQLiteUserRepository


OLD_PASSWORD = "StrongPass123!"
NEW_PASSWORD = "BrandNewPass456!"
EMAIL = "alexa@csu.fullerton.edu"


class PasswordResetServiceTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.repository = SQLiteUserRepository(str(Path(self.directory.name) / "users.db"))
        self.service = AccountService(self.repository)
        self.service.create_account("Alexa", "Guerrero", EMAIL, OLD_PASSWORD)

    def tearDown(self):
        self.directory.cleanup()

    def test_reset_changes_password_and_link_works_once(self):
        email, token = self.service.create_password_reset(EMAIL)
        self.assertEqual(email, EMAIL)

        self.service.reset_password(token, NEW_PASSWORD)
        self.assertEqual(self.service.login(EMAIL, NEW_PASSWORD)["email"], EMAIL)
        with self.assertRaises(ValueError):
            self.service.login(EMAIL, OLD_PASSWORD)

        with self.assertRaises(ValueError):
            self.service.reset_password(token, "AnotherPass789!")

    def test_only_a_hash_of_the_token_is_stored(self):
        _, token = self.service.create_password_reset(EMAIL)
        stored = self.repository.get_user_by_email(EMAIL)["reset_token_hash"]
        self.assertNotEqual(stored, token)
        self.assertNotIn(token, stored)

    def test_expired_and_wrong_tokens_are_rejected(self):
        _, token = self.service.create_password_reset(EMAIL)
        with self.assertRaises(ValueError):
            self.service.reset_password("not-the-real-token", NEW_PASSWORD)

        account = self.repository.get_user_by_email(EMAIL)
        account["reset_token_expires_at"] = time.time() - 1
        self.repository.update_user(account)
        with self.assertRaises(ValueError):
            self.service.reset_password(token, NEW_PASSWORD)

    def test_unknown_or_invalid_email_gets_nothing(self):
        self.assertIsNone(self.service.create_password_reset("nobody@csu.fullerton.edu"))
        self.assertIsNone(self.service.create_password_reset("alexa@gmail.com"))
        self.assertIsNone(self.service.create_password_reset(""))

    def test_requests_are_limited_to_one_per_minute(self):
        self.assertIsNotNone(self.service.create_password_reset(EMAIL))
        self.assertIsNone(self.service.create_password_reset(EMAIL))

    def test_newer_link_replaces_older_one(self):
        _, first = self.service.create_password_reset(EMAIL)
        account = self.repository.get_user_by_email(EMAIL)
        account["reset_requested_at"] = time.time() - 120
        self.repository.update_user(account)
        _, second = self.service.create_password_reset(EMAIL)

        with self.assertRaises(ValueError):
            self.service.reset_password(first, NEW_PASSWORD)
        self.service.reset_password(second, NEW_PASSWORD)

    def test_reset_rejects_weak_password_and_unlocks_account(self):
        for _ in range(AccountService.MAX_LOGIN_ATTEMPTS):
            with self.assertRaises(ValueError):
                self.service.login(EMAIL, "wrong-password")

        _, token = self.service.create_password_reset(EMAIL)
        with self.assertRaises(ValueError):
            self.service.reset_password(token, "short")

        self.service.reset_password(token, NEW_PASSWORD)
        self.assertEqual(self.service.login(EMAIL, NEW_PASSWORD)["email"], EMAIL)


class PasswordResetWebTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        database = str(Path(self.directory.name) / "site.db")
        self.service = AccountService(SQLiteUserRepository(database))
        self.service.create_account("Alexa", "Guerrero", EMAIL, OLD_PASSWORD)
        self.sent = []
        self.app = create_app(
            self.service,
            SQLiteParkingRepository(database),
            reset_email_sender=lambda *args: self.sent.append(args),
        )
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.directory.cleanup()

    def reset_path(self):
        link = self.sent[-1][2]
        return link[len("http://localhost"):]

    def test_full_reset_flow(self):
        response = self.client.post("/forgot-password", data={"email": EMAIL})
        self.assertIn(b"Check your email", response.data)
        self.assertEqual(len(self.sent), 1)
        to_address, first_name, link, minutes = self.sent[0]
        self.assertEqual((to_address, first_name, minutes), (EMAIL, "Alexa", 30))
        self.assertTrue(link.startswith("http://localhost/reset-password/"))

        path = self.reset_path()
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["Cache-Control"], "no-store")

        response = self.client.post(
            path, data={"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD}
        )
        self.assertEqual(response.headers["Location"], "/login?reset=1")

        response = self.client.post("/login", data={"email": EMAIL, "password": NEW_PASSWORD})
        self.assertEqual(response.headers["Location"], "/dashboard")

        # The link can't be used a second time.
        self.client.post("/logout")
        self.assertEqual(self.client.get(path).status_code, 400)

    def test_unknown_email_looks_the_same_and_sends_nothing(self):
        known = self.client.post("/forgot-password", data={"email": EMAIL})
        unknown = self.client.post(
            "/forgot-password", data={"email": "nobody@csu.fullerton.edu"}
        )
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.data, unknown.data)
        self.assertEqual(len(self.sent), 1)

    def test_mismatched_passwords_keep_the_link_usable(self):
        self.client.post("/forgot-password", data={"email": EMAIL})
        path = self.reset_path()
        response = self.client.post(
            path, data={"password": NEW_PASSWORD, "password_confirm": "Different123!"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Passwords do not match.", response.data)
        self.assertEqual(self.client.get(path).status_code, 200)

    def test_bad_link_shows_friendly_message(self):
        response = self.client.get("/reset-password/made-up-token")
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"invalid or has expired", response.data)

    def test_reset_signs_out_other_browsers(self):
        other_browser = self.app.test_client()
        other_browser.post("/login", data={"email": EMAIL, "password": OLD_PASSWORD})
        self.assertEqual(other_browser.get("/dashboard").status_code, 200)

        self.client.post("/forgot-password", data={"email": EMAIL})
        self.client.post(
            self.reset_path(),
            data={"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD},
        )
        response = other_browser.get("/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_forged_host_header_does_not_get_a_link(self):
        with mock.patch.dict(os.environ, {"PUBLIC_BASE_URL": ""}):
            self.client.post(
                "/forgot-password",
                data={"email": EMAIL},
                headers={"Host": "evil.example.com"},
            )
        self.assertEqual(self.sent, [])

    def test_public_base_url_is_used_when_set(self):
        with mock.patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://spotter.example.edu/"}):
            self.client.post(
                "/forgot-password",
                data={"email": EMAIL},
                headers={"Host": "evil.example.com"},
            )
        self.assertTrue(self.sent[0][2].startswith("https://spotter.example.edu/reset-password/"))


if __name__ == "__main__":
    unittest.main()
