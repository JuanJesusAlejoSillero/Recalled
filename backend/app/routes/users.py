"""User management routes (admin only for most operations)."""

import secrets
import string

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app import db, limiter
from app.middleware.auth import admin_required, get_current_user
from app.middleware.validators import validate_json
from app.models.user import User
from app.schemas.user_schema import UserCreateSchema, UserUpdateSchema, AdminResetPasswordSchema
from app.models.review import Review
from app.utils.security import set_auth_cookies
from app.utils.file_handler import delete_photo

_SPECIAL_PASSWORD_CHARS = "!@#$%^&*()-_=+"


def _generate_temp_password(length=16):
    """Generate a random temporary password."""
    if length < 4:
        raise ValueError("Temporary password length must be at least 4")

    alphabet = string.ascii_letters + string.digits + _SPECIAL_PASSWORD_CHARS
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(_SPECIAL_PASSWORD_CHARS),
    ]
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


users_bp = Blueprint("users", __name__)


@users_bp.route("/shareable", methods=["GET"])
@jwt_required()
@limiter.limit("60/minute")
def list_shareable_users():
    """List shareable users for admins and exact-match lookup for other users."""
    current_user = get_current_user()
    if not current_user:
        return jsonify({"error": "Authentication required"}), 401

    search = request.args.get("search", "").strip()
    base_query = User.query.filter(User.id != current_user.id)

    if current_user.is_admin:
        page = request.args.get("page", 1, type=int)
        if page is None:
            page = 1
        page = max(1, page)
        per_page = request.args.get("per_page", 100, type=int)
        if per_page is None:
            per_page = 100
        per_page = max(1, min(per_page, 100))

        users_query = base_query
        if search:
            users_query = users_query.filter(func.lower(User.username).contains(search.lower()))

        pagination = users_query.order_by(User.username.asc()).paginate(
            page=page, per_page=per_page, error_out=False
        )

        return jsonify({
            "users": [{"id": user.id, "username": user.username} for user in pagination.items],
            "total": pagination.total,
            "page": pagination.page,
            "pages": pagination.pages,
            "per_page": per_page,
        }), 200

    if not search:
        return jsonify({"users": [], "total": 0}), 200

    users = (
        base_query
        .filter(func.lower(User.username) == search.lower())
        .order_by(User.username.asc())
        .limit(1)
        .all()
    )

    return jsonify({
        "users": [{"id": user.id, "username": user.username} for user in users],
        "total": len(users),
    }), 200


@users_bp.route("", methods=["GET"])
@admin_required
def list_users():
    """List all users (admin only)."""
    page = request.args.get("page", 1, type=int)
    if page is None:
        page = 1
    page = max(1, page)
    per_page = request.args.get("per_page", 20, type=int)
    if per_page is None:
        per_page = 20
    per_page = max(1, min(per_page, 100))  # Cap maximum

    pagination = User.query.order_by(User.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    return jsonify({
        "users": [u.to_dict() for u in pagination.items],
        "total": pagination.total,
        "page": pagination.page,
        "pages": pagination.pages,
        "per_page": per_page,
    }), 200


@users_bp.route("/<int:user_id>", methods=["GET"])
@jwt_required()
def get_user(user_id):
    """Get a specific user (admin or self)."""
    current_user = get_current_user()
    if not current_user:
        return jsonify({"error": "Authentication required"}), 401

    if current_user.id != user_id and not current_user.is_admin:
        return jsonify({"error": "Permission denied"}), 403

    user = db.get_or_404(User, user_id, description="User not found")

    return jsonify(user.to_dict()), 200


@users_bp.route("", methods=["POST"])
@admin_required
@limiter.limit("10/minute")
@validate_json(UserCreateSchema)
def create_user(validated_data):
    """Create a new user (admin only)."""
    # Check for existing username
    if User.query.filter_by(username=validated_data["username"]).first():
        return jsonify({"error": "Username already exists"}), 409

    user = User(
        username=validated_data["username"],
        is_admin=validated_data.get("is_admin", False),
    )
    user.set_password(validated_data["password"])

    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "Username already exists"}), 409

    return jsonify(user.to_dict()), 201


@users_bp.route("/<int:user_id>", methods=["PUT"])
@jwt_required()
@validate_json(UserUpdateSchema)
def update_user(user_id, validated_data):
    """Update a user (admin or self)."""
    current_user = get_current_user()
    if not current_user:
        return jsonify({"error": "Authentication required"}), 401

    user = db.get_or_404(User, user_id, description="User not found")

    # Only admin or the user themselves can update
    if current_user.id != user_id and not current_user.is_admin:
        return jsonify({"error": "Permission denied"}), 403

    # Only admin can change is_admin flag
    if "is_admin" in validated_data and not current_user.is_admin:
        return jsonify({"error": "Only admins can change admin status"}), 403

    if "is_admin" in validated_data and user.is_admin and not validated_data["is_admin"]:
        admin_count = User.query.filter_by(is_admin=True).count()
        if admin_count <= 1:
            return jsonify({"error": "Cannot remove the last admin"}), 400

    # Check for duplicate username
    if "username" in validated_data and validated_data["username"] != user.username:
        if User.query.filter_by(username=validated_data["username"]).first():
            return jsonify({"error": "Username already exists"}), 409

    # Apply updates
    if "username" in validated_data:
        user.username = validated_data["username"]
    if "is_admin" in validated_data:
        user.is_admin = validated_data["is_admin"]

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "Username already exists"}), 409

    response = jsonify(user.to_dict())

    if current_user.id == user.id:
        return set_auth_cookies(response, user)

    return response, 200


@users_bp.route("/<int:user_id>", methods=["DELETE"])
@admin_required
def delete_user(user_id):
    """Delete a user (admin only)."""
    current_user = get_current_user()
    if current_user and current_user.id == user_id:
        return jsonify({"error": "Cannot delete your own account"}), 400

    user = db.get_or_404(User, user_id, description="User not found")

    # Clean up photos from all user's reviews before deleting
    for review in user.reviews.all():
        for photo in review.photos:
            delete_photo(photo.filename)

    db.session.delete(user)
    db.session.commit()

    return jsonify({"message": f"User '{user.username}' deleted"}), 200


@users_bp.route("/<int:user_id>/reset-password", methods=["POST"])
@admin_required
@limiter.limit("10/minute")
@validate_json(AdminResetPasswordSchema)
def reset_password(user_id, validated_data):
    """Reset a user's password (admin only). New password is returned once."""
    current_user = get_current_user()

    if current_user and current_user.id == user_id:
        return jsonify({"error": "Cannot reset your own password"}), 400

    user = db.get_or_404(User, user_id, description="User not found")

    if validated_data.get("generate"):
        new_password = _generate_temp_password()
    else:
        new_password = validated_data["new_password"]

    user.set_password(new_password)

    # Reset any configured or pending 2FA state after an admin password reset.
    user.totp_secret = None
    user.totp_enabled = False
    user.totp_last_counter = None
    user.recovery_codes = None

    db.session.commit()

    return jsonify({
        "message": "Password reset successful",
        "new_password": new_password,
        "user": user.to_dict(),
    }), 200
