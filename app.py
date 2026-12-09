from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.request
from xml.etree import ElementTree

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for

from account_creation.account_creation.accountlogic import AccountService
from account_creation.account_creation.mailer import send_reset_email
from account_creation.account_creation.parking import SQLiteParkingRepository
from account_creation.account_creation.storage import SQLiteUserRepository


PROJECT_ROOT = Path(__file__).resolve().parent
# Lot IDs come from the CSUF parking API. Live counts are loaded in the browser
# from /api/parking; the figures below are only placeholders shown until then.
STRUCTURES = (
    {"name": "Nutwood Structure", "levels": ('1', '2', '3', '4', '5'), "lot_id": "1", "image": "img/nutwood.svg",
     "spaces": "582", "status": "open", "status_label": "Open"},
    {"name": "State College Structure", "levels": ('1', '2', '3', '4', '5', '6'), "lot_id": "2", "image": "img/state-college.svg",
     "spaces": "1,054", "status": "open", "status_label": "Open"},
    {"name": "Eastside North", "levels": ('1', '2', '3', '4', '5', '6'), "lot_id": "3", "image": "img/eastside-north.svg",
     "spaces": "391", "status": "open", "status_label": "Open"},
    {"name": "Eastside South", "levels": ('1', '2', '3', '4', '5', '6'), "lot_id": "4", "image": "img/eastside-south.svg",
     "spaces": "0", "status": "full", "status_label": "Full"},
    {"name": "S8 / S10", "levels": ('Ground',), "lot_id": "5", "image": "img/s8-s10.svg",
     "spaces": "47", "status": "low", "status_label": "Filling up"},
)
PARKING_STRUCTURES = tuple(structure["name"] for structure in STRUCTURES)
STRUCTURE_IMAGES = {structure["name"]: structure["image"] for structure in STRUCTURES}
# Levels differ by structure. S8 / S10 are ground-level lots, not structures.
STRUCTURE_LEVELS = {structure["name"]: structure["levels"] for structure in STRUCTURES}


CSUF_PARKING_URL = (
    "https://parking.fullerton.edu/ParkingLotCounts/"
    "LotCountsWithLevelWS.asmx/GetAllLotCountsWithLevel"
)
PARKING_CACHE_SECONDS = 60
PARKING_TIMEOUT_SECONDS = 15


class ParkingFeed:
    """Fetches CSUF lot counts and shares one 60-second cache across all users."""

    def __init__(self, fetch=None, clock=time.monotonic):
        self._fetch = fetch or self._fetch_from_csuf
        self._clock = clock
        self._lock = threading.Lock()
        self._fetched_at = None
        self._result = ({"error": "Not loaded"}, 503)

    @staticmethod
    def _fetch_from_csuf():
        # CSUF's server refuses Python's default client name, so we send
        # browser-style headers.
        request = urllib.request.Request(
            CSUF_PARKING_URL,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                ),
                "Accept": "application/json, text/xml;q=0.9, */*;q=0.8",
            },
        )
        with urllib.request.urlopen(request, timeout=PARKING_TIMEOUT_SECONDS) as response:
            text = response.read().decode("utf-8-sig")
        try:
            return json.loads(text)
        except ValueError:
            # Some ASMX services answer in XML. Turn each record into a dict.
            root = ElementTree.fromstring(text)
            rows = []
            for record in root.iter():
                children = list(record)
                if children and not any(list(child) for child in children):
                    rows.append({child.tag.split("}")[-1]: (child.text or "").strip() for child in children})
            return rows

    def get(self):
        with self._lock:
            now = self._clock()
            if self._fetched_at is not None and now - self._fetched_at < PARKING_CACHE_SECONDS:
                return self._result
            self._fetched_at = now
            try:
                data = self._fetch()
                rows = data if isinstance(data, list) else (data or {}).get("d") or (data or {}).get("data") or (data or {}).get("Data")
                if not isinstance(rows, list):
                    raise ValueError("Unexpected API response format")
                self._result = (rows, 200)
            except Exception as error:  # upstream problems must not crash the site
                print("CSUF API:", error)
                self._result = ({"error": "CSUF parking data unavailable"}, 502)
            return self._result


def friendly_time(value):
    """Show a stored ISO timestamp as local time, e.g. 'Dec 8, 10:47 PM'."""
    try:
        moment = datetime.fromisoformat(value).astimezone()
    except (TypeError, ValueError):
        return value
    return f"{moment:%b} {moment.day}, {moment:%I:%M %p}".replace(" 0", " ")


def level_label(level):
    """'Ground' reads as 'Ground level'; numbers read as 'Level 3'."""
    return "Ground level" if level == "Ground" else f"Level {level}"


def load_secret_key():
    """Use SECRET_KEY if set; otherwise keep one in a private local file.

    A key that stays the same across restarts means students stay logged in
    when the server restarts. The file is listed in .gitignore so it is never
    uploaded to GitHub.
    """
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    key_file = PROJECT_ROOT / ".flask_secret_key"
    try:
        key = key_file.read_text().strip()
        if key:
            return key
    except FileNotFoundError:
        pass
    key = secrets.token_hex(32)
    key_file.write_text(key)
    key_file.chmod(0o600)
    return key


def password_stamp(account):
    """A short fingerprint of the password hash, kept in the login cookie.

    When the password changes the fingerprint changes too, so a reset logs
    out every other browser that was signed in to the account.
    """
    return hashlib.sha256(account["password_hash"].encode("utf-8")).hexdigest()[:32]


def create_app(account_service=None, parking_repository=None, reset_email_sender=None, parking_feed=None):
    app = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT),
        static_folder=str(PROJECT_ROOT / "css"),
        static_url_path="/css",
    )
    app.config.update(
        SECRET_KEY=load_secret_key(),
        SESSION_COOKIE_HTTPONLY=True,
        # Browsers won't send the login cookie with form posts from other
        # sites, which blocks cross-site request forgery on our forms.
        SESSION_COOKIE_SAMESITE="Lax",
        # Forms here are tiny; refuse oversized requests.
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    app.jinja_env.filters["friendly_time"] = friendly_time
    app.jinja_env.filters["level_label"] = level_label
    database_path = str(PROJECT_ROOT / "parking_accounts.db")
    service = account_service or AccountService(
        SQLiteUserRepository(database_path)
    )
    parking = parking_repository or SQLiteParkingRepository(database_path)
    send_reset = reset_email_sender or send_reset_email

    def reset_link_base():
        """Where reset links should point.

        Set PUBLIC_BASE_URL (for example https://spotter.example.edu) when the
        site is hosted. Without it, links are only made for local addresses,
        so a forged Host header can't make us email a link to another site.
        """
        configured = os.environ.get("PUBLIC_BASE_URL", "").strip()
        if configured:
            return configured.rstrip("/")
        host = urlsplit(request.host_url).hostname
        if host in ("127.0.0.1", "localhost", "::1"):
            return request.host_url.rstrip("/")
        return None

    def current_user():
        """Return the logged-in account, or None.

        The cookie must still match a real account with the same email, so a
        leftover cookie can never open someone else's account (for example
        after the database is reset and ids are handed out again).
        """
        user_id = session.get("user_id")
        if user_id is None:
            return None
        account = service.repository.get_user_by_id(user_id)
        if (
            account is None
            or account["email"] != session.get("email")
            or not hmac.compare_digest(password_stamp(account), session.get("stamp", ""))
        ):
            session.clear()
            return None
        return account

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if session.get("user_id") or request.path.startswith("/reset-password/"):
            # Pages with personal data or reset links shouldn't be cached.
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(404)
    def not_found(_error):
        return render_template(
            "error.html",
            title="Page not found",
            message="We couldn't find that page. It may have moved, or the link may be wrong.",
        ), 404

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return render_template(
            "error.html",
            title="That didn't work",
            message="That page can't be used that way. Head back and try again.",
        ), 405

    @app.errorhandler(413)
    def too_large(_error):
        return render_template(
            "error.html",
            title="That was too much",
            message="The form you sent was too large. Please shorten it and try again.",
        ), 413

    @app.errorhandler(500)
    def server_error(_error):
        return render_template(
            "error.html",
            title="Something went wrong",
            message="Sorry, something broke on our end. Please try again in a moment.",
        ), 500

    feed = parking_feed or ParkingFeed()

    @app.get("/api/parking")
    def parking_availability():
        body, status = feed.get()
        response = jsonify(body)
        response.status_code = status
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def home():
        return render_template("index.html", structures=STRUCTURES)

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        form_data = {
            "first_name": "",
            "last_name": "",
            "email": "",
        }
        if request.method == "GET":
            return render_template("signup.html", form_data=form_data)

        form_data.update(
            first_name=request.form.get("first_name", ""),
            last_name=request.form.get("last_name", ""),
            email=request.form.get("email", ""),
        )
        password = request.form.get("password", "")
        password_confirm = request.form.get("password_confirm", "")

        if password != password_confirm:
            return (
                render_template(
                    "signup.html",
                    form_data=form_data,
                    error_message="Passwords do not match.",
                ),
                400,
            )

        try:
            service.create_account(
                first_name=form_data["first_name"],
                last_name=form_data["last_name"],
                email=form_data["email"],
                password=password,
            )
        except ValueError as error:
            return (
                render_template(
                    "signup.html",
                    form_data=form_data,
                    error_message=str(error),
                ),
                400,
            )

        return redirect(url_for("login", registered="1"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "")
            password = request.form.get("password", "")
            try:
                user = service.login(email, password)
            except ValueError as error:
                # Only the lockout message is shown as-is. Everything else
                # stays generic so the page never reveals which emails exist.
                message = (
                    str(error)
                    if str(error) == AccountService.LOCKED_MESSAGE
                    else "Invalid email or password."
                )
                return (
                    render_template("login.html", error_message=message),
                    401,
                )
            session.clear()
            account = service.repository.get_user_by_id(user["user_id"])
            session["user_id"] = user["user_id"]
            session["email"] = user["email"]
            session["first_name"] = user["first_name"]
            session["stamp"] = password_stamp(account)
            return redirect(url_for("dashboard"))

        return render_template(
            "login.html",
            success_message=(
                "Account created. Please log in."
                if request.args.get("registered") == "1"
                else "Your password was changed. Please log in with your new password."
                if request.args.get("reset") == "1"
                else None
            ),
        )

    @app.get("/dashboard")
    def dashboard():
        user = current_user()
        if user is None:
            return redirect(url_for("login"))
        user_id = user["user_id"]
        return render_template(
            "dashboard.html",
            first_name=user["first_name"],
            active=parking.get_active(user_id),
            recent=parking.get_recent(user_id),
            parking_structures=PARKING_STRUCTURES,
            structures=STRUCTURES,
            structure_images=STRUCTURE_IMAGES,
            structure_levels=STRUCTURE_LEVELS,
        )

    @app.post("/dashboard/park")
    def log_parking():
        user = current_user()
        if user is None:
            return redirect(url_for("login"))

        structure = request.form.get("structure", "")
        level = request.form.get("level", "")
        if level not in STRUCTURE_LEVELS.get(structure, ()):
            flash("Choose a valid parking structure and level.", "error")
            return redirect(url_for("dashboard"))

        parking.log_parking(user["user_id"], structure, level)
        flash("Your parking location was logged.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/dashboard/leave")
    def mark_left():
        user = current_user()
        if user is None:
            return redirect(url_for("login"))

        if parking.mark_left(user["user_id"]):
            flash("Your parking session is marked as ended.", "success")
        else:
            flash("There is no active parking location to end.", "error")
        return redirect(url_for("dashboard"))

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        if request.method == "GET":
            return render_template("forgot_password.html", sent=False)

        email = request.form.get("email", "")
        reset = service.create_password_reset(email)
        if reset is not None:
            to_address, token = reset
            base = reset_link_base()
            if base is None:
                app.logger.error(
                    "Password reset requested but PUBLIC_BASE_URL is not set; no email sent."
                )
            else:
                account = service.repository.get_user_by_email(to_address)
                link = base + url_for("reset_password", token=token)
                send_reset(
                    to_address,
                    account["first_name"],
                    link,
                    AccountService.RESET_LINK_LIFETIME_SECONDS // 60,
                )
        # Same answer whether or not the email has an account.
        return render_template("forgot_password.html", sent=True)

    @app.route("/reset-password/<token>", methods=["GET", "POST"])
    def reset_password(token):
        try:
            service.check_password_reset_token(token)
        except ValueError as error:
            return render_template(
                "reset_password.html", token=None, error_message=str(error)
            ), 400

        if request.method == "GET":
            return render_template("reset_password.html", token=token)

        password = request.form.get("password", "")
        if password != request.form.get("password_confirm", ""):
            return render_template(
                "reset_password.html", token=token, error_message="Passwords do not match."
            ), 400
        try:
            service.reset_password(token, password)
        except ValueError as error:
            return render_template(
                "reset_password.html", token=token, error_message=str(error)
            ), 400

        session.clear()
        return redirect(url_for("login", reset="1"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
