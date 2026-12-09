import hashlib
import hmac
import re
import secrets
import time
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


_PASSWORD_HASHER = PasswordHasher()
# Checked against when the email has no account, so a login attempt takes
# about the same time whether or not the account exists.
_DUMMY_HASH = _PASSWORD_HASHER.hash(secrets.token_urlsafe(16))
_CSUF_EMAIL = re.compile(r"[a-z0-9._%+-]+@csu\.fullerton\.edu")


class AccountService:
    MAX_LOGIN_ATTEMPTS = 5
    LOCKOUT_SECONDS = 15 * 60
    VERIFICATION_CODE_LIFETIME_SECONDS = 600
    MAX_NAME_LENGTH = 50
    MAX_EMAIL_LENGTH = 254
    MAX_PASSWORD_LENGTH = 128
    LOCKED_MESSAGE = "Too many failed login attempts. Please try again in 15 minutes."
    RESET_LINK_LIFETIME_SECONDS = 30 * 60
    RESET_REQUEST_COOLDOWN_SECONDS = 60
    RESET_INVALID_MESSAGE = (
        "This reset link is invalid or has expired. Please request a new one."
    )

    def __init__(self, repository, email_sender=None):
        self.repository = repository
        self.email_sender = email_sender

    def create_account(self, first_name, last_name, email, password):
        first_name = self._clean_name(first_name, "first name")
        last_name = self._clean_name(last_name, "last name")
        email = self._clean_email(email)
        self._validate_password(password)

        if self.repository.get_user_by_email(email):
            raise ValueError(f"An account with email '{email}' already exists.")

        account = {
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "password_hash": self._hash_password(password),
        }

        return self.repository.add_user(account)

    def login(self, email, password):
        email = self._clean_email(email)
        account = self.repository.get_user_by_email(email)

        if account is None:
            if isinstance(password, str):
                try:
                    _PASSWORD_HASHER.verify(_DUMMY_HASH, password)
                except VerificationError:
                    pass
            raise ValueError("Invalid email or password.")

        if account.get("email_verification_required"):
            if self.email_sender is not None:
                raise ValueError("Email verification is required before you can log in.")
            # Without an email sender no code can ever arrive, so an old
            # verification lock would block the account forever. Clear it.
            account["email_verification_required"] = False
            account["failed_login_attempts"] = 0

        if account.get("locked_until") and time.time() < account["locked_until"]:
            raise ValueError(self.LOCKED_MESSAGE)

        password_matches = False
        if isinstance(password, str):
            try:
                password_matches = _PASSWORD_HASHER.verify(
                    account["password_hash"], password
                )
            except VerifyMismatchError:
                pass
            except InvalidHashError:
                legacy_hash = hashlib.sha256(password.encode("utf-8")).hexdigest()
                if hmac.compare_digest(account["password_hash"], legacy_hash):
                    account["password_hash"] = self._hash_password(password)
                    password_matches = True
            except VerificationError:
                pass

        if not password_matches:
            failed_attempts = account.get("failed_login_attempts", 0) + 1
            account["failed_login_attempts"] = failed_attempts

            if failed_attempts >= self.MAX_LOGIN_ATTEMPTS:
                if self.email_sender is None:
                    # Temporary lock that expires on its own.
                    account["failed_login_attempts"] = 0
                    account["locked_until"] = time.time() + self.LOCKOUT_SECONDS
                    self.repository.update_user(account)
                    raise ValueError(self.LOCKED_MESSAGE)

                account["email_verification_required"] = True
                self.repository.update_user(account)
                self._send_login_verification(account)
                raise ValueError(
                    "Too many failed login attempts. A verification code was sent by email."
                )

            self.repository.update_user(account)
            raise ValueError("Invalid email or password.")

        account["failed_login_attempts"] = 0
        account["locked_until"] = None
        self.repository.update_user(account)
        return {
            "user_id": account["user_id"],
            "first_name": account["first_name"],
            "last_name": account["last_name"],
            "email": account["email"],
        }

    def create_password_reset(self, email):
        """Start a password reset and return (email, token), or None.

        Returns None when there's nothing to send: the email isn't a valid
        CSUF address, has no account, or asked for a link less than a minute
        ago. Callers must show the same message either way so the page never
        reveals which emails have accounts.

        Only a hash of the token is stored, so someone who reads the database
        still can't use a reset link.
        """
        try:
            email = self._clean_email(email)
        except ValueError:
            return None

        account = self.repository.get_user_by_email(email)
        if account is None:
            return None

        now = time.time()
        last_request = account.get("reset_requested_at") or 0
        if now - last_request < self.RESET_REQUEST_COOLDOWN_SECONDS:
            return None

        token = secrets.token_urlsafe(32)
        account["reset_token_hash"] = self._hash_token(token)
        account["reset_token_expires_at"] = now + self.RESET_LINK_LIFETIME_SECONDS
        account["reset_requested_at"] = now
        self.repository.update_user(account)
        return account["email"], token

    def check_password_reset_token(self, token):
        """Return the account for a usable reset token, or raise ValueError."""
        if not isinstance(token, str) or not token or len(token) > 128:
            raise ValueError(self.RESET_INVALID_MESSAGE)

        account = self.repository.get_user_by_reset_token_hash(self._hash_token(token))
        if account is None:
            raise ValueError(self.RESET_INVALID_MESSAGE)

        if time.time() >= (account.get("reset_token_expires_at") or 0):
            raise ValueError(self.RESET_INVALID_MESSAGE)

        return account

    def reset_password(self, token, new_password):
        """Set a new password using a reset token. Each link works only once."""
        account = self.check_password_reset_token(token)
        self._validate_password(new_password)

        account["password_hash"] = self._hash_password(new_password)
        account["reset_token_hash"] = None
        account["reset_token_expires_at"] = None
        # Proving you own the email also lifts any login lock.
        account["failed_login_attempts"] = 0
        account["locked_until"] = None
        account["email_verification_required"] = False
        self.repository.update_user(account)
        return account

    @staticmethod
    def _hash_token(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def verify_login_email(self, email, verification_code):
        email = self._clean_email(email)
        account = self.repository.get_user_by_email(email)

        if account is None or not account.get("email_verification_required"):
            raise ValueError("There is no pending email verification for this account.")

        if time.time() >= account.get("verification_code_expires_at", 0):
            raise ValueError("The verification code expired. Request a new code.")

        if not isinstance(verification_code, str):
            raise ValueError("The verification code is invalid.")

        code_hash = hashlib.sha256(verification_code.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(account["verification_code_hash"], code_hash):
            raise ValueError("The verification code is invalid.")

        account["email_verification_required"] = False
        account["failed_login_attempts"] = 0
        account.pop("verification_code_hash", None)
        account.pop("verification_code_expires_at", None)
        self.repository.update_user(account)

    def resend_login_verification(self, email):
        email = self._clean_email(email)
        account = self.repository.get_user_by_email(email)

        if account is None or not account.get("email_verification_required"):
            raise ValueError("There is no pending email verification for this account.")

        self._send_login_verification(account)

    def _send_login_verification(self, account):
        if self.email_sender is None:
            raise RuntimeError("An email sender must be configured to send verification codes.")

        verification_code = str(secrets.randbelow(1_000_000)).zfill(6)
        self.email_sender(account["email"], verification_code)
        account["verification_code_hash"] = hashlib.sha256(
            verification_code.encode("utf-8")
        ).hexdigest()
        account["verification_code_expires_at"] = (
            time.time() + self.VERIFICATION_CODE_LIFETIME_SECONDS
        )
        self.repository.update_user(account)

    def _clean_name(self, value, field_name):
        if not isinstance(value, str) or value.strip() == "":
            raise ValueError(f"{field_name.capitalize()} is required.")
        value = value.strip()
        if len(value) > self.MAX_NAME_LENGTH:
            raise ValueError(
                f"{field_name.capitalize()} must be {self.MAX_NAME_LENGTH} characters or fewer."
            )
        return value

    def _clean_email(self, email):
        if not isinstance(email, str) or email.strip() == "":
            raise ValueError("Email is required.")

        email = email.strip().lower()
        if "@" not in email:
            raise ValueError("Email must include @.")

        if len(email) > self.MAX_EMAIL_LENGTH:
            raise ValueError("Email is too long.")

        # Accept a CSUF student email only, such as name@csu.fullerton.edu.
        if not _CSUF_EMAIL.fullmatch(email):
            raise ValueError("Email must be a CSUF student email.")

        return email

    def _validate_password(self, password):
        if not isinstance(password, str) or len(password) < 10:
            raise ValueError("Password must be at least 10 characters long.")
        if len(password) > self.MAX_PASSWORD_LENGTH:
            raise ValueError(
                f"Password must be {self.MAX_PASSWORD_LENGTH} characters or fewer."
            )
        
    @staticmethod
    def _hash_password(password):
        return _PASSWORD_HASHER.hash(password)
