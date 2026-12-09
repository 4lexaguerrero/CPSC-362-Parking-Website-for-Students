import sqlite3
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from app import create_app
from account_creation.account_creation.accountlogic import AccountService
from account_creation.account_creation.parking import SQLiteParkingRepository
from account_creation.account_creation.storage import (
    InMemoryUserRepository,
    SQLiteUserRepository,
)


PASSWORD = "StrongPass123!"


class LoginLockoutTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.repository = SQLiteUserRepository(str(Path(self.directory.name) / "users.db"))
        self.service = AccountService(self.repository)
        self.service.create_account("Alexa", "Guerrero", "alexa@csu.fullerton.edu", PASSWORD)

    def tearDown(self):
        self.directory.cleanup()

    def fail_login(self, times):
        for _ in range(times):
            with self.assertRaises(ValueError):
                self.service.login("alexa@csu.fullerton.edu", "wrong-password")

    def test_wrong_passwords_lock_temporarily_without_crashing(self):
        self.fail_login(AccountService.MAX_LOGIN_ATTEMPTS - 1)
        with self.assertRaises(ValueError) as caught:
            self.service.login("alexa@csu.fullerton.edu", "wrong-password")
        self.assertEqual(str(caught.exception), AccountService.LOCKED_MESSAGE)

        # While locked, even the right password is refused.
        with self.assertRaises(ValueError):
            self.service.login("alexa@csu.fullerton.edu", PASSWORD)

    def test_lock_expires_and_right_password_works_again(self):
        self.fail_login(AccountService.MAX_LOGIN_ATTEMPTS)
        account = self.repository.get_user_by_email("alexa@csu.fullerton.edu")
        account["locked_until"] = time.time() - 1
        self.repository.update_user(account)

        user = self.service.login("alexa@csu.fullerton.edu", PASSWORD)
        self.assertEqual(user["email"], "alexa@csu.fullerton.edu")
        account = self.repository.get_user_by_email("alexa@csu.fullerton.edu")
        self.assertEqual(account["failed_login_attempts"], 0)
        self.assertIsNone(account["locked_until"])

    def test_old_permanent_verification_lock_is_cleared(self):
        account = self.repository.get_user_by_email("alexa@csu.fullerton.edu")
        account["email_verification_required"] = True
        account["failed_login_attempts"] = 5
        self.repository.update_user(account)

        user = self.service.login("alexa@csu.fullerton.edu", PASSWORD)
        self.assertEqual(user["first_name"], "Alexa")

    def test_existing_database_gets_locked_until_column(self):
        path = str(Path(self.directory.name) / "old.db")
        with closing(sqlite3.connect(path)) as connection:
            connection.execute(
                """
                CREATE TABLE users (
                    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    first_name TEXT NOT NULL, last_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                    failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                    email_verification_required INTEGER NOT NULL DEFAULT 0,
                    verification_code_hash TEXT, verification_code_expires_at REAL
                )
                """
            )
            connection.commit()

        service = AccountService(SQLiteUserRepository(path))
        service.create_account("Jose", "Garcia", "jose@csu.fullerton.edu", PASSWORD)
        self.assertEqual(service.login("jose@csu.fullerton.edu", PASSWORD)["first_name"], "Jose")


class InputValidationTests(unittest.TestCase):
    def setUp(self):
        self.service = AccountService(InMemoryUserRepository())

    def test_rejects_malformed_csuf_emails(self):
        for email in (
            "@csu.fullerton.edu",
            "a@b@csu.fullerton.edu",
            "alexa@fullerton.edu",
            "alexa@csu.fullerton.edu.evil.com",
            "al exa@csu.fullerton.edu",
            "",
        ):
            with self.subTest(email=email), self.assertRaises(ValueError):
                self.service.create_account("Alexa", "Guerrero", email, PASSWORD)

    def test_rejects_overly_long_input(self):
        with self.assertRaises(ValueError):
            self.service.create_account("A" * 51, "Guerrero", "alexa@csu.fullerton.edu", PASSWORD)
        with self.assertRaises(ValueError):
            self.service.create_account("Alexa", "Guerrero", "alexa@csu.fullerton.edu", "p" * 129)

    def test_email_is_case_insensitive_for_login(self):
        self.service.create_account("Alexa", "Guerrero", "Alexa@CSU.fullerton.edu", PASSWORD)
        user = self.service.login("ALEXA@csu.fullerton.edu", PASSWORD)
        self.assertEqual(user["email"], "alexa@csu.fullerton.edu")


class WebSecurityTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        database = str(Path(self.directory.name) / "site.db")
        self.users = SQLiteUserRepository(database)
        self.parking = SQLiteParkingRepository(database)
        self.service = AccountService(self.users)
        self.service.create_account("Alexa", "Guerrero", "alexa@csu.fullerton.edu", PASSWORD)
        self.service.create_account("Jose", "Garcia", "jose@csu.fullerton.edu", PASSWORD)
        self.app = create_app(self.service, self.parking)
        self.app.config["TESTING"] = True

    def tearDown(self):
        self.directory.cleanup()

    def login(self, client, email):
        return client.post("/login", data={"email": email, "password": PASSWORD})

    def test_students_only_see_their_own_parking(self):
        alexa = self.app.test_client()
        jose = self.app.test_client()
        self.login(alexa, "alexa@csu.fullerton.edu")
        self.login(jose, "jose@csu.fullerton.edu")

        alexa.post("/dashboard/park", data={"structure": "Nutwood Structure", "level": "4"})
        jose.post("/dashboard/park", data={"structure": "Eastside North", "level": "1"})

        alexa_page = alexa.get("/dashboard").data
        jose_page = jose.get("/dashboard").data
        self.assertIn(b"Nutwood Structure, Level 4", alexa_page)
        self.assertNotIn(b"Eastside North, Level 1", alexa_page)
        self.assertIn(b"Eastside North, Level 1", jose_page)
        self.assertNotIn(b"Nutwood Structure, Level 4", jose_page)

        # Jose leaving must not end Alexa's session.
        jose.post("/dashboard/leave")
        self.assertIsNotNone(self.parking.get_active(1))

    def test_cookie_for_a_different_account_is_rejected(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            # Pretend the cookie was made for someone else who had id 2.
            session["user_id"] = 2
            session["email"] = "someone.else@csu.fullerton.edu"
            session["first_name"] = "Someone"

        response = client.get("/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_lockout_shows_message_instead_of_crashing(self):
        client = self.app.test_client()
        for _ in range(AccountService.MAX_LOGIN_ATTEMPTS):
            response = client.post(
                "/login", data={"email": "alexa@csu.fullerton.edu", "password": "nope-nope-nope"}
            )
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"try again in 15 minutes", response.data)

        # Another student is not affected.
        response = self.login(client, "jose@csu.fullerton.edu")
        self.assertEqual(response.headers["Location"], "/dashboard")

    def test_login_error_does_not_reveal_whether_email_exists(self):
        client = self.app.test_client()
        unknown = client.post(
            "/login", data={"email": "nobody@csu.fullerton.edu", "password": PASSWORD}
        )
        wrong = client.post(
            "/login", data={"email": "alexa@csu.fullerton.edu", "password": "wrong-password"}
        )
        self.assertIn(b"Invalid email or password.", unknown.data)
        self.assertIn(b"Invalid email or password.", wrong.data)

    def test_user_input_is_escaped(self):
        client = self.app.test_client()
        response = client.post(
            "/signup",
            data={
                "first_name": "<script>alert(1)</script>",
                "last_name": "Test",
                "email": "xss@csu.fullerton.edu",
                "password": PASSWORD,
                "password_confirm": PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.login(client, "xss@csu.fullerton.edu")
        page = client.get("/dashboard").data
        self.assertNotIn(b"<script>alert(1)</script>", page)
        self.assertIn(b"&lt;script&gt;", page)

    def test_security_headers_and_cookie_settings(self):
        client = self.app.test_client()
        response = client.get("/")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

        response = self.login(client, "alexa@csu.fullerton.edu")
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertEqual(client.get("/dashboard").headers["Cache-Control"], "no-store")

    def test_missing_page_and_oversized_form_get_friendly_pages(self):
        client = self.app.test_client()
        response = client.get("/no-such-page")
        self.assertEqual(response.status_code, 404)
        self.assertIn(b"Page not found", response.data)

        response = client.post("/signup", data={"first_name": "x" * 20000})
        self.assertEqual(response.status_code, 413)

    def test_private_files_are_not_served(self):
        client = self.app.test_client()
        for path in ("/app.py", "/parking_accounts.db", "/.flask_secret_key",
                     "/css/../app.py", "/css/..%2fapp.py"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404)


if __name__ == "__main__":
    unittest.main()
