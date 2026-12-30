"""
Hardened Flask backend for FairShare & AI Image Studio.

Enforces all 5 critical security practices:
1. All API keys & credentials stay strictly on the server via environment variables / proxy routes.
2. Passwords are hashed exclusively with Argon2id (fail-closed if argon2-cffi is missing).
3. Explicit roles ('user', 'admin'; per-group 'member', 'admin') checked server-side on every protected route.
4. Sliding-window rate limiting on auth routes and API/AI endpoints.
5. Strictly parameterized SQLite queries + LLM/image prompt sanitization & system-instruction separation.
"""

from __future__ import annotations

import datetime as dt
import functools
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

from flask import Flask, Response, g, jsonify, make_response, request, send_from_directory
from werkzeug.exceptions import HTTPException

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
except ImportError:
    pass

from db import Database
from security import (
    ALLOWED_IMAGE_RATIOS,
    ALLOWED_IMAGE_STYLES,
    ARGON2_AVAILABLE,
    Argon2UnavailableError,
    VALID_CATEGORIES,
    VALID_CURRENCIES,
    VALID_CYCLES,
    VALID_GROUP_ROLES,
    VALID_ROLES,
    VALID_SPLIT_MODES,
    SlidingWindowRateLimiter,
    build_safe_llm_messages,
    clean_text,
    generate_session_token,
    hash_password,
    hash_session_token,
    password_needs_rehash,
    sanitize_image_prompt,
    validate_email,
    validate_password_policy,
    validate_room_code,
    validate_upi_id,
    verify_password,
)


APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
AI_STUDIO_ROOT = os.path.join(APP_ROOT, "Ai image maker")
SESSION_COOKIE_NAME = "fs_session"


def _parse_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def create_app(test_config: Optional[Dict[str, Any]] = None) -> Flask:
    app = Flask(__name__, static_folder=None)

    session_secret = os.environ.get("SESSION_SECRET", "").strip()
    if not session_secret or session_secret.startswith("replace-with-"):
        # Ephemeral CSPRNG secret for local dev only — never a weak static string
        session_secret = secrets.token_urlsafe(48)

    db_path = os.environ.get("DATABASE_PATH", os.path.join(os.path.dirname(__file__), "data", "app.db"))
    allowed_origins = {
        o.strip().rstrip("/")
        for o in os.environ.get("ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",")
        if o.strip()
    }

    app.config.update(
        SESSION_SECRET=session_secret,
        COOKIE_SECURE=_parse_bool(os.environ.get("COOKIE_SECURE"), False),
        SESSION_TTL_SECONDS=60 * 60 * 24,            # 24h
        SESSION_REMEMBER_TTL_SECONDS=60 * 60 * 24 * 30,  # 30d
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,          # 1 MiB JSON request cap
        ALLOWED_ORIGINS=allowed_origins,
        DATABASE_PATH=db_path,
        BOOTSTRAP_ADMIN_EMAIL=os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip(),
        BOOTSTRAP_ADMIN_PASSWORD=os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", ""),
        BOOTSTRAP_ADMIN_NAME=os.environ.get("BOOTSTRAP_ADMIN_NAME", "Admin").strip() or "Admin",
        FIREBASE_PUBLIC_CONFIG={
            "apiKey": os.environ.get("FIREBASE_API_KEY", "").strip(),
            "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", "").strip(),
            "projectId": os.environ.get("FIREBASE_PROJECT_ID", "").strip(),
            "storageBucket": os.environ.get("FIREBASE_STORAGE_BUCKET", "").strip(),
            "messagingSenderId": os.environ.get("FIREBASE_MESSAGING_SENDER_ID", "").strip(),
            "appId": os.environ.get("FIREBASE_APP_ID", "").strip(),
            "measurementId": os.environ.get("FIREBASE_MEASUREMENT_ID", "").strip(),
        },
        LLM_API_KEY=os.environ.get("LLM_API_KEY", "").strip(),
        LLM_API_BASE_URL=os.environ.get("LLM_API_BASE_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/"),
        LLM_MODEL=os.environ.get("LLM_MODEL", "gemini-2.0-flash").strip(),
        IMAGE_API_KEY=os.environ.get("IMAGE_API_KEY", "").strip(),
        IMAGE_PROVIDER_BASE_URL=os.environ.get("IMAGE_PROVIDER_BASE_URL", "https://image.pollinations.ai/prompt").rstrip("/"),
    )

    if test_config:
        app.config.update(test_config)

    db = Database(app.config["DATABASE_PATH"])
    limiter = SlidingWindowRateLimiter()
    app.extensions["db"] = db
    app.extensions["limiter"] = limiter

    # Optional one-time bootstrap admin from environment variables (never hardcoded)
    if (
        ARGON2_AVAILABLE
        and app.config["BOOTSTRAP_ADMIN_EMAIL"]
        and app.config["BOOTSTRAP_ADMIN_PASSWORD"]
        and not db.has_any_admin()
    ):
        admin_email = validate_email(app.config["BOOTSTRAP_ADMIN_EMAIL"])
        if admin_email and not db.get_user_auth_by_email(admin_email):
            pw_err = validate_password_policy(app.config["BOOTSTRAP_ADMIN_PASSWORD"])
            if pw_err is None:
                db.create_user(
                    name=clean_text(app.config["BOOTSTRAP_ADMIN_NAME"], 80) or "Admin",
                    email=admin_email,
                    password_hash=hash_password(app.config["BOOTSTRAP_ADMIN_PASSWORD"]),
                    role="admin",
                )

    # ------------------------------------------------------------------
    # Helpers: Client IP, Auth Session, CORS, CSRF, Rate Limits
    # ------------------------------------------------------------------
    def client_ip() -> str:
        # Use remote_addr directly unless deployed behind a trusted reverse proxy
        return request.remote_addr or "unknown"

    def extract_session_token() -> Optional[str]:
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
        if cookie_tok:
            return cookie_tok.strip()
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return auth_header[7:].strip() or None
        return None

    def get_current_user() -> Optional[Dict[str, Any]]:
        if hasattr(g, "_current_user"):
            return g._current_user
        raw_tok = extract_session_token()
        if not raw_tok:
            g._current_user = None
            return None
        tok_hash = hash_session_token(raw_tok, app.config["SESSION_SECRET"])
        user = db.get_session_user(tok_hash)
        g._current_user = user
        return user

    def set_session_cookie(resp: Response, raw_token: str, max_age: int) -> None:
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            raw_token,
            max_age=max_age,
            httponly=True,
            secure=bool(app.config["COOKIE_SECURE"]),
            samesite="Lax",
            path="/",
        )

    def clear_session_cookie(resp: Response) -> None:
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/", samesite="Lax", httponly=True)

    def rate_limit(bucket: str, limit: int, window_seconds: int, use_user: bool = False):
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                identity = client_ip()
                if use_user:
                    u = get_current_user()
                    if u:
                        identity = f"user:{u['id']}"
                key = f"{bucket}:{identity}"
                allowed, remaining, retry_after, reset_at = limiter.check(key, limit, window_seconds)
                if not allowed:
                    db.log_audit(
                        (get_current_user() or {}).get("id"),
                        (get_current_user() or {}).get("role", "anonymous"),
                        "rate_limit_blocked",
                        "endpoint",
                        bucket,
                        f"limit={limit}/{window_seconds}s",
                        client_ip(),
                    )
                    resp = jsonify({
                        "error": "Too many requests. Please slow down and try again shortly.",
                        "retryAfter": retry_after,
                    })
                    resp.status_code = 429
                    resp.headers["Retry-After"] = str(retry_after)
                    resp.headers["X-RateLimit-Limit"] = str(limit)
                    resp.headers["X-RateLimit-Remaining"] = "0"
                    resp.headers["X-RateLimit-Reset"] = str(reset_at)
                    return resp
                result = make_response(fn(*args, **kwargs))
                result.headers["X-RateLimit-Limit"] = str(limit)
                result.headers["X-RateLimit-Remaining"] = str(remaining)
                result.headers["X-RateLimit-Reset"] = str(reset_at)
                return result
            return wrapper
        return decorator

    def require_auth(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            user = get_current_user()
            if not user:
                return jsonify({"error": "Authentication required."}), 401
            return fn(*args, **kwargs)
        return wrapper

    def require_role(required_role: str):
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                user = get_current_user()
                if not user:
                    return jsonify({"error": "Authentication required."}), 401
                if user["role"] != required_role:
                    db.log_audit(
                        user["id"],
                        user["role"],
                        "forbidden_access",
                        "role_gate",
                        request.path,
                        f"required={required_role}",
                        client_ip(),
                    )
                    return jsonify({"error": "Forbidden: insufficient permissions."}), 403
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    def authorize_group(group_id: str, min_role: str = "member") -> Optional[Response]:
        """Server-side group membership & RBAC verification. Returns error Response or None."""
        user = get_current_user()
        if not user:
            return make_response(jsonify({"error": "Authentication required."}), 401)
        if user["role"] == "admin":
            return None  # Global admin
        group_role = db.get_group_member_role(group_id, user["id"])
        if group_role is None:
            db.log_audit(
                user["id"], user["role"], "forbidden_group_access", "group", group_id,
                f"required={min_role}, actual=none", client_ip(),
            )
            return make_response(jsonify({"error": "Forbidden: you are not a member of this group."}), 403)
        if min_role == "admin" and group_role != "admin":
            db.log_audit(
                user["id"], user["role"], "forbidden_group_admin", "group", group_id,
                f"required=admin, actual={group_role}", client_ip(),
            )
            return make_response(jsonify({"error": "Forbidden: group admin role required."}), 403)
        return None

    # ------------------------------------------------------------------
    # Global Request & Response Security Middleware
    # ------------------------------------------------------------------
    @app.before_request
    def enforce_csrf_and_origin() -> Optional[Response]:
        if request.method == "OPTIONS":
            origin = request.headers.get("Origin", "").rstrip("/")
            if origin and origin in app.config["ALLOWED_ORIGINS"]:
                resp = make_response("", 204)
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Credentials"] = "true"
                resp.headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,PATCH,DELETE,OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type,Authorization"
                return resp
            return None

        # Protect cookie-authenticated state-changing requests against CSRF
        if request.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("Origin", "").rstrip("/")
            if origin:
                same_host = request.host_url.rstrip("/")
                if origin != same_host and origin not in app.config["ALLOWED_ORIGINS"]:
                    return jsonify({"error": "Cross-origin request blocked."}), 403
        return None

    @app.after_request
    def apply_security_headers(resp: Response) -> Response:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Permissions-Policy"] = "geolocation=(), microphone=(self), camera=(self)"
        if app.config["COOKIE_SECURE"]:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            origin = request.headers.get("Origin", "").rstrip("/")
            if origin and origin in app.config["ALLOWED_ORIGINS"]:
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Credentials"] = "true"
                resp.headers["Vary"] = "Origin"
        return resp

    @app.errorhandler(413)
    def payload_too_large(_e: Exception):
        return jsonify({"error": "Request body too large (max 1 MiB)."}), 413

    @app.errorhandler(Argon2UnavailableError)
    def argon2_missing(e: Argon2UnavailableError):
        return jsonify({"error": str(e)}), 503

    @app.errorhandler(Exception)
    def handle_unexpected(e: Exception):
        if isinstance(e, HTTPException):
            return jsonify({"error": e.name}), e.code or 500
        # Never leak stack traces, SQL errors, or secrets to clients
        app.logger.exception("Unhandled error: %s", type(e).__name__)
        return jsonify({"error": "An internal server error occurred."}), 500

    # ------------------------------------------------------------------
    # Static Frontend Hosting (strictly allowlisted, blocks server/.env/.git)
    # ------------------------------------------------------------------
    @app.get("/")
    @app.get("/index.html")
    def serve_fairshare():
        return send_from_directory(APP_ROOT, "index.html")

    @app.get("/ai-studio/")
    @app.get("/ai-studio/<path:filename>")
    def serve_ai_studio(filename: str = "index.html"):
        allowed_top = {"index.html", "login.html", "dashboard.html"}
        allowed_prefixes = ("assets/", "css/", "js/")
        normalized = filename.replace("\\", "/").lstrip("/")
        if normalized in allowed_top or any(normalized.startswith(p) for p in allowed_prefixes):
            if ".." in normalized.split("/"):
                return jsonify({"error": "Forbidden."}), 403
            return send_from_directory(AI_STUDIO_ROOT, normalized)
        return jsonify({"error": "Not found."}), 404

    # ------------------------------------------------------------------
    # 1. Public Runtime Config & Health (NEVER exposes private API keys!)
    # ------------------------------------------------------------------
    @app.get("/api/health")
    @rate_limit("health", limit=60, window_seconds=60)
    def api_health():
        return jsonify({
            "status": "ok",
            "argon2Available": ARGON2_AVAILABLE,
        })

    @app.get("/api/config")
    @rate_limit("config", limit=30, window_seconds=60)
    def api_config():
        fb = app.config["FIREBASE_PUBLIC_CONFIG"]
        firebase_ready = bool(fb.get("apiKey") and fb.get("projectId"))
        return jsonify({
            "firebaseEnabled": firebase_ready,
            "firebase": fb if firebase_ready else None,
            "authBackend": "argon2id-server",
            "argon2Available": ARGON2_AVAILABLE,
            "llmProxyEnabled": bool(app.config["LLM_API_KEY"]),
            "imageProxyEnabled": True,
        })

    # ------------------------------------------------------------------
    # 2. Authentication Routes (Argon2id + Strict Rate Limiting)
    # ------------------------------------------------------------------
    @app.post("/api/auth/register")
    @rate_limit("auth_register", limit=5, window_seconds=60)
    def api_register():
        data = request.get_json(silent=True) or {}
        name = clean_text(data.get("name"), 80)
        email = validate_email(data.get("email"))
        password = data.get("password", "")
        remember = bool(data.get("rememberMe", True))

        if not name or len(name) < 2:
            return jsonify({"error": "Name must be at least 2 characters."}), 400
        if not email:
            return jsonify({"error": "Please enter a valid email address."}), 400
        pw_error = validate_password_policy(password)
        if pw_error:
            return jsonify({"error": pw_error}), 400

        if db.get_user_auth_by_email(email):
            return jsonify({"error": "An account with this email already exists."}), 409

        # IMPORTANT: Always assign 'user' role strictly server-side (ignore client-supplied role!)
        pw_hash = hash_password(password)
        user = db.create_user(name=name, email=email, password_hash=pw_hash, role="user")

        raw_token = generate_session_token()
        ttl = app.config["SESSION_REMEMBER_TTL_SECONDS"] if remember else app.config["SESSION_TTL_SECONDS"]
        expires_at = db.create_session(hash_session_token(raw_token, app.config["SESSION_SECRET"]), user["id"], ttl)

        db.log_audit(user["id"], user["role"], "user_registered", "user", user["id"], "", client_ip())

        resp = make_response(jsonify({
            "user": user,
            "expiresAt": expires_at * 1000,
        }), 201)
        set_session_cookie(resp, raw_token, ttl)
        return resp

    @app.post("/api/auth/login")
    @rate_limit("auth_login", limit=10, window_seconds=60)
    def api_login():
        data = request.get_json(silent=True) or {}
        email = validate_email(data.get("email"))
        password = data.get("password", "")
        remember = bool(data.get("rememberMe", True))

        if not email or not isinstance(password, str) or not password:
            return jsonify({"error": "Invalid email or password."}), 400

        # Additional per-account brute-force limit
        acct_ok, _rem, retry_after, _rst = limiter.check(f"login_email:{email}", limit=6, window_seconds=300)
        if not acct_ok:
            db.log_audit(None, "anonymous", "rate_limit_blocked", "auth_email", email, "limit=6/300s", client_ip())
            resp = jsonify({"error": "Too many login attempts for this account. Try again later.", "retryAfter": retry_after})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(retry_after)
            return resp

        user_row = db.get_user_auth_by_email(email)
        if not user_row or not verify_password(user_row["password_hash"], password):
            db.log_audit(
                user_row["id"] if user_row else None,
                "anonymous",
                "login_failed",
                "auth",
                email,
                "",
                client_ip(),
            )
            # Generic message prevents email enumeration
            return jsonify({"error": "Invalid email or password."}), 401

        # Upgrade Argon2id hash parameters seamlessly if needed
        if password_needs_rehash(user_row["password_hash"]):
            db.update_user_password_hash(user_row["id"], hash_password(password))

        raw_token = generate_session_token()
        ttl = app.config["SESSION_REMEMBER_TTL_SECONDS"] if remember else app.config["SESSION_TTL_SECONDS"]
        expires_at = db.create_session(hash_session_token(raw_token, app.config["SESSION_SECRET"]), user_row["id"], ttl)

        public_user = {
            "id": user_row["id"],
            "name": user_row["name"],
            "email": user_row["email"],
            "role": user_row["role"],
        }
        db.log_audit(public_user["id"], public_user["role"], "login_success", "auth", public_user["id"], "", client_ip())

        resp = make_response(jsonify({
            "user": public_user,
            "expiresAt": expires_at * 1000,
        }))
        set_session_cookie(resp, raw_token, ttl)
        return resp

    @app.post("/api/auth/logout")
    @rate_limit("auth_logout", limit=30, window_seconds=60)
    def api_logout():
        raw_tok = extract_session_token()
        user = get_current_user()
        if raw_tok:
            db.delete_session(hash_session_token(raw_tok, app.config["SESSION_SECRET"]))
        if user:
            db.log_audit(user["id"], user["role"], "logout", "auth", user["id"], "", client_ip())
        resp = make_response(jsonify({"ok": True}))
        clear_session_cookie(resp)
        return resp

    @app.get("/api/auth/me")
    @rate_limit("auth_me", limit=60, window_seconds=60)
    @require_auth
    def api_me():
        user = get_current_user()
        assert user is not None
        return jsonify({
            "user": {
                "id": user["id"],
                "name": user["name"],
                "email": user["email"],
                "role": user["role"],
            },
            "expiresAt": user["expires_at"] * 1000,
        })

    # ------------------------------------------------------------------
    # 3. Admin-Only RBAC Endpoints (strictly server-verified role == 'admin')
    # ------------------------------------------------------------------
    @app.get("/api/admin/users")
    @rate_limit("admin_api", limit=30, window_seconds=60, use_user=True)
    @require_role("admin")
    def api_admin_list_users():
        return jsonify({"users": db.list_users()})

    @app.patch("/api/admin/users/<user_id>/role")
    @rate_limit("admin_api", limit=20, window_seconds=60, use_user=True)
    @require_role("admin")
    def api_admin_update_role(user_id: str):
        actor = get_current_user()
        assert actor is not None
        data = request.get_json(silent=True) or {}
        new_role = str(data.get("role", "")).strip().lower()
        if new_role not in VALID_ROLES:
            return jsonify({"error": "Role must be 'user' or 'admin'."}), 400
        if user_id == actor["id"] and new_role != "admin":
            return jsonify({"error": "You cannot revoke your own admin role."}), 400
        updated = db.update_user_role(user_id, new_role)
        if not updated:
            return jsonify({"error": "User not found."}), 404
        db.log_audit(actor["id"], actor["role"], "role_updated", "user", user_id, f"new_role={new_role}", client_ip())
        return jsonify({"user": updated})

    @app.get("/api/admin/audit-logs")
    @rate_limit("admin_api", limit=30, window_seconds=60, use_user=True)
    @require_role("admin")
    def api_admin_audit_logs():
        limit = request.args.get("limit", 100, type=int) or 100
        return jsonify({"logs": db.get_audit_logs(limit)})

    # ------------------------------------------------------------------
    # 4. FairShare Group, Member, Expense & Recurring APIs (Parameterized SQL + RBAC)
    # ------------------------------------------------------------------
    @app.get("/api/groups")
    @rate_limit("groups_read", limit=60, window_seconds=60, use_user=True)
    @require_auth
    def api_list_groups():
        user = get_current_user()
        assert user is not None
        groups = db.list_groups_for_user(user["id"], user["role"] == "admin")
        return jsonify({"groups": groups})

    @app.post("/api/groups")
    @rate_limit("groups_write", limit=20, window_seconds=60, use_user=True)
    @require_auth
    def api_create_group():
        user = get_current_user()
        assert user is not None
        data = request.get_json(silent=True) or {}
        name = clean_text(data.get("name"), 80)
        currency = str(data.get("currency", "₹")).strip()
        if not name or len(name) < 2:
            return jsonify({"error": "Group name must be at least 2 characters."}), 400
        if currency not in VALID_CURRENCIES:
            return jsonify({"error": "Unsupported currency symbol."}), 400

        requested_code = data.get("id")
        if requested_code:
            group_id = validate_room_code(requested_code)
            if not group_id:
                return jsonify({"error": "Invalid room code format."}), 400
        else:
            prefix = "".join(ch for ch in name.upper() if ch.isalnum())[:5] or "ROOM"
            group_id = f"{prefix}-{secrets.randbelow(9000) + 1000}"

        if db.get_group_full(group_id):
            return jsonify({"error": "A group with this room code already exists."}), 409

        raw_members = data.get("members", [])
        initial_members = []
        if isinstance(raw_members, list):
            for m in raw_members[:30]:
                cleaned = clean_text(m, 50)
                if cleaned:
                    initial_members.append(cleaned)

        group = db.create_group(group_id, name, currency, user, initial_members)
        db.log_audit(user["id"], user["role"], "group_created", "group", group_id, name, client_ip())
        return jsonify({"group": group}), 201

    @app.get("/api/groups/<group_id>")
    @rate_limit("groups_read", limit=60, window_seconds=60, use_user=True)
    @require_auth
    def api_get_group(group_id: str):
        code = validate_room_code(group_id)
        if not code:
            return jsonify({"error": "Invalid room code."}), 400
        err = authorize_group(code, "member")
        if err:
            return err
        group = db.get_group_full(code)
        if not group:
            return jsonify({"error": "Group not found."}), 404
        return jsonify({"group": group})

    @app.put("/api/groups/<group_id>/settings")
    @rate_limit("groups_write", limit=20, window_seconds=60, use_user=True)
    @require_auth
    def api_update_group_settings(group_id: str):
        code = validate_room_code(group_id)
        if not code:
            return jsonify({"error": "Invalid room code."}), 400
        err = authorize_group(code, "admin")
        if err:
            return err
        data = request.get_json(silent=True) or {}
        name = clean_text(data["name"], 80) if "name" in data else None
        currency = str(data["currency"]).strip() if "currency" in data else None
        if name is not None and len(name) < 2:
            return jsonify({"error": "Group name must be at least 2 characters."}), 400
        if currency is not None and currency not in VALID_CURRENCIES:
            return jsonify({"error": "Unsupported currency symbol."}), 400
        if not db.update_group_settings(code, name, currency):
            return jsonify({"error": "Group not found."}), 404
        user = get_current_user()
        assert user is not None
        db.log_audit(user["id"], user["role"], "group_settings_updated", "group", code, "", client_ip())
        return jsonify({"group": db.get_group_full(code)})

    @app.post("/api/groups/<group_id>/members")
    @rate_limit("groups_write", limit=20, window_seconds=60, use_user=True)
    @require_auth
    def api_add_member(group_id: str):
        code = validate_room_code(group_id)
        if not code:
            return jsonify({"error": "Invalid room code."}), 400
        err = authorize_group(code, "admin")
        if err:
            return err
        data = request.get_json(silent=True) or {}
        member_name = clean_text(data.get("name"), 50)
        if not member_name:
            return jsonify({"error": "Member name is required."}), 400
        role = str(data.get("role", "member")).strip().lower()
        if role not in VALID_GROUP_ROLES:
            return jsonify({"error": "Member role must be 'member' or 'admin'."}), 400
        try:
            upi_id = validate_upi_id(data.get("upiId", ""))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400
        email = validate_email(data.get("email")) or "" if data.get("email") else ""

        if db.get_group_member(code, member_name):
            return jsonify({"error": "Member already exists in this group."}), 409

        db.add_group_member(code, member_name, role=role, upi_id=upi_id, email=email)
        user = get_current_user()
        assert user is not None
        db.log_audit(user["id"], user["role"], "member_added", "group", code, f"{member_name} ({role})", client_ip())
        return jsonify({"group": db.get_group_full(code)}), 201

    @app.put("/api/groups/<group_id>/members/<member_name>")
    @rate_limit("groups_write", limit=20, window_seconds=60, use_user=True)
    @require_auth
    def api_update_member(group_id: str, member_name: str):
        code = validate_room_code(group_id)
        target_name = clean_text(member_name, 50)
        if not code or not target_name:
            return jsonify({"error": "Invalid group or member name."}), 400
        err = authorize_group(code, "member")
        if err:
            return err
        user = get_current_user()
        assert user is not None
        member = db.get_group_member(code, target_name)
        if not member:
            return jsonify({"error": "Member not found."}), 404

        is_admin = user["role"] == "admin" or db.get_group_member_role(code, user["id"]) == "admin"
        is_self = member["user_id"] == user["id"]

        data = request.get_json(silent=True) or {}
        new_role = None
        new_upi = None

        if "role" in data:
            if not is_admin:
                return jsonify({"error": "Forbidden: only admins can change member roles."}), 403
            candidate = str(data["role"]).strip().lower()
            if candidate not in VALID_GROUP_ROLES:
                return jsonify({"error": "Role must be 'member' or 'admin'."}), 400
            new_role = candidate

        if "upiId" in data:
            if not (is_admin or is_self):
                return jsonify({"error": "Forbidden: you can only update your own UPI ID."}), 403
            try:
                new_upi = validate_upi_id(data["upiId"])
            except ValueError as ve:
                return jsonify({"error": str(ve)}), 400

        db.update_group_member(code, target_name, upi_id=new_upi, role=new_role)
        db.log_audit(user["id"], user["role"], "member_updated", "group", code, target_name, client_ip())
        return jsonify({"group": db.get_group_full(code)})

    @app.delete("/api/groups/<group_id>/members/<member_name>")
    @rate_limit("groups_write", limit=15, window_seconds=60, use_user=True)
    @require_auth
    def api_remove_member(group_id: str, member_name: str):
        code = validate_room_code(group_id)
        target_name = clean_text(member_name, 50)
        if not code or not target_name:
            return jsonify({"error": "Invalid group or member name."}), 400
        err = authorize_group(code, "admin")
        if err:
            return err
        if not db.remove_group_member(code, target_name):
            return jsonify({"error": "Member not found."}), 404
        user = get_current_user()
        assert user is not None
        db.log_audit(user["id"], user["role"], "member_removed", "group", code, target_name, client_ip())
        return jsonify({"group": db.get_group_full(code)})

    @app.post("/api/groups/<group_id>/expenses")
    @rate_limit("expenses_write", limit=40, window_seconds=60, use_user=True)
    @require_auth
    def api_add_expense(group_id: str):
        code = validate_room_code(group_id)
        if not code:
            return jsonify({"error": "Invalid room code."}), 400
        err = authorize_group(code, "member")
        if err:
            return err
        data = request.get_json(silent=True) or {}
        title = clean_text(data.get("title"), 120)
        category = str(data.get("category", "Other")).strip()
        paid_by = clean_text(data.get("paidBy"), 50)
        split_mode = str(data.get("splitMode", "equal")).strip().lower()
        date_str = clean_text(data.get("date"), 20) or dt.date.today().isoformat()

        try:
            amount = round(float(data.get("amount", 0)), 2)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid expense amount."}), 400

        if not title:
            return jsonify({"error": "Expense description is required."}), 400
        if amount <= 0 or amount > 100_000_000:
            return jsonify({"error": "Amount must be between 0.01 and 100,000,000."}), 400
        if category not in VALID_CATEGORIES:
            category = "Other"
        if split_mode not in VALID_SPLIT_MODES:
            return jsonify({"error": "Invalid split mode."}), 400

        split_among = [clean_text(m, 50) for m in (data.get("splitAmong") or []) if clean_text(m, 50)][:50]
        if not paid_by or not split_among:
            return jsonify({"error": "Payer and at least one participant are required."}), 400

        exact_splits: Dict[str, float] = {}
        if isinstance(data.get("exactSplits"), dict):
            for k, v in list(data["exactSplits"].items())[:50]:
                mk = clean_text(k, 50)
                if mk:
                    exact_splits[mk] = round(max(0.0, float(v)), 2)

        line_items = []
        if isinstance(data.get("lineItems"), list):
            for item in data["lineItems"][:100]:
                if isinstance(item, dict):
                    iname = clean_text(item.get("name"), 80)
                    try:
                        iprice = round(max(0.0, float(item.get("price", 0))), 2)
                    except (TypeError, ValueError):
                        continue
                    iusers = [clean_text(u, 50) for u in (item.get("users") or []) if clean_text(u, 50)][:50]
                    if iname and iprice > 0:
                        line_items.append({"name": iname, "price": iprice, "users": iusers})

        user = get_current_user()
        assert user is not None
        exp = db.add_expense(
            group_id=code,
            title=title,
            amount=amount,
            category=category,
            paid_by=paid_by,
            split_mode=split_mode,
            split_among=split_among,
            exact_splits=exact_splits,
            line_items=line_items,
            created_by=user["id"],
            date_str=date_str,
        )
        db.log_audit(user["id"], user["role"], "expense_recorded", "expense", exp["id"], f"{code}:{amount}", client_ip())
        return jsonify({"expense": exp}), 201

    @app.post("/api/groups/<group_id>/recurring")
    @rate_limit("groups_write", limit=20, window_seconds=60, use_user=True)
    @require_auth
    def api_add_recurring(group_id: str):
        code = validate_room_code(group_id)
        if not code:
            return jsonify({"error": "Invalid room code."}), 400
        err = authorize_group(code, "member")
        if err:
            return err
        data = request.get_json(silent=True) or {}
        title = clean_text(data.get("title"), 120)
        category = str(data.get("category", "Utilities")).strip()
        paid_by = clean_text(data.get("paidBy"), 50)
        cycle = str(data.get("cycle", "monthly")).strip().lower()
        next_due = clean_text(data.get("nextDueDate"), 20) or dt.date.today().isoformat()
        try:
            amount = round(float(data.get("amount", 0)), 2)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid amount."}), 400
        if not title or amount <= 0 or cycle not in VALID_CYCLES:
            return jsonify({"error": "Invalid recurring bill parameters."}), 400
        if category not in VALID_CATEGORIES:
            category = "Other"
        split_among = [clean_text(m, 50) for m in (data.get("splitAmong") or []) if clean_text(m, 50)][:50]
        if not paid_by or not split_among:
            return jsonify({"error": "Payer and participants are required."}), 400
        user = get_current_user()
        assert user is not None
        bill = db.add_recurring_bill(code, title, amount, category, paid_by, split_among, cycle, next_due, user["id"])
        return jsonify({"bill": bill}), 201

    @app.post("/api/groups/<group_id>/recurring/<bill_id>/post")
    @rate_limit("expenses_write", limit=20, window_seconds=60, use_user=True)
    @require_auth
    def api_post_recurring(group_id: str, bill_id: str):
        code = validate_room_code(group_id)
        if not code:
            return jsonify({"error": "Invalid room code."}), 400
        err = authorize_group(code, "member")
        if err:
            return err
        bill = db.get_recurring_bill(code, clean_text(bill_id, 64))
        if not bill:
            return jsonify({"error": "Recurring bill not found."}), 404

        try:
            cur_date = dt.date.fromisoformat(bill["next_due_date"])
        except ValueError:
            cur_date = dt.date.today()
        next_date = cur_date + dt.timedelta(days=7 if bill["cycle"] == "weekly" else 30)

        user = get_current_user()
        assert user is not None
        exp = db.add_expense(
            group_id=code,
            title=f"{bill['title']} (Recurring)",
            amount=bill["amount"],
            category=bill["category"],
            paid_by=bill["paid_by"],
            split_mode="equal",
            split_among=bill["split_among"],
            exact_splits={},
            line_items=[],
            created_by=user["id"],
            date_str=dt.date.today().isoformat(),
        )
        db.update_recurring_due_date(code, bill["id"], next_date.isoformat())
        return jsonify({"expense": exp, "nextDueDate": next_date.isoformat()}), 201

    # ------------------------------------------------------------------
    # 5. Server-Side AI / LLM Proxy Routes (API Keys Never Leave Server + Prompt-Injection Defense)
    # ------------------------------------------------------------------
    @app.post("/api/images/generate")
    @rate_limit("ai_images", limit=10, window_seconds=60, use_user=True)
    @require_auth
    def api_generate_image():
        data = request.get_json(silent=True) or {}
        try:
            clean_prompt, suspicious = sanitize_image_prompt(data.get("prompt", ""), max_len=500)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        ratio = str(data.get("ratio", "1:1")).strip()
        if ratio not in ALLOWED_IMAGE_RATIOS:
            return jsonify({"error": "Unsupported aspect ratio."}), 400
        style_key = str(data.get("style", "none")).strip()
        if style_key not in ALLOWED_IMAGE_STYLES:
            return jsonify({"error": "Unsupported style preset."}), 400

        width, height = ALLOWED_IMAGE_RATIOS[ratio]
        seed_raw = data.get("seed")
        if seed_raw is not None:
            try:
                seed = max(1, min(int(seed_raw), 99_999_999))
            except (TypeError, ValueError):
                seed = secrets.randbelow(99_999_998) + 1
        else:
            seed = secrets.randbelow(99_999_998) + 1

        # Strictly separate allowlisted style preset from user prompt data
        style_suffix = ALLOWED_IMAGE_STYLES[style_key]
        final_prompt = f"{clean_prompt}{style_suffix}"
        encoded = urllib.parse.quote(final_prompt, safe="")
        base = app.config["IMAGE_PROVIDER_BASE_URL"]
        upstream_url = f"{base}/{encoded}?width={width}&height={height}&seed={seed}&nologo=true"

        user = get_current_user()
        assert user is not None
        if suspicious:
            db.log_audit(
                user["id"], user["role"], "prompt_injection_flagged", "image_prompt",
                ratio, "Suspicious control/override pattern sanitized", client_ip(),
            )

        # Fetch server-side when IMAGE_API_KEY is configured or proxyBytes is requested,
        # so private provider credentials never leave the server.
        if data.get("proxyBytes", False) or bool(app.config["IMAGE_API_KEY"]):
            headers = {"User-Agent": "FairShare-AIStudio-Proxy/1.0"}
            if app.config["IMAGE_API_KEY"]:
                headers["Authorization"] = f"Bearer {app.config['IMAGE_API_KEY']}"
            req = urllib.request.Request(upstream_url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as upstream:
                    content_type = upstream.headers.get("Content-Type", "image/jpeg")
                    if not content_type.startswith("image/"):
                        return jsonify({"error": "Upstream returned non-image response."}), 502
                    img_bytes = upstream.read(10 * 1024 * 1024)
                    resp = make_response(img_bytes)
                    resp.headers["Content-Type"] = content_type
                    resp.headers["X-Image-Seed"] = str(seed)
                    return resp
            except (urllib.error.URLError, TimeoutError):
                return jsonify({"error": "Image generation upstream unavailable."}), 502

        return jsonify({
            "imageUrl": upstream_url,
            "prompt": clean_prompt,
            "width": width,
            "height": height,
            "seed": seed,
            "ratio": ratio,
            "style": style_key,
            "sanitized": True,
            "timestamp": int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000),
        })

    @app.post("/api/llm/analyze")
    @rate_limit("ai_llm", limit=15, window_seconds=60, use_user=True)
    @require_auth
    def api_llm_analyze():
        """
        Server-side LLM proxy with strict system/user separation & prompt-injection defense.
        API key is read exclusively from server env var `LLM_API_KEY`.
        """
        data = request.get_json(silent=True) or {}
        raw_input = data.get("input")
        if raw_input is None or (isinstance(raw_input, str) and not raw_input.strip()):
            return jsonify({"error": "Input text is required."}), 400

        safe_bundle = build_safe_llm_messages(
            system_instruction=(
                "You are a concise expense-receipt parsing assistant. "
                "Extract structured merchant name, total amount, and line items as JSON only."
            ),
            user_data=raw_input,
        )

        user = get_current_user()
        assert user is not None
        if safe_bundle["injection_detected"]:
            db.log_audit(
                user["id"], user["role"], "llm_prompt_injection_flagged", "llm_analyze",
                "receipt", f"matches={safe_bundle['injection_match_count']}", client_ip(),
            )

        api_key = app.config["LLM_API_KEY"]
        if not api_key:
            return jsonify({
                "error": "LLM proxy is not configured on the server (set LLM_API_KEY in server/.env).",
                "promptSafety": {
                    "separated": True,
                    "injectionDetected": safe_bundle["injection_detected"],
                },
            }), 503

        endpoint = (
            f"{app.config['LLM_API_BASE_URL']}/models/"
            f"{urllib.parse.quote(app.config['LLM_MODEL'], safe='')}:generateContent"
        )
        payload = json.dumps({
            "system_instruction": {"parts": [{"text": safe_bundle["system_instruction"]}]},
            "contents": [{"role": "user", "parts": [{"text": safe_bundle["user_message"]}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 1024},
        }).encode("utf-8")

        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,  # Strictly server-side header (never in URL/client!)
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as upstream:
                body = json.loads(upstream.read(512 * 1024).decode("utf-8"))
                return jsonify({
                    "result": body,
                    "promptSafety": {
                        "separated": True,
                        "injectionDetected": safe_bundle["injection_detected"],
                    },
                })
        except (urllib.error.URLError, TimeoutError, ValueError):
            return jsonify({"error": "Upstream LLM request failed."}), 502

    return app


if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    debug = _parse_bool(os.environ.get("FLASK_DEBUG"), False)
    application.run(host=host, port=port, debug=debug)
