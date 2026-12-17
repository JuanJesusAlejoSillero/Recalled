"""Recalled Application - Flask Factory."""

import os
import sqlite3

from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine
from werkzeug.middleware.proxy_fix import ProxyFix

from app.utils.security import clear_access_cookies, clear_auth_cookies

db = SQLAlchemy()
jwt = JWTManager()
migrate = Migrate()
limiter = Limiter(key_func=get_remote_address, default_limits=[])


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    """Enable SQLite foreign-key enforcement for cascade/cleanup integrity.

    init.sh disables this while running legacy ALTER TABLE migrations because
    renaming tables with foreign keys enabled can rewrite references.
    """
    if os.environ.get("RECALLED_SKIP_SQLITE_FK") == "1":
        return
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_app():
    """Create and configure the Flask application."""
    app = Flask(__name__)

    # Load configuration
    from app.config import Config
    from app.utils.content_types import enabled_content_types

    app.config.from_object(Config)
    app.config["CONTENT_MODULE_FLAGS"] = dict(
        app.config.get("CONTENT_MODULE_FLAGS", {})
    )
    app.config["ENABLED_CONTENT_TYPES"] = enabled_content_types(app.config)

    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=app.config["PROXY_FIX_X_FOR"],
        x_proto=1,
        x_host=1,
    )

    # Initialize extensions
    db.init_app(app)
    jwt.init_app(app)
    migrate.init_app(app, db)
    limiter.init_app(app)
    CORS(
        app,
        origins=app.config.get("CORS_ORIGINS", []),
        supports_credentials=True,
    )

    # Register blueprints
    from app.routes.auth import auth_bp
    from app.routes.users import users_bp
    from app.routes.places import places_bp
    from app.routes.reviews import reviews_bp
    from app.routes.stats import stats_bp
    from app.routes.media import media_bp

    app.register_blueprint(auth_bp, url_prefix="/api/v1/auth")
    app.register_blueprint(users_bp, url_prefix="/api/v1/users")
    app.register_blueprint(places_bp, url_prefix="/api/v1/places")
    app.register_blueprint(reviews_bp, url_prefix="/api/v1/reviews")
    app.register_blueprint(stats_bp, url_prefix="/api/v1/stats")
    app.register_blueprint(media_bp, url_prefix="/api/v1/media")

    # Health check endpoint
    @app.route("/api/v1/health")
    @limiter.limit("5/minute")
    def health():
        return {"status": "ok"}, 200

    # App version endpoint (version baked into /app/VERSION at image build time)
    @app.route("/api/v1/version")
    def version():
        try:
            with open("/app/VERSION") as f:
                return {"version": f.read().strip()}, 200
        except OSError:
            return {"version": "dev"}, 200

    # Legacy /uploads/ redirect - kept only as a fallback for old URLs.
    # New code should use /api/v1/media/ which enforces auth + visibility.
    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename):
        return jsonify({"error": "Not found"}), 404

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.path.startswith("/api/") and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(429)
    def ratelimit_handler(error):
        return {"error": "Rate limit exceeded"}, 429

    @app.errorhandler(404)
    def not_found(error):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(error):
        return jsonify({"error": "Method not allowed"}), 405

    @app.errorhandler(500)
    def internal_error(error):
        return jsonify({"error": "Internal server error"}), 500

    def auth_error(message: str, status_code: int):
        response = jsonify({"error": message})
        response.status_code = status_code
        if request.path == "/api/v1/auth/refresh":
            return clear_auth_cookies(response)
        return clear_access_cookies(response)

    # JWT error handlers
    @jwt.expired_token_loader
    def expired_token_callback(jwt_header, jwt_payload):
        return auth_error("Token has expired", 401)

    @jwt.invalid_token_loader
    def invalid_token_callback(error):
        return auth_error("Invalid token", 401)

    @jwt.unauthorized_loader
    def missing_token_callback(error):
        return auth_error("Authorization token is missing", 401)

    @jwt.revoked_token_loader
    def revoked_token_callback(jwt_header, jwt_payload):
        return auth_error("Token has been revoked", 401)

    @jwt.token_verification_loader
    def verify_token_claims(jwt_header, jwt_payload):
        """Reject stale tokens and 2FA-pending tokens from protected routes."""
        from app.models.user import User
        from app.utils.security import token_matches_user_state

        if jwt_payload.get("purpose") == "2fa_pending":
            return False

        try:
            user_id = int(jwt_payload.get("sub"))
        except (TypeError, ValueError):
            return False

        user = db.session.get(User, user_id)
        if not user:
            return False

        return token_matches_user_state(jwt_payload, user)

    @jwt.token_verification_failed_loader
    def token_verification_failed(jwt_header, jwt_payload):
        """Return error when token verification fails (e.g. 2FA pending token)."""
        return auth_error("Token verification failed", 401)

    return app
