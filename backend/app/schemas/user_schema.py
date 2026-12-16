"""User validation schemas."""

from marshmallow import RAISE, Schema, ValidationError, fields, pre_load, validate, validates_schema

from app.utils.security import sanitize_string, validate_password_complexity


class UserSchema(Schema):
    """Schema for serializing user data."""

    id = fields.Int(dump_only=True)
    username = fields.Str(required=True, validate=validate.Length(min=3, max=50))
    is_admin = fields.Bool(dump_only=True)
    created_at = fields.DateTime(dump_only=True)


class UserCreateSchema(Schema):
    """Schema for creating a new user."""

    username = fields.Str(
        required=True,
        validate=[validate.Length(min=3, max=50), validate.Regexp(
            r"^[a-zA-Z0-9_]+$",
            error="Username must contain only letters, numbers and underscores",
        )],
    )
    password = fields.Str(
        required=True,
        validate=[validate.Length(min=8, max=128), validate_password_complexity],
    )
    is_admin = fields.Bool(load_default=False)

    @pre_load
    def sanitize(self, data, **kwargs):
        data["username"] = sanitize_string(data.get("username"))
        return data


class UserUpdateSchema(Schema):
    """Schema for updating an existing user.

    Password changes are intentionally not accepted here; users must use the
    authenticated change-password flow (which requires the current password)
    and admins must use the reset-password endpoint.
    """

    class Meta:
        unknown = RAISE

    username = fields.Str(
        validate=[validate.Length(min=3, max=50), validate.Regexp(
            r"^[a-zA-Z0-9_]+$",
            error="Username must contain only letters, numbers and underscores",
        )],
    )
    is_admin = fields.Bool()

    @pre_load
    def sanitize(self, data, **kwargs):
        if "username" in data:
            data["username"] = sanitize_string(data.get("username"))
        return data


class LoginSchema(Schema):
    """Schema for login request."""

    username = fields.Str(required=True)
    password = fields.Str(required=True)


class TotpCodeSchema(Schema):
    """Schema for TOTP code verification during setup."""

    totp_code = fields.Str(
        required=True,
        validate=validate.Regexp(r"^\d{6}$", error="Must be a 6-digit code"),
    )


class TotpVerifySchema(Schema):
    """Schema for 2FA verification during login."""

    temp_token = fields.Str(required=True)
    totp_code = fields.Str(
        required=True,
        validate=validate.Regexp(r"^\d{6}$", error="Must be a 6-digit code"),
    )


class TotpDisableSchema(Schema):
    """Schema for disabling 2FA."""

    password = fields.Str(required=True)
    totp_code = fields.Str(
        required=False,
        allow_none=True,
        validate=validate.Regexp(r"^\d{6}$", error="Must be a 6-digit code"),
    )


class TotpRecoverySchema(Schema):
    """Schema for 2FA recovery code authentication."""

    username = fields.Str(required=True)
    temp_token = fields.Str(required=True)
    recovery_code = fields.Str(
        required=True,
        validate=validate.Regexp(
            r"^[A-Fa-f0-9]{8}$",
            error="Must be an 8-character recovery code",
        ),
    )


class ChangePasswordSchema(Schema):
    """Schema for changing password."""

    current_password = fields.Str(required=True)
    new_password = fields.Str(
        required=True,
        validate=[validate.Length(min=8, max=128), validate_password_complexity],
    )


class DeleteAccountSchema(Schema):
    """Schema for account deletion confirmation."""

    password = fields.Str(required=True)


class AdminResetPasswordSchema(Schema):
    """Schema for admin resetting a user's password."""

    new_password = fields.Str(
        load_default=None,
        validate=[validate.Length(min=8, max=128), validate_password_complexity],
    )
    generate = fields.Bool(load_default=False)

    @validates_schema
    def validate_password_source(self, data, **kwargs):
        if not data.get("generate") and not data.get("new_password"):
            raise ValidationError({
                "new_password": ["New password is required unless generate is true"],
            })
