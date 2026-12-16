"""Place validation schemas."""

from marshmallow import Schema, fields, validate, pre_load

from app.utils.content_details import normalize_content_details
from app.utils.content_types import CONTENT_TYPES, DEFAULT_CONTENT_TYPE
from app.utils.security import sanitize_string


VALID_CATEGORIES = [
    "restaurant", "hotel", "museum", "park", "beach", "monument",
    "shopping", "nightlife", "cafe", "bar", "other",
]


class PlaceSchema(Schema):
    """Schema for serializing place data."""

    id = fields.Int(dump_only=True)
    content_type = fields.Str(
        required=True,
        validate=validate.OneOf(CONTENT_TYPES),
    )
    name = fields.Str(required=True, validate=validate.Length(min=1, max=200))
    details = fields.Dict(dump_default=dict)
    address = fields.Str(allow_none=True, validate=validate.Length(max=500))
    latitude = fields.Float(allow_none=True, validate=validate.Range(min=-90, max=90))
    longitude = fields.Float(allow_none=True, validate=validate.Range(min=-180, max=180))
    category = fields.Str(allow_none=True, validate=validate.OneOf(VALID_CATEGORIES))
    avg_rating = fields.Float(dump_only=True)
    review_count = fields.Int(dump_only=True)
    created_at = fields.DateTime(dump_only=True)


class PlaceCreateSchema(Schema):
    """Schema for creating a place."""

    content_type = fields.Str(
        load_default=DEFAULT_CONTENT_TYPE,
        validate=validate.OneOf(CONTENT_TYPES),
    )
    name = fields.Str(required=True, validate=validate.Length(min=1, max=200))
    details = fields.Dict(load_default=dict)
    address = fields.Str(allow_none=True, load_default=None, validate=validate.Length(max=500))
    latitude = fields.Float(allow_none=True, load_default=None, validate=validate.Range(min=-90, max=90))
    longitude = fields.Float(allow_none=True, load_default=None, validate=validate.Range(min=-180, max=180))
    category = fields.Str(allow_none=True, load_default=None, validate=validate.OneOf(VALID_CATEGORIES))
    is_private = fields.Bool(load_default=False)
    visibility_user_ids = fields.List(
        fields.Int(validate=validate.Range(min=1)),
        load_default=list,
    )
    created_by = fields.Int(allow_none=True, load_default=None)

    @pre_load
    def sanitize(self, data, **kwargs):
        data["name"] = sanitize_string(data.get("name"))
        data["details"] = normalize_content_details(
            data.get("content_type", DEFAULT_CONTENT_TYPE),
            data.get("details"),
        )
        if "address" in data:
            data["address"] = sanitize_string(data.get("address"))
        return data


class PlaceUpdateSchema(Schema):
    """Schema for updating a place.

    Fields intentionally have no ``load_default`` so omitted fields stay absent
    and partial updates do not wipe existing values.
    """

    content_type = fields.Str(validate=validate.OneOf(CONTENT_TYPES))
    name = fields.Str(validate=validate.Length(min=1, max=200))
    details = fields.Dict()
    address = fields.Str(allow_none=True, validate=validate.Length(max=500))
    latitude = fields.Float(allow_none=True, validate=validate.Range(min=-90, max=90))
    longitude = fields.Float(allow_none=True, validate=validate.Range(min=-180, max=180))
    category = fields.Str(allow_none=True, validate=validate.OneOf(VALID_CATEGORIES))
    is_private = fields.Bool()
    visibility_user_ids = fields.List(
        fields.Int(validate=validate.Range(min=1)),
    )
    created_by = fields.Int(allow_none=True)

    @pre_load
    def sanitize(self, data, **kwargs):
        if "name" in data:
            data["name"] = sanitize_string(data.get("name"))
        if "details" in data and "content_type" in data:
            data["details"] = normalize_content_details(
                data.get("content_type", DEFAULT_CONTENT_TYPE),
                data.get("details"),
            )
        if "address" in data:
            data["address"] = sanitize_string(data.get("address"))
        return data
