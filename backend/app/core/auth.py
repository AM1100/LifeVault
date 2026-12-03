import hashlib
import hmac
import logging
import secrets
from collections import OrderedDict, deque
from datetime import timedelta
from threading import Lock
from time import monotonic

from sqlalchemy import delete, insert, select, update

from app.core.config import Config
from app.core.errors import ApiError
from app.database.engine import Database, new_id, utcnow
from app.models.tables import sessions, users

ITERATIONS = 390_000
logger = logging.getLogger(__name__)

SESSION_COOKIE = "lv_session"
CSRF_COOKIE = "lv_csrf"


def password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    algorithm, iterations, salt, digest = encoded.split("$")
    if algorithm != "pbkdf2_sha256":
        return False
    computed = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        bytes.fromhex(salt),
        int(iterations),
    )
    return hmac.compare_digest(computed, bytes.fromhex(digest))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def unauthorized() -> ApiError:
    return ApiError(401, "UNAUTHORIZED", "An authenticated session is required.")


class LoginLimiter:
    limit = 10
    window = 300
    max_clients = 4096

    def __init__(self):
        self.clients: OrderedDict[str, deque[float]] = OrderedDict()
        self.lock = Lock()

    def attempt(self, client: str) -> None:
        with self.lock:
            now = monotonic()
            cutoff = now - self.window
            while self.clients:
                oldest = next(iter(self.clients.values()))
                if oldest[-1] > cutoff:
                    break
                self.clients.popitem(last=False)
            if client not in self.clients and len(self.clients) >= self.max_clients:
                raise self.rate_error(self.window)
            bucket = self.clients.setdefault(client, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                raise self.rate_error(max(1, int(bucket[0] + self.window - now) + 1))
            bucket.append(now)
            self.clients.move_to_end(client)

    @staticmethod
    def rate_error(seconds: int) -> ApiError:
        return ApiError(
            429,
            "LOGIN_RATE_LIMITED",
            "Too many login attempts. Try again later.",
            headers={"Retry-After": str(seconds)},
        )


class Auth:
    def __init__(self, db: Database, config: Config):
        self.db = db
        self.config = config
        self.limiter = LoginLimiter()
        self.dummy_hash = password_hash(secrets.token_urlsafe(32))

    def bootstrap(self) -> None:
        with self.db.write() as conn:
            if conn.scalar(select(users.c.id).limit(1)) is not None:
                return
            password = self.config.admin_password
            if not password:
                logger.warning("No admin account exists. Set LIFEVAULT_ADMIN_PASSWORD and restart.")
                return
            now = utcnow()
            conn.execute(
                insert(users).values(
                    id=new_id(),
                    username=self.config.admin_username,
                    password_hash=password_hash(password),
                    created_at=now,
                    updated_at=now,
                )
            )

    def login(self, username: str, password: str, client: str) -> tuple[str, dict]:
        self.limiter.attempt(client)
        with self.db.read() as conn:
            user = (
                conn.execute(select(users).where(users.c.username == username)).mappings().first()
            )
        correct = verify_password(password, user["password_hash"] if user else self.dummy_hash)
        if not user or not correct:
            raise ApiError(401, "INVALID_CREDENTIALS", "Invalid username or password.")
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = utcnow()
        with self.db.write() as conn:
            current_hash = conn.scalar(
                select(users.c.password_hash).where(users.c.id == user["id"])
            )
            if current_hash != user["password_hash"]:
                raise ApiError(401, "INVALID_CREDENTIALS", "Invalid username or password.")
            conn.execute(delete(sessions).where(sessions.c.expires_at <= now))
            conn.execute(
                insert(sessions).values(
                    id=token_hash(token),
                    user_id=user["id"],
                    csrf_token=csrf,
                    created_at=now,
                    expires_at=now + timedelta(hours=self.config.session_ttl_hours),
                )
            )
        return token, self.payload(username, csrf)

    @staticmethod
    def payload(username: str, csrf: str) -> dict:
        return {"user": {"username": username}, "csrf_token": csrf}

    def authenticate(self, token: str | None, csrf: str | None, mutating: bool):
        if not token or len(token) > 128:
            raise unauthorized()
        with self.db.read() as conn:
            session = (
                conn.execute(
                    select(sessions, users.c.username)
                    .join(users)
                    .where(sessions.c.id == token_hash(token), sessions.c.expires_at > utcnow())
                )
                .mappings()
                .first()
            )
        if session is None:
            raise unauthorized()
        if mutating and (
            not csrf or not hmac.compare_digest(csrf.encode(), session["csrf_token"].encode())
        ):
            raise ApiError(403, "CSRF_INVALID", "A valid CSRF token is required.")
        return session

    def logout(self, session) -> None:
        with self.db.write() as conn:
            conn.execute(delete(sessions).where(sessions.c.id == session["id"]))

    def change_password(self, session, current: str, replacement: str) -> None:
        user_id = session["user_id"]
        with self.db.read() as conn:
            encoded = conn.scalar(select(users.c.password_hash).where(users.c.id == user_id))
        if not encoded or not verify_password(current, encoded):
            raise ApiError(400, "PASSWORD_INCORRECT", "Current password is incorrect.")
        replacement_hash = password_hash(replacement)
        with self.db.write() as conn:
            changed = conn.execute(
                update(users)
                .where(
                    users.c.id == user_id,
                    users.c.password_hash == encoded,
                )
                .values(password_hash=replacement_hash, updated_at=utcnow())
            )
            if not changed.rowcount:
                raise ApiError(409, "PASSWORD_CHANGED", "The password has changed. Sign in again.")
            conn.execute(delete(sessions).where(sessions.c.user_id == user_id))
