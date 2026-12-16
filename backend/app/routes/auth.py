"""Authentication routes."""

import base64
import io
import secrets
import time
from datetime import timedelta

import bcrypt
import pyotp
import qrcode
from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import (
    create_access_token,
    decode_token,
    get_jwt,
    get_jwt_identity,
    jwt_required,
)

from app import db, limiter
from app.middleware.validators import validate_json
from app.models.user import User
from app.schemas.user_schema import (
    ChangePasswordSchema,
    DeleteAccountSchema,
    LoginSchema,
    TotpCodeSchema,
    TotpDisableSchema,
    TotpRecoverySchema,
    TotpVerifySchema,
)
from app.utils.security import (
    build_token_claims,
    clear_auth_cookies,
    set_auth_cookies,
    token_matches_user_state,
)
from app.utils.file_handler import delete_photo

auth_bp = Blueprint("auth", __name__)


@auth_bp.after_request
def add_no_store_headers(response):
    """Prevent auth responses from being cached by browsers or proxies."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


def _verify_totp_strict(user, code):
    """Verify TOTP code with strict timing and replay prevention."""
    if not user.totp_secret:
        return False
    totp = pyotp.TOTP(user.totp_secret)
    if not totp.verify(code, valid_window=0):
        return False
    current_counter = int(time.time()) // 30
    if user.totp_last_counter is not None and current_counter <= user.totp_last_counter:
        return False
    user.totp_last_counter = current_counter
    return True


# Pre-computed hash used when the user does not exist, so that the response time
# is indistinguishable from a real password check (prevents user enumeration via
# timing attacks).
_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt(rounds=12)).decode("utf-8")
_DUMMY_RECOVERY_HASH = bcrypt.hashpw(b"00000000", bcrypt.gensalt(rounds=10)).decode("utf-8")
_RECOVERY_CODE_SLOTS = 8
_RECOVERY_RATE_LIMIT = "3/minute"


def _recovery_limit_by_username():
    """Rate limit recovery-code attempts per username as well as per IP."""
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username", "")).strip().lower()
    return f"2fa-recovery:{username or 'unknown'}"


def _serialize_auth_user(user, recovery_authenticated: bool = False):
    """Return the auth user payload augmented with session-level auth state."""
    user_data = user.to_dict()
    user_data["recovery_authenticated"] = bool(recovery_authenticated)
    return user_data


@auth_bp.route("/login", methods=["POST"])
@limiter.limit(lambda: current_app.config["AUTH_LOGIN_RATE_LIMIT"])
@validate_json(LoginSchema)
def login(validated_data):
    """Authenticate a user and return JWT tokens."""
    user = User.query.filter_by(username=validated_data["username"]).first()

    if not user:
        # Perform a dummy bcrypt check to prevent timing-based user enumeration
        bcrypt.checkpw(validated_data["password"].encode("utf-8")[:72], _DUMMY_HASH.encode("utf-8"))
        return jsonify({"error": "Invalid username or password"}), 401

    if not user.check_password(validated_data["password"]):
        return jsonify({"error": "Invalid username or password"}), 401

    if user.totp_enabled:
        if not user.totp_secret:
            return jsonify({"error": "Two-factor authentication is not properly configured"}), 400
        temp_token = create_access_token(
            identity=str(user.id),
            expires_delta=timedelta(minutes=5),
            additional_claims=build_token_claims(user, purpose="2fa_pending"),
        )
        return jsonify({"2fa_required": True, "temp_token": temp_token}), 200

    response = jsonify({"user": _serialize_auth_user(user)})
    return set_auth_cookies(response, user)


@auth_bp.route("/refresh", methods=["POST"])
@limiter.limit(lambda: current_app.config["AUTH_REFRESH_RATE_LIMIT"])
@jwt_required(refresh=True)
def refresh():
    """Refresh an access token."""
    user_id = get_jwt_identity()
    jwt_payload = get_jwt()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "Token no longer valid"}), 401

    response = jsonify({"message": "Session refreshed"})
    extra_claims = None
    if jwt_payload.get("recovery_authenticated"):
        extra_claims = {"recovery_authenticated": True}
    return set_auth_cookies(response, user, include_refresh=False, extra_claims=extra_claims)


@auth_bp.route("/me", methods=["GET"])
@jwt_required()
def me():
    """Get the current authenticated user."""
    user_id = get_jwt_identity()
    jwt_payload = get_jwt()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "User not found"}), 404
    return jsonify(_serialize_auth_user(user, bool(jwt_payload.get("recovery_authenticated")))), 200


def _logout_csrf_valid() -> bool:
    """Require the CSRF header whenever the request carries auth cookies."""
    has_auth_cookie = any(
        request.cookies.get(name)
        for name in ("access_token_cookie", "refresh_token_cookie")
    )
    if not has_auth_cookie:
        return True

    header = request.headers.get("X-CSRF-TOKEN")
    if not header:
        return False

    csrf_cookies = [
        request.cookies.get("csrf_access_token"),
        request.cookies.get("csrf_refresh_token"),
    ]
    return any(csrf_cookie and header == csrf_cookie for csrf_cookie in csrf_cookies)


def _user_from_auth_cookies():
    """Return the user for a valid access or refresh cookie, if any."""
    for cookie_name in ("access_token_cookie", "refresh_token_cookie"):
        token = request.cookies.get(cookie_name)
        if not token:
            continue
        try:
            payload = decode_token(token)
        except Exception:
            continue
        if payload.get("purpose") == "2fa_pending":
            continue
        try:
            user_id = int(payload.get("sub"))
        except (TypeError, ValueError):
            continue
        user = db.session.get(User, user_id)
        if user and token_matches_user_state(payload, user):
            return user
    return None


@auth_bp.route("/logout", methods=["POST"])
def logout():
    """Log out the current user and revoke previously issued tokens."""
    if not _logout_csrf_valid():
        return jsonify({"error": "Missing or invalid CSRF token"}), 401

    user = _user_from_auth_cookies()
    if user:
        user.token_version = (user.token_version or 0) + 1
        db.session.commit()

    response = jsonify({"message": "Successfully logged out"})
    return clear_auth_cookies(response)


@auth_bp.route("/2fa/setup", methods=["POST"])
@jwt_required()
@limiter.limit("5/minute")
def setup_2fa():
    """Generate a TOTP secret and return QR code plus manual entry key."""
    user_id = get_jwt_identity()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "User not found"}), 404

    if user.totp_enabled:
        return jsonify({"error": "2FA is already enabled"}), 400

    secret = user.totp_secret or pyotp.random_base32()
    if not user.totp_secret:
        user.totp_secret = secret
        db.session.commit()

    totp = pyotp.TOTP(secret)
    provisioning_uri = totp.provisioning_uri(
        name=user.username, issuer_name="Recalled"
    )

    qr = qrcode.make(provisioning_uri)
    buffer = io.BytesIO()
    qr.save(buffer, format="PNG")
    qr_base64 = base64.b64encode(buffer.getvalue()).decode("utf-8")

    return jsonify({
        "qr_code": f"data:image/png;base64,{qr_base64}",
        "secret": secret,
    }), 200


@auth_bp.route("/2fa/confirm-setup", methods=["POST"])
@jwt_required()
@limiter.limit(lambda: current_app.config["AUTH_2FA_RATE_LIMIT"])
@validate_json(TotpCodeSchema)
def confirm_2fa_setup(validated_data):
    """Confirm 2FA setup by verifying the first TOTP code."""
    user_id = get_jwt_identity()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "User not found"}), 404

    if user.totp_enabled:
        return jsonify({"error": "2FA is already enabled"}), 400

    if not user.totp_secret:
        return jsonify({"error": "2FA setup not initiated"}), 400

    if not _verify_totp_strict(user, validated_data["totp_code"]):
        return jsonify({"error": "Invalid TOTP code"}), 401

    user.totp_enabled = True
    db.session.commit()

    # Generate recovery codes (hashed for storage, shown once to the user)
    import bcrypt as _bcrypt
    recovery_codes_plain = []
    recovery_codes_hashed = []
    for _ in range(8):
        code = secrets.token_hex(4)  # 8 hex chars, e.g. "a1b2c3d4"
        recovery_codes_plain.append(code)
        hashed = _bcrypt.hashpw(code.encode("utf-8"), _bcrypt.gensalt(rounds=10)).decode("utf-8")
        recovery_codes_hashed.append(hashed)

    user.recovery_codes = recovery_codes_hashed
    db.session.commit()

    response = jsonify({
        "message": "2FA enabled successfully",
        "recovery_codes": recovery_codes_plain,
        "user": _serialize_auth_user(user),
    })
    return set_auth_cookies(response, user)


@auth_bp.route("/2fa/disable", methods=["POST"])
@jwt_required()
@limiter.limit(lambda: current_app.config["AUTH_2FA_RATE_LIMIT"])
@validate_json(TotpDisableSchema)
def disable_2fa(validated_data):
    """Disable 2FA for the current user."""
    user_id = get_jwt_identity()
    jwt_payload = get_jwt()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "User not found"}), 404

    if not user.totp_enabled:
        return jsonify({"error": "2FA is not enabled"}), 400

    recovery_authenticated = bool(jwt_payload.get("recovery_authenticated"))
    password_valid = user.check_password(validated_data["password"])
    if not password_valid:
        return jsonify({"error": "Invalid credentials"}), 401

    if recovery_authenticated:
        totp_valid = True
    else:
        totp_code = validated_data.get("totp_code")
        if not totp_code:
            return jsonify({"error": "TOTP code required"}), 400
        totp_valid = _verify_totp_strict(user, totp_code)

    if not password_valid or not totp_valid:
        return jsonify({"error": "Invalid credentials"}), 401

    user.totp_secret = None
    user.totp_enabled = False
    user.totp_last_counter = None
    user.recovery_codes = None
    db.session.commit()

    response = jsonify({
        "message": "2FA disabled successfully",
        "user": _serialize_auth_user(user),
    })
    return set_auth_cookies(response, user)


@auth_bp.route("/2fa/verify", methods=["POST"])
@limiter.limit(lambda: current_app.config["AUTH_2FA_RATE_LIMIT"])
@validate_json(TotpVerifySchema)
def verify_2fa(validated_data):
    """Verify TOTP code during login and return JWT tokens."""
    try:
        token_data = decode_token(validated_data["temp_token"])
    except Exception:
        return jsonify({"error": "Invalid or expired token"}), 401

    if token_data.get("purpose") != "2fa_pending":
        return jsonify({"error": "Invalid token"}), 401

    try:
        user_id = int(token_data.get("sub"))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid token"}), 401

    user = db.session.get(User, user_id)
    if not user or not user.totp_enabled:
        return jsonify({"error": "Invalid request"}), 400

    if not token_matches_user_state(token_data, user):
        return jsonify({"error": "Invalid token"}), 401

    if not _verify_totp_strict(user, validated_data["totp_code"]):
        return jsonify({"error": "Invalid TOTP code"}), 401

    db.session.commit()

    response = jsonify({"user": _serialize_auth_user(user)})
    return set_auth_cookies(response, user)


@auth_bp.route("/2fa/recover", methods=["POST"])
@limiter.limit(_RECOVERY_RATE_LIMIT, key_func=_recovery_limit_by_username)
@limiter.limit(_RECOVERY_RATE_LIMIT)
@validate_json(TotpRecoverySchema)
def recover_2fa(validated_data):
    """Authenticate using a recovery code when TOTP is unavailable."""
    import bcrypt as _bcrypt

    try:
        token_data = decode_token(validated_data["temp_token"])
    except Exception:
        return jsonify({"error": "Invalid or expired token"}), 401

    if token_data.get("purpose") != "2fa_pending":
        return jsonify({"error": "Invalid token"}), 401

    try:
        user_id = int(token_data.get("sub"))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid token"}), 401

    user = db.session.get(User, user_id)
    expected_username = validated_data["username"].strip().lower()
    if not user or not user.totp_enabled or user.username.lower() != expected_username:
        return jsonify({"error": "Invalid credentials"}), 401

    if not token_matches_user_state(token_data, user):
        return jsonify({"error": "Invalid credentials"}), 401

    input_code = validated_data["recovery_code"].lower().encode("utf-8")
    stored_hashes = list(user.recovery_codes or [])
    hashes_to_check = stored_hashes[:_RECOVERY_CODE_SLOTS]
    hashes_to_check.extend([_DUMMY_RECOVERY_HASH] * (_RECOVERY_CODE_SLOTS - len(hashes_to_check)))

    matched_index = None
    for index, hashed in enumerate(hashes_to_check):
        if _bcrypt.checkpw(input_code, hashed.encode("utf-8")) and index < len(stored_hashes):
            matched_index = index

    if matched_index is None:
        return jsonify({"error": "Invalid credentials"}), 401

    remaining = list(stored_hashes)
    remaining.pop(matched_index)
    user.recovery_codes = remaining
    db.session.commit()

    response = jsonify({"user": _serialize_auth_user(user, recovery_authenticated=True)})
    return set_auth_cookies(response, user, extra_claims={"recovery_authenticated": True})


# ----- Account management -----


@auth_bp.route("/change-password", methods=["POST"])
@jwt_required()
@limiter.limit(lambda: current_app.config["AUTH_LOGIN_RATE_LIMIT"])
@validate_json(ChangePasswordSchema)
def change_password(validated_data):
    """Change the current user's password."""
    user_id = get_jwt_identity()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "User not found"}), 404

    if not user.check_password(validated_data["current_password"]):
        return jsonify({"error": "Invalid current password"}), 401

    user.set_password(validated_data["new_password"])
    db.session.commit()

    response = jsonify({
        "message": "Password changed successfully",
        "reauth_required": True,
    })
    return clear_auth_cookies(response)


@auth_bp.route("/delete-account", methods=["POST"])
@jwt_required()
@limiter.limit("3/minute")
@validate_json(DeleteAccountSchema)
def delete_account(validated_data):
    """Delete the current user's account."""
    user_id = get_jwt_identity()
    user = db.session.get(User, int(user_id))
    if not user:
        return jsonify({"error": "User not found"}), 404

    if user.is_admin:
        return jsonify({"error": "Admin accounts cannot be self-deleted"}), 403

    if not user.check_password(validated_data["password"]):
        return jsonify({"error": "Invalid password"}), 401

    for review in user.reviews.all():
        for photo in review.photos:
            delete_photo(photo.filename)

    db.session.delete(user)
    db.session.commit()

    response = jsonify({"message": "Account deleted successfully"})
    return clear_auth_cookies(response)
