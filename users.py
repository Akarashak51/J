"""
users.py
Accounts: sign up with email + password, sign in, sign in with Google, and each person's saved search profile.
No Flask in here, so it can be tested on its own. Passwords are never stored: only a salted scrypt hash.
"""

import re
from datetime import timedelta

from bson import ObjectId
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

from db import utcnow
from profile_settings import DEFAULT_PROFILE, normalize_name

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}$")
MIN_PASSWORD = 8
MAX_PASSWORD = 128
MAX_FAILED = 5                       # wrong passwords allowed ...
LOCK_WINDOW = timedelta(minutes=15)  # ... per email and per address within this window
# Checked against a dummy hash when the email is unknown, so timing does not reveal which emails have accounts.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


class AuthError(Exception):
    """Something the person can fix; the message is safe to show."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def normalize_email(value: object) -> str:
    if not isinstance(value, str):
        raise AuthError("Enter a valid email address.")
    email = value.strip().lower()
    if not EMAIL_RE.match(email):
        raise AuthError("Enter a valid email address.")
    return email


def check_password_rules(password: object) -> str:
    if not isinstance(password, str):
        raise AuthError("Enter a password.")
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters for the password.")
    if len(password) > MAX_PASSWORD:
        raise AuthError(f"The password can be at most {MAX_PASSWORD} characters.")
    if password.strip() == "" or password.lower() in {"password", "12345678", "123456789", "qwertyui", "password1"}:
        raise AuthError("Choose a password that is harder to guess.")
    return password


def _new_user_doc(email: str, name: str) -> dict:
    now = utcnow()
    return {"email": email, "name": name, "created_at": now, "last_login": now, "profile": dict(DEFAULT_PROFILE)}


def public_user(user: dict) -> dict:
    """What the browser may know about a user (never the password hash)."""
    return {"id": str(user["_id"]), "email": user["email"], "name": user.get("name", ""),
            "picture": user.get("picture", ""), "has_password": bool(user.get("password_hash")),
            "google": bool(user.get("google_sub")), "created_at": user["created_at"].isoformat() + "Z"}


def get_user(db, user_id: str | ObjectId) -> dict | None:
    try:
        oid = user_id if isinstance(user_id, ObjectId) else ObjectId(str(user_id))
    except Exception:
        return None
    return db.users.find_one({"_id": oid})


def register(db, email: object, password: object, name: object) -> dict:
    email = normalize_email(email)
    password = check_password_rules(password)
    try:
        clean_name = normalize_name(name)
    except ValueError as e:
        raise AuthError(str(e)) from None
    doc = _new_user_doc(email, clean_name)
    doc["password_hash"] = generate_password_hash(password)
    try:
        doc["_id"] = db.users.insert_one(doc).inserted_id
    except DuplicateKeyError:
        raise AuthError("An account with this email already exists. Sign in instead.", 409) from None
    return doc


# ---- slowing down password guessing ------------------------------------------------------------------------------

def _attempt_keys(email: str, ip: str) -> list[str]:
    return [f"email:{email}", f"ip:{ip}"]


def _too_many_attempts(db, email: str, ip: str) -> bool:
    since = utcnow() - LOCK_WINDOW
    return any(db.login_attempts.count_documents({"key": k, "at": {"$gte": since}}) >= MAX_FAILED
               for k in _attempt_keys(email, ip))


def _record_failure(db, email: str, ip: str) -> None:
    now = utcnow()
    db.login_attempts.insert_many([{"key": k, "at": now} for k in _attempt_keys(email, ip)])


def _clear_failures(db, email: str) -> None:
    db.login_attempts.delete_many({"key": f"email:{email}"})


def login(db, email: object, password: object, ip: str = "") -> dict:
    email = normalize_email(email)
    if not isinstance(password, str) or not password:
        raise AuthError("Enter your password.")
    if _too_many_attempts(db, email, ip):
        raise AuthError("Too many wrong attempts. Wait 15 minutes, then try again.", 429)
    user = db.users.find_one({"email": email})
    stored = (user or {}).get("password_hash") or _DUMMY_HASH
    ok = check_password_hash(stored, password) and bool(user and user.get("password_hash"))
    if not ok:
        _record_failure(db, email, ip)
        if user and not user.get("password_hash") and user.get("google_sub"):
            raise AuthError("This account uses Google. Choose Continue with Google.", 401)
        raise AuthError("Wrong email or password.", 401)
    _clear_failures(db, email)
    db.users.update_one({"_id": user["_id"]}, {"$set": {"last_login": utcnow()}})
    return user


def login_with_google(db, claims: dict) -> dict:
    """`claims` are the verified fields of a Google ID token. Creates the account on first use, and links Google to an
    existing email account (Google has verified that the person owns that email)."""
    sub, email = claims.get("sub"), claims.get("email")
    if not sub or not email or claims.get("email_verified") is not True:
        raise AuthError("Google did not confirm your email address.", 401)
    email = normalize_email(email)
    user = db.users.find_one({"google_sub": sub}) or db.users.find_one({"email": email})
    picture = claims.get("picture") if str(claims.get("picture", "")).startswith("https://") else ""
    if user is None:
        name = " ".join(str(claims.get("name") or email.split("@")[0]).split())[:80] or "Google user"
        doc = _new_user_doc(email, name)
        doc.update(google_sub=sub, picture=picture)
        try:
            doc["_id"] = db.users.insert_one(doc).inserted_id
        except DuplicateKeyError:                      # two sign-ins at the same moment: use the one that won
            return db.users.find_one({"email": email})
        return doc
    if user.get("google_sub") and user["google_sub"] != sub:
        raise AuthError("This email is linked to a different Google account.", 409)
    update = {"last_login": utcnow(), "google_sub": sub}
    if picture:
        update["picture"] = picture
    db.users.update_one({"_id": user["_id"]}, {"$set": update})
    return {**user, **update}


# ---- profile ------------------------------------------------------------------------------------------------------

def get_profile(user: dict) -> dict:
    # accounts saved before strict countries may still carry the old "include remote / unclear" switches: ignore them
    return {**DEFAULT_PROFILE, **(user.get("profile") or {}), "include_remote": False, "include_unknown_location": False}


def save_profile(db, user_id: ObjectId, profile: dict, name: str | None = None) -> None:
    update = {"profile": profile}
    if name is not None:
        update["name"] = name
    db.users.update_one({"_id": user_id}, {"$set": update})
