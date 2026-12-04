"""
config.py
Settings come from environment variables, optionally from a `.env` file next to this script (see .env.example).
Nothing secret is ever written into the code.

  MONGODB_URI        MongoDB connection string (Atlas or local).  Default: mongodb://localhost:27017
  MONGODB_DB         database name.                                Default: job_agent
  SECRET_KEY         signs the login cookie. REQUIRED when hosted; a random one is made for local use (logins
                     then end whenever the server restarts).
  GOOGLE_CLIENT_ID   enables "Continue with Google" (OAuth Web client ID from Google Cloud Console)
  COOKIE_SECURE      "1" when served over HTTPS (hosted)
  PORT / HOST        where to listen
"""

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


def load_env_file(path: str | os.PathLike = ".env") -> None:
    """Read KEY=VALUE lines into os.environ (existing environment variables win)."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


@dataclass(frozen=True)
class Config:
    mongodb_uri: str
    mongodb_db: str
    secret_key: str
    secret_is_random: bool
    google_client_id: str
    cookie_secure: bool
    host: str
    port: int
    hosted: bool


def from_env(env_file: str | os.PathLike | None = None) -> Config:
    load_env_file(env_file or Path(__file__).with_name(".env"))
    env = os.environ
    secret = env.get("SECRET_KEY", "").strip()
    hosted = bool(env.get("PORT"))
    return Config(
        mongodb_uri=env.get("MONGODB_URI", "mongodb://localhost:27017").strip(),
        mongodb_db=env.get("MONGODB_DB", "job_agent").strip() or "job_agent",
        secret_key=secret or secrets.token_hex(32),
        secret_is_random=not secret,
        google_client_id=env.get("GOOGLE_CLIENT_ID", "").strip(),
        cookie_secure=env.get("COOKIE_SECURE", "1" if hosted else "0") == "1",
        host=env.get("HOST", "0.0.0.0" if hosted else "127.0.0.1"),
        port=int(env.get("PORT", "5000")),
        hosted=hosted,
    )
