import sqlite3
from contextlib import closing


class InMemoryUserRepository:
    def __init__(self):
        self._users = {}
        self._users_by_id = {}
        self._next_user_id = 1

    def add_user(self, account):
        email = account["email"]
        account["user_id"] = self._next_user_id
        self._next_user_id += 1
        self._users[email] = account
        self._users_by_id[account["user_id"]] = account
        return account

    def get_user_by_email(self, email):
        return self._users.get(email)

    def get_user_by_id(self, user_id):
        return self._users_by_id.get(user_id)

    def get_user_by_reset_token_hash(self, token_hash):
        for account in self._users.values():
            if token_hash and account.get("reset_token_hash") == token_hash:
                return account
        return None

    def update_user(self, account):
        self._users[account["email"]] = account
        self._users_by_id[account["user_id"]] = account


# Every account column except user_id, with the SQL type used for columns
# added to databases created by older versions of the app.
_COLUMNS = (
    ("first_name", "TEXT NOT NULL"),
    ("last_name", "TEXT NOT NULL"),
    ("email", "TEXT NOT NULL UNIQUE"),
    ("password_hash", "TEXT NOT NULL"),
    ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("email_verification_required", "INTEGER NOT NULL DEFAULT 0"),
    ("verification_code_hash", "TEXT"),
    ("verification_code_expires_at", "REAL"),
    ("locked_until", "REAL"),
    ("reset_token_hash", "TEXT"),
    ("reset_token_expires_at", "REAL"),
    ("reset_requested_at", "REAL"),
)
_COLUMN_NAMES = tuple(name for name, _ in _COLUMNS)
_DEFAULTS = {"failed_login_attempts": 0, "email_verification_required": False}


class SQLiteUserRepository:
    def __init__(self, db_path="parking_accounts.db"):
        self.db_path = db_path
        column_sql = ",\n".join(f"{name} {sql_type}" for name, sql_type in _COLUMNS)
        with closing(sqlite3.connect(self.db_path)) as connection:
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    {column_sql}
                )
                """
            )
            # Databases made by older versions of the app may be missing the
            # newer, optional columns. Add them without touching existing data.
            existing = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
            for name, sql_type in _COLUMNS:
                if name not in existing:
                    connection.execute(f"ALTER TABLE users ADD COLUMN {name} {sql_type}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS users_reset_token ON users (reset_token_hash)"
            )
            connection.commit()

    @staticmethod
    def _values(account):
        values = []
        for name in _COLUMN_NAMES:
            value = account.get(name, _DEFAULTS.get(name))
            if name == "email_verification_required":
                value = int(bool(value))
            values.append(value)
        return values

    def add_user(self, account):
        placeholders = ", ".join("?" for _ in _COLUMN_NAMES)
        try:
            with closing(sqlite3.connect(self.db_path)) as connection:
                with connection:
                    cursor = connection.execute(
                        f"INSERT INTO users ({', '.join(_COLUMN_NAMES)}) VALUES ({placeholders})",
                        self._values(account),
                    )
                    account["user_id"] = cursor.lastrowid
        except sqlite3.IntegrityError as error:
            raise ValueError(
                f"An account with email '{account['email']}' already exists."
            ) from error

        return account

    def _get_one(self, where_column, value):
        with closing(sqlite3.connect(self.db_path)) as connection:
            row = connection.execute(
                f"SELECT user_id, {', '.join(_COLUMN_NAMES)} FROM users "
                f"WHERE {where_column} = ?",
                (value,),
            ).fetchone()
        return self._row_to_user(row)

    def get_user_by_email(self, email):
        return self._get_one("email", email)

    def get_user_by_id(self, user_id):
        return self._get_one("user_id", user_id)

    def get_user_by_reset_token_hash(self, token_hash):
        if not token_hash:
            return None
        return self._get_one("reset_token_hash", token_hash)

    def update_user(self, account):
        assignments = ", ".join(f"{name} = ?" for name in _COLUMN_NAMES)
        with closing(sqlite3.connect(self.db_path)) as connection:
            with connection:
                cursor = connection.execute(
                    f"UPDATE users SET {assignments} WHERE user_id = ?",
                    [*self._values(account), account["user_id"]],
                )
                if cursor.rowcount != 1:
                    raise ValueError(f"Account {account['user_id']} does not exist.")

    @staticmethod
    def _row_to_user(row):
        if row is None:
            return None

        account = {"user_id": row[0]}
        account.update(zip(_COLUMN_NAMES, row[1:]))
        account["email_verification_required"] = bool(
            account["email_verification_required"]
        )
        return account
