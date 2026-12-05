"""
dashboard_server.py
The job dashboard as a real website: sign in with email + password or Google, every person has their own saved
profile and their own jobs, stored in MongoDB.

Setup (once):   pip install -r requirements.txt        then copy .env.example to .env and fill it in
Run:            python dashboard_server.py
Then open:      http://127.0.0.1:5000

Options:
  --port 5000        port to listen on (the PORT environment variable wins; hosts like Render set it)
  --workers 6        parallel portal downloads per search
  --auto-hours 0     (unused, kept so old commands still work)
"""

import argparse
import gzip
import hmac
import json
import os
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, Response, abort, jsonify, redirect, request, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix

import config as cfg
import geo
import jobs_mongo as store
import users as accounts
from db import connect, ensure_indexes, utcnow
from profile_settings import (MAX_DAYS, MAX_EXPERIENCE_YEARS, MAX_GRAD_YEAR, MAX_ROLES, MIN_GRAD_YEAR, ROLE_GROUPS,
                              normalize_name, normalize_settings)
from search_service import SearchManager

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
SESSION_DAYS = 14
GZIP_MIN_BYTES = 1024

CSP = ("default-src 'self'; script-src 'self' https://accounts.google.com/gsi/client; "
       "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style; "
       "frame-src https://accounts.google.com/gsi/; connect-src 'self' https://accounts.google.com/gsi/; "
       "img-src 'self' https: data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def verify_google_token(token: str, client_id: str) -> dict:
    """Check a Google ID token (signature, audience, expiry) and return its claims. Raises ValueError if invalid."""
    from google.auth.transport import requests as g_requests
    from google.oauth2 import id_token
    return id_token.verify_oauth2_token(token, g_requests.Request(), client_id)


def create_app(db, companies_path: str = "companies.json", config: cfg.Config | None = None, runner=None,
               google_verifier=None, workers: int = 6, min_gap: float = 60, max_concurrent: int = 1) -> Flask:
    config = config or cfg.from_env()
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=config.secret_key, SESSION_COOKIE_NAME="ja_session", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=config.cookie_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(days=SESSION_DAYS), MAX_CONTENT_LENGTH=64 * 1024)
    if config.hosted or os.environ.get("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)      # type: ignore[method-assign]
    verifier = google_verifier or verify_google_token

    companies_cache: dict = {"mtime": None, "list": []}

    def load_companies() -> list[dict]:
        """companies.json, re-read only when the file changes."""
        try:
            mtime = os.path.getmtime(companies_path)
            if companies_cache["mtime"] != mtime:
                with open(companies_path, encoding="utf-8") as f:
                    companies_cache.update(mtime=mtime, list=json.load(f))
        except (OSError, json.JSONDecodeError):
            companies_cache.update(mtime=None, list=[])
        return companies_cache["list"]

    def company_names() -> list[str]:
        return [c.get("name") or c.get("slug") or c.get("url") or "?" for c in load_companies()]

    manager = SearchManager(db, load_companies, workers=workers, runner=runner, min_gap=min_gap,
                            max_concurrent=max_concurrent)

    # ---- helpers -------------------------------------------------------------------------------------------------

    def current_user() -> dict | None:
        uid = session.get("uid")
        return accounts.get_user(db, uid) if uid else None

    def client_ip() -> str:
        return request.remote_addr or ""

    def same_site() -> bool:
        """Refuse clicks that come from another website: a request's Origin must be this site."""
        origin = request.headers.get("Origin")
        return not origin or urlparse(origin).netloc == request.host

    def need_user() -> dict:
        user = current_user()
        if not user:
            abort(401, description="sign in first")
        return user

    def api_error(message: str, status: int):
        return jsonify(error=message), status

    def start_session(user: dict) -> dict:
        session.clear()                                  # new session id after sign-in
        session.permanent = True
        session["uid"] = str(user["_id"])
        session["csrf"] = secrets.token_urlsafe(24)
        return {"user": accounts.public_user(user), "csrf": session["csrf"]}

    def body_json() -> dict:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            abort(400, description="expected a JSON body")
        return body

    def me_payload(user: dict) -> dict:
        return {"user": accounts.public_user(user), "profile": accounts.get_profile(user), "csrf": session.get("csrf", "")}

    @app.before_request
    def guard():
        if request.method in ("POST", "PUT", "DELETE") and request.path.startswith("/api/"):
            if not same_site():
                return api_error("request refused: it did not come from this site", 403)
            public = request.path in ("/api/auth/login", "/api/auth/register", "/api/auth/google")
            if not public:
                if not session.get("uid"):
                    return api_error("sign in first", 401)
                sent = request.headers.get("X-CSRF-Token", "")
                if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
                    return api_error("the page is out of date: reload it and try again", 403)
        return None

    @app.after_request
    def finish(resp: Response):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy", CSP)
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
            if (resp.mimetype == "application/json" and not resp.direct_passthrough
                    and "gzip" in request.headers.get("Accept-Encoding", "")):
                data = resp.get_data()
                if len(data) >= GZIP_MIN_BYTES:
                    resp.set_data(gzip.compress(data, 5))
                    resp.headers["Content-Encoding"] = "gzip"
                    resp.headers["Vary"] = "Accept-Encoding"
        return resp

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(413)
    def http_error(e):
        if request.path.startswith("/api/"):
            return api_error(getattr(e, "description", "error"), e.code or 400)
        return Response("Not found" if e.code == 404 else "Request refused", e.code, mimetype="text/plain")

    @app.errorhandler(accounts.AuthError)
    def auth_error(e: accounts.AuthError):
        return api_error(str(e), e.status)

    # ---- pages ---------------------------------------------------------------------------------------------------

    def page(name: str):
        resp = send_from_directory(STATIC, name)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/")
    def route_index():
        return page("app.html") if current_user() else redirect("/login")

    @app.get("/login")
    def route_login():
        return redirect("/") if current_user() else page("login.html")

    @app.get("/static/<path:name>")
    def route_static(name: str):
        resp = send_from_directory(STATIC, name)
        resp.headers["Cache-Control"] = "no-cache"          # always revalidated (cheap 304) so updates show at once
        return resp

    @app.get("/healthz")
    def route_health():
        db.command("ping")
        return jsonify(ok=True)

    # ---- sign in / sign up ---------------------------------------------------------------------------------------

    @app.get("/api/config")
    def route_config():
        return jsonify(google_client_id=config.google_client_id)

    @app.post("/api/auth/register")
    def route_register():
        body = body_json()
        key = f"reg:{client_ip()}"
        if db.login_attempts.count_documents({"key": key, "at": {"$gte": utcnow() - timedelta(hours=1)}}) >= 10:
            return api_error("Too many new accounts from this address. Try again later.", 429)
        user = accounts.register(db, body.get("email"), body.get("password"), body.get("name"))
        db.login_attempts.insert_one({"key": key, "at": utcnow()})
        return jsonify({**start_session(user), "profile": accounts.get_profile(user)}), 201

    @app.post("/api/auth/login")
    def route_signin():
        body = body_json()
        user = accounts.login(db, body.get("email"), body.get("password"), client_ip())
        return jsonify({**start_session(user), "profile": accounts.get_profile(user)})

    @app.post("/api/auth/google")
    def route_google():
        if not config.google_client_id:
            return api_error("Google sign-in is not set up on this server.", 503)
        token = body_json().get("credential")
        if not isinstance(token, str) or not token:
            return api_error("Google did not send a sign-in token.", 400)
        try:
            claims = verifier(token, config.google_client_id)
        except Exception:
            return api_error("Google sign-in could not be verified. Try again.", 401)
        user = accounts.login_with_google(db, claims)
        return jsonify({**start_session(user), "profile": accounts.get_profile(user)})

    @app.post("/api/auth/logout")
    def route_logout():
        session.clear()
        return jsonify(ok=True)

    # ---- profile -------------------------------------------------------------------------------------------------

    @app.get("/api/me")
    def route_me():
        user = need_user()
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return jsonify(me_payload(user))

    @app.get("/api/meta")
    def route_meta():
        need_user()
        return jsonify(countries=geo.catalogue(), regions=geo.REGION_ORDER, role_groups=ROLE_GROUPS,
                       companies=sorted(set(company_names()), key=str.lower), max_roles=MAX_ROLES,
                       years=list(range(MIN_GRAD_YEAR, MAX_GRAD_YEAR + 1)), max_exp=MAX_EXPERIENCE_YEARS, max_days=MAX_DAYS)

    @app.put("/api/profile")
    def route_profile():
        user = need_user()
        body = body_json()
        try:
            new = normalize_settings(body.get("settings"), accounts.get_profile(user), company_names())
            name = normalize_name(body["name"]) if "name" in body else None
        except ValueError as e:
            return api_error(str(e), 400)
        accounts.save_profile(db, user["_id"], new, name)
        return jsonify(saved=True, settings=new, name=name or user.get("name", ""))

    # ---- jobs ----------------------------------------------------------------------------------------------------

    @app.get("/api/summary")
    def route_summary():
        user = need_user()
        scope = accounts.get_profile(user)["countries"]
        return jsonify(counts=store.tab_counts(db, user["_id"], scope), last_run=store.last_run(db, user["_id"]),
                       facets=store.facets(db, user["_id"], scope), companies_total=len(load_companies()))

    @app.get("/api/jobs")
    def route_jobs():
        user = need_user()
        a = request.args
        try:
            result = store.query_jobs(
                db, user["_id"], tab=a.get("tab", "new"), q=a.get("q", ""), role=a.get("role", ""),
                company=a.get("company", ""), country=a.get("country", ""), job_type=a.get("type", ""),
                exp=a.get("exp", ""), match=a.get("match", ""), batch=a.get("batch", ""), sort=a.get("sort", "best"),
                page=int(a.get("page", 1)), per_page=int(a.get("per_page", store.PAGE_SIZE)),
                scope_countries=accounts.get_profile(user)["countries"])
        except ValueError as e:
            return api_error(str(e), 400)
        if a.get("tab", "new") == "new":
            store.mark_shown(db, user["_id"], [j["job_key"] for j in result["jobs"]])
        return jsonify(result)

    @app.post("/api/jobs/status")
    def route_job_status():
        body = body_json()
        try:
            status = store.set_status(db, need_user()["_id"], str(body.get("job_key", "")), str(body.get("status", "")))
        except ValueError as e:
            return api_error(str(e), 400)
        return jsonify(job_key=body["job_key"], status=status)

    @app.post("/api/jobs/description")
    def route_job_description():
        user = need_user()
        text = store.get_description(db, user["_id"], str(body_json().get("job_key", "")))
        if text is None:
            return api_error("unknown job", 404)
        return jsonify(description=text)

    @app.get("/api/export.csv")
    def route_export_csv():
        user = need_user()
        return Response("﻿" + store.export_csv_text(db, user["_id"]), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=jobs_export.csv"})

    # ---- search --------------------------------------------------------------------------------------------------

    @app.get("/api/search/status")
    def route_search_status():
        user = need_user()
        return jsonify(manager.status(str(user["_id"])))

    @app.post("/api/search")
    def route_search():
        user = need_user()
        body = request.get_json(silent=True)
        current = accounts.get_profile(user)
        changed = False
        if isinstance(body, dict) and "settings" in body:      # Run search: save what is on screen, then start
            try:
                new = normalize_settings(body["settings"], current, company_names())
            except ValueError as e:
                return api_error(str(e), 400)
            if manager.status(str(user["_id"]))["running"]:
                return jsonify(started=False, reason="already running")
            changed = new != current
            if changed:
                accounts.save_profile(db, user["_id"], new)
            current = new
        return jsonify(manager.start(str(user["_id"]), current, force=changed))

    app.manager = manager                                       # type: ignore[attr-defined]
    return app


def main() -> int:
    p = argparse.ArgumentParser(description="Job dashboard website")
    p.add_argument("--companies", default="companies.json")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--workers", type=int, default=int(os.environ.get("SEARCH_WORKERS", "6")),
                   help="parallel portal downloads per search (lower = less memory; SEARCH_WORKERS in .env)")
    p.add_argument("--auto-hours", type=float, default=0, help="unused: every person now starts their own search")
    args = p.parse_args()

    config = cfg.from_env()
    port = args.port or config.port
    try:
        db = connect(config.mongodb_uri, config.mongodb_db)
    except ConnectionError as e:
        print(f"\n{e}\n")
        return 1
    ensure_indexes(db)
    app = create_app(db, args.companies, config, workers=args.workers,
                     max_concurrent=int(os.environ.get("MAX_CONCURRENT_SEARCHES", "1")))
    if config.secret_is_random:
        print("Note: SECRET_KEY is not set, so everyone is signed out whenever the server restarts. Set it in .env.")
    if not config.google_client_id:
        print("Note: GOOGLE_CLIENT_ID is not set, so the 'Continue with Google' button is hidden.")
    print(f"Dashboard: http://{config.host}:{port}   (Ctrl+C to stop)")
    try:
        from waitress import serve
        serve(app, host=config.host, port=port, threads=8)
    except ImportError:
        app.run(host=config.host, port=port, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
