import io
import time
from datetime import timedelta

import pyotp


_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc``\x00\x00\x00"
    b"\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _image_upload(filename="photo.png"):
    return (io.BytesIO(_PNG_1X1), filename)


def _create_photo(app, review_id, filename="testphoto.jpg"):
    from app import db
    from app.models.photo import ReviewPhoto

    with app.app_context():
        photo = ReviewPhoto(review_id=review_id, filename=filename)
        db.session.add(photo)
        db.session.commit()
        return photo.id


def _create_user(app, username, password="Password123!", is_admin=False):
    from app import db
    from app.models.user import User

    with app.app_context():
        user = User(username=username, is_admin=is_admin)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return user.id


def _create_place(app, name, created_by, is_private=False):
    from app import db
    from app.models.place import Place

    with app.app_context():
        place = Place(name=name, created_by=created_by, is_private=is_private)
        db.session.add(place)
        db.session.commit()
        return place.id


def _set_place_visible_users(app, place_id, user_ids):
    from app import db
    from app.models.place import Place
    from app.models.user import User

    with app.app_context():
        place = db.session.get(Place, place_id)
        assert place is not None
        place.visible_users = User.query.filter(User.id.in_(user_ids or [])).all()
        db.session.commit()


def _create_review(app, user_id, place_id, rating=5, is_private=False, title="Review"):
    from app import db
    from app.models.review import Review

    with app.app_context():
        review = Review(
            user_id=user_id,
            place_id=place_id,
            rating=rating,
            title=title,
            is_private=is_private,
        )
        db.session.add(review)
        db.session.commit()
        return review.id


def _get_review(app, review_id):
    from app import db
    from app.models.review import Review

    with app.app_context():
        review = db.session.get(Review, review_id)
        return review.to_dict(include_photos=False) if review else None


def _get_place(app, place_id):
    from app import db
    from app.models.place import Place

    with app.app_context():
        place = db.session.get(Place, place_id)
        return place.to_dict() if place else None


def _login(client, username, password="Password123!", remote_addr="127.0.0.1"):
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        environ_overrides={"REMOTE_ADDR": remote_addr},
    )
    return response


def _login_session(client, username, password="Password123!", remote_addr="127.0.0.1"):
    response = _login(client, username, password=password, remote_addr=remote_addr)
    assert response.status_code == 200
    return response.get_json()


def _get_cookie(client, name):
    for path in ("/", "/api/", "/api/v1/auth/refresh"):
        cookie = client.get_cookie(name, path=path)
        if cookie is not None:
            return cookie
    return None


def _csrf_headers(client, refresh=False):
    cookie_name = "csrf_refresh_token" if refresh else "csrf_access_token"
    cookie = _get_cookie(client, cookie_name)
    assert cookie is not None
    return {"X-CSRF-TOKEN": cookie.value}


def test_get_user_requires_self_or_admin(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")

    _login_session(client, "alice")
    response = client.get(f"/api/v1/users/{bob_id}")

    assert alice_id != bob_id
    assert response.status_code == 403
    assert response.get_json()["error"] == "Permission denied"


def test_user_stats_requires_self_or_admin(app, client):
    _create_user(app, "alice")
    bob_id = _create_user(app, "bob")

    _login_session(client, "alice")
    response = client.get(f"/api/v1/stats/user/{bob_id}")

    assert response.status_code == 403
    assert response.get_json()["error"] == "Permission denied"


def test_shareable_user_lookup_requires_exact_match_and_hides_full_list(app, client):
    _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    _create_user(app, "charlie")

    _login_session(client, "alice")

    blank_response = client.get("/api/v1/users/shareable")
    partial_response = client.get("/api/v1/users/shareable", query_string={"search": "bo"})
    exact_response = client.get("/api/v1/users/shareable", query_string={"search": "bob"})
    mixed_case_response = client.get("/api/v1/users/shareable", query_string={"search": "BoB"})

    assert blank_response.status_code == 200
    assert blank_response.get_json() == {"users": [], "total": 0}

    assert partial_response.status_code == 200
    assert partial_response.get_json() == {"users": [], "total": 0}

    assert exact_response.status_code == 200
    assert exact_response.get_json() == {
        "users": [{"id": bob_id, "username": "bob"}],
        "total": 1,
    }

    assert mixed_case_response.status_code == 200
    assert mixed_case_response.get_json() == {
        "users": [{"id": bob_id, "username": "bob"}],
        "total": 1,
    }


def test_admin_shareable_user_lookup_lists_all_users_and_filters_results(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    _create_user(app, "admin", is_admin=True)

    _login_session(client, "admin")

    blank_response = client.get("/api/v1/users/shareable")
    partial_response = client.get("/api/v1/users/shareable", query_string={"search": "bo"})
    mixed_case_response = client.get("/api/v1/users/shareable", query_string={"search": "LI"})

    assert blank_response.status_code == 200
    assert blank_response.get_json() == {
        "users": [
            {"id": alice_id, "username": "alice"},
            {"id": bob_id, "username": "bob"},
            {"id": charlie_id, "username": "charlie"},
        ],
        "total": 3,
        "page": 1,
        "pages": 1,
        "per_page": 100,
    }

    assert partial_response.status_code == 200
    assert partial_response.get_json() == {
        "users": [{"id": bob_id, "username": "bob"}],
        "total": 1,
        "page": 1,
        "pages": 1,
        "per_page": 100,
    }

    assert mixed_case_response.status_code == 200
    assert mixed_case_response.get_json() == {
        "users": [
            {"id": alice_id, "username": "alice"},
            {"id": charlie_id, "username": "charlie"},
        ],
        "total": 2,
        "page": 1,
        "pages": 1,
        "per_page": 100,
    }


def test_private_place_reviews_are_hidden_and_protected(app, client):
    alice_id = _create_user(app, "alice")
    _create_user(app, "bob")
    private_place_id = _create_place(app, "Secret Place", created_by=alice_id, is_private=True)
    legacy_review_id = _create_review(
        app,
        user_id=alice_id,
        place_id=private_place_id,
        rating=5,
        is_private=False,
        title="Legacy public review",
    )

    _login_session(client, "bob")

    get_response = client.get(f"/api/v1/reviews/{legacy_review_id}")
    list_response = client.get(
        "/api/v1/reviews",
        query_string={"place_id": private_place_id},
    )
    top_places_response = client.get("/api/v1/stats/places")
    attach_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": private_place_id,
            "rating": 4,
            "title": "Should fail",
            "comment": "not allowed",
            "is_private": False,
        },
        headers=_csrf_headers(client),
    )

    assert get_response.status_code == 404
    assert list_response.status_code == 200
    assert list_response.get_json()["reviews"] == []
    assert attach_response.status_code == 404
    assert all(
        place["id"] != private_place_id
        for place in top_places_response.get_json()["places"]
    )

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": private_place_id,
            "rating": 4,
            "title": "Owner review",
            "comment": "should become private",
            "is_private": False,
        },
        headers=_csrf_headers(client),
    )

    assert create_response.status_code == 201
    created_review = create_response.get_json()
    assert created_review["is_private"] is True
    assert _get_review(app, created_review["id"])["is_private"] is True


def test_private_place_and_review_can_be_shared_with_selected_users(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    _create_user(app, "charlie")

    _login_session(client, "alice")
    place_response = client.post(
        "/api/v1/places",
        json={
            "name": "Shared Secret Place",
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )

    assert place_response.status_code == 201
    place_id = place_response.get_json()["id"]

    review_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Shared Secret Review",
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )

    assert review_response.status_code == 201
    review_id = review_response.get_json()["id"]

    _login_session(client, "bob")
    bob_place_response = client.get(f"/api/v1/places/{place_id}")
    bob_review_response = client.get(f"/api/v1/reviews/{review_id}")
    bob_list_response = client.get("/api/v1/reviews", query_string={"place_id": place_id})

    assert bob_place_response.status_code == 200
    assert bob_review_response.status_code == 200
    assert [review["id"] for review in bob_list_response.get_json()["reviews"]] == [review_id]

    _login_session(client, "charlie")
    charlie_place_response = client.get(f"/api/v1/places/{place_id}")
    charlie_review_response = client.get(f"/api/v1/reviews/{review_id}")

    assert charlie_place_response.status_code == 404
    assert charlie_review_response.status_code == 404


def test_private_review_inherits_place_allowlist_when_visibility_is_omitted(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    _create_user(app, "charlie")
    place_id = _create_place(app, "Inherited Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Inherited Review",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )

    assert create_response.status_code == 201
    created_review = create_response.get_json()
    assert created_review["is_private"] is True
    assert created_review["visibility_user_ids"] == [bob_id]

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{created_review['id']}")
    assert bob_response.status_code == 200

    _login_session(client, "charlie")
    charlie_response = client.get(f"/api/v1/reviews/{created_review['id']}")
    assert charlie_response.status_code == 404


def test_private_review_keeps_explicit_empty_allowlist_on_private_place(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "Explicit Empty Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Author Only Review",
            "is_private": True,
            "visibility_user_ids": [],
        },
        headers=_csrf_headers(client),
    )

    assert create_response.status_code == 201
    created_review = create_response.get_json()
    assert created_review["visibility_user_ids"] == []

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{created_review['id']}")
    assert bob_response.status_code == 404


def test_private_review_rejects_users_outside_private_place_allowlist_on_create(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    place_id = _create_place(app, "Restricted Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Invalid Shared Review",
            "is_private": True,
            "visibility_user_ids": [charlie_id],
        },
        headers=_csrf_headers(client),
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Review visibility users must already be allowed on the private place"


def test_private_review_update_preserves_inherited_place_allowlist_when_visibility_is_omitted(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "Inherited Edit Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])
    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 4,
            "title": "Inherited Review",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    review_id = create_response.get_json()["id"]

    update_response = client.put(
        f"/api/v1/reviews/{review_id}",
        json={"title": "Still Inherited"},
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 200
    updated_review = update_response.get_json()
    assert updated_review["title"] == "Still Inherited"
    assert updated_review["visibility_user_ids"] == [bob_id]
    assert updated_review["inherits_place_visibility"] is True

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 200


def test_private_review_update_preserves_explicit_empty_allowlist_when_visibility_is_omitted(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "Explicit Empty Edit Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Custom Empty Review",
            "is_private": True,
            "visibility_user_ids": [],
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    review_id = create_response.get_json()["id"]

    update_response = client.put(
        f"/api/v1/reviews/{review_id}",
        json={"comment": "still author-only"},
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 200
    updated_review = update_response.get_json()
    assert updated_review["visibility_user_ids"] == []
    assert updated_review["inherits_place_visibility"] is False

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 404


def test_private_review_update_rejects_users_outside_private_place_allowlist(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    place_id = _create_place(app, "Restricted Edit Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Initially Valid Review",
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    review_id = create_response.get_json()["id"]

    update_response = client.put(
        f"/api/v1/reviews/{review_id}",
        json={
            "visibility_user_ids": [charlie_id],
        },
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 400
    assert update_response.get_json()["error"] == "Review visibility users must already be allowed on the private place"


def test_private_review_omitted_visibility_prunes_users_outside_private_place_allowlist(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    place_id = _create_place(app, "Legacy Restricted Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])
    review_id = _create_review(
        app,
        user_id=alice_id,
        place_id=place_id,
        rating=5,
        is_private=True,
        title="Legacy Invalid Review",
    )

    with app.app_context():
        from app import db
        from app.models.review import Review
        from app.models.user import User

        review = db.session.get(Review, review_id)
        review.visible_users = User.query.filter(User.id.in_([bob_id, charlie_id])).all()
        review.inherits_place_visibility = False
        db.session.commit()

    _login_session(client, "alice")
    update_response = client.put(
        f"/api/v1/reviews/{review_id}",
        json={"comment": "touch unrelated field"},
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 200
    updated_review = update_response.get_json()
    assert updated_review["visibility_user_ids"] == [bob_id]

    _login_session(client, "charlie")
    charlie_response = client.get(f"/api/v1/reviews/{review_id}")
    assert charlie_response.status_code == 404


def test_private_review_moving_to_new_private_place_inherits_new_place_allowlist(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    first_place_id = _create_place(app, "First Private Place", created_by=alice_id, is_private=True)
    second_place_id = _create_place(app, "Second Private Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, first_place_id, [bob_id])
    _set_place_visible_users(app, second_place_id, [charlie_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": first_place_id,
            "rating": 5,
            "title": "Movable Review",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    review_id = create_response.get_json()["id"]

    move_response = client.put(
        f"/api/v1/reviews/{review_id}",
        json={
            "place_id": second_place_id,
            "title": "Moved Review",
        },
        headers=_csrf_headers(client),
    )

    assert move_response.status_code == 200
    moved_review = move_response.get_json()
    assert moved_review["place_id"] == second_place_id
    assert moved_review["visibility_user_ids"] == [charlie_id]
    assert moved_review["inherits_place_visibility"] is True

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 404

    _login_session(client, "charlie")
    charlie_response = client.get(f"/api/v1/reviews/{review_id}")
    assert charlie_response.status_code == 200


def test_public_review_saved_as_private_on_private_place_inherits_place_allowlist(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "Public Then Private Place", created_by=alice_id, is_private=False)
    review_id = _create_review(
        app,
        user_id=alice_id,
        place_id=place_id,
        rating=4,
        is_private=False,
        title="Existing Public Review",
    )

    _login_session(client, "alice")
    place_update_response = client.put(
        f"/api/v1/places/{place_id}",
        json={
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )
    assert place_update_response.status_code == 200

    review_update_response = client.put(
        f"/api/v1/reviews/{review_id}",
        json={
            "title": "Now inherited from place",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )

    assert review_update_response.status_code == 200
    updated_review = review_update_response.get_json()
    assert updated_review["is_private"] is True
    assert updated_review["visibility_user_ids"] == [bob_id]
    assert updated_review["inherits_place_visibility"] is True

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 200


def test_place_becoming_private_snapshots_existing_public_reviews(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    _create_user(app, "charlie")
    place_id = _create_place(app, "Transition Place", created_by=alice_id, is_private=False)
    review_id = _create_review(
        app,
        user_id=alice_id,
        place_id=place_id,
        rating=5,
        is_private=False,
        title="Existing Public Review",
    )

    _login_session(client, "alice")
    place_update_response = client.put(
        f"/api/v1/places/{place_id}",
        json={
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )

    assert place_update_response.status_code == 200

    owner_review_response = client.get(f"/api/v1/reviews/{review_id}")
    assert owner_review_response.status_code == 200
    review_data = owner_review_response.get_json()
    assert review_data["is_private"] is True
    assert review_data["visibility_user_ids"] == [bob_id]
    assert review_data["inherits_place_visibility"] is True

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 200


def test_public_review_on_private_place_reports_effective_shared_visibility(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "Restricted Badge Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])
    review_id = _create_review(
        app,
        user_id=alice_id,
        place_id=place_id,
        rating=5,
        is_private=False,
        title="Public Within Private Place",
    )

    _login_session(client, "alice")
    review_response = client.get(f"/api/v1/reviews/{review_id}")

    assert review_response.status_code == 200
    review_data = review_response.get_json()
    assert review_data["is_private"] is False
    assert review_data["visibility_mode"] == "public"
    assert review_data["effective_visibility_mode"] == "shared"


def test_private_place_allowlist_changes_do_not_broaden_existing_review_access(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    place_id = _create_place(app, "Inherited Rebase Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Inherited Review",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    review_id = create_response.get_json()["id"]

    update_place_response = client.put(
        f"/api/v1/places/{place_id}",
        json={
            "visibility_user_ids": [bob_id, charlie_id],
        },
        headers=_csrf_headers(client),
    )

    assert update_place_response.status_code == 200

    owner_review_response = client.get(f"/api/v1/reviews/{review_id}")
    assert owner_review_response.status_code == 200
    owner_review_data = owner_review_response.get_json()
    assert owner_review_data["visibility_user_ids"] == [bob_id]
    assert owner_review_data["inherits_place_visibility"] is False

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 200

    _login_session(client, "charlie")
    charlie_response = client.get(f"/api/v1/reviews/{review_id}")
    assert charlie_response.status_code == 404


def test_private_place_becoming_public_keeps_review_snapshot_private(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    charlie_id = _create_user(app, "charlie")
    place_id = _create_place(app, "Inherited Release Place", created_by=alice_id, is_private=True)
    _set_place_visible_users(app, place_id, [bob_id])

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Inherited Review",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    review_id = create_response.get_json()["id"]

    update_place_response = client.put(
        f"/api/v1/places/{place_id}",
        json={
            "is_private": False,
            "visibility_user_ids": [],
        },
        headers=_csrf_headers(client),
    )

    assert update_place_response.status_code == 200

    owner_review_response = client.get(f"/api/v1/reviews/{review_id}")
    assert owner_review_response.status_code == 200
    review_data = owner_review_response.get_json()
    assert review_data["is_private"] is True
    assert review_data["visibility_mode"] == "shared"
    assert review_data["effective_visibility_mode"] == "shared"
    assert review_data["inherits_place_visibility"] is False

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{review_id}")
    assert bob_response.status_code == 200

    _login_session(client, "charlie")
    charlie_response = client.get(f"/api/v1/reviews/{review_id}")
    assert charlie_response.status_code == 404


def test_inline_private_place_review_inherits_inline_place_allowlist(app, client):
    _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    _create_user(app, "charlie")

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/reviews",
        json={
            "place_name": "Inline Private Place",
            "place_is_private": True,
            "place_visibility_user_ids": [bob_id],
            "rating": 5,
            "title": "Inline Private Review",
            "is_private": True,
        },
        headers=_csrf_headers(client),
    )

    assert create_response.status_code == 201
    created_review = create_response.get_json()
    assert created_review["is_private"] is True
    assert created_review["visibility_user_ids"] == [bob_id]
    assert created_review["inherits_place_visibility"] is True

    _login_session(client, "bob")
    bob_response = client.get(f"/api/v1/reviews/{created_review['id']}")
    assert bob_response.status_code == 200


def test_password_change_invalidates_existing_tokens(app, client):
    _create_user(app, "alice")

    _login_session(client, "alice")

    change_response = client.post(
        "/api/v1/auth/change-password",
        json={
            "current_password": "Password123!",
            "new_password": "NewPassword123!",
        },
        headers=_csrf_headers(client),
    )
    me_response = client.get("/api/v1/auth/me")
    refresh_response = client.post("/api/v1/auth/refresh")
    relogin_response = _login(client, "alice", password="NewPassword123!")

    assert change_response.status_code == 200
    assert me_response.status_code == 401
    assert refresh_response.status_code == 401
    assert relogin_response.status_code == 200


def test_admin_reset_password_requires_manual_password_or_generate(app, client):
    _create_user(app, "admin", is_admin=True)
    bob_id = _create_user(app, "bob")

    _login_session(client, "admin")
    response = client.post(
        f"/api/v1/users/{bob_id}/reset-password",
        json={},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Validation error"
    assert "new_password" in response.get_json()["details"]


def test_admin_generated_reset_password_meets_complexity_policy(app, client):
    _create_user(app, "admin", is_admin=True)
    bob_id = _create_user(app, "bob")

    _login_session(client, "admin")
    response = client.post(
        f"/api/v1/users/{bob_id}/reset-password",
        json={"generate": True},
        headers=_csrf_headers(client),
    )
    new_password = response.get_json()["new_password"]

    from app.utils.security import validate_password_complexity

    assert response.status_code == 200
    assert validate_password_complexity(new_password) == new_password


def test_admin_manual_reset_password_uses_complexity_policy(app, client):
    _create_user(app, "admin", is_admin=True)
    bob_id = _create_user(app, "bob")

    _login_session(client, "admin")
    response = client.post(
        f"/api/v1/users/{bob_id}/reset-password",
        json={"new_password": "password123"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Validation error"


def test_admin_reset_password_clears_user_2fa_state(app, client):
    _create_user(app, "admin", is_admin=True)
    bob_id = _create_user(app, "bob")

    _login_session(client, "bob")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        totp_code = pyotp.TOTP(db.session.get(User, bob_id).totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )

    assert confirm_response.status_code == 200
    assert confirm_response.get_json()["recovery_codes"]

    _login_session(client, "admin")
    reset_response = client.post(
        f"/api/v1/users/{bob_id}/reset-password",
        json={"generate": True},
        headers=_csrf_headers(client),
    )

    assert reset_response.status_code == 200
    assert reset_response.get_json()["user"]["totp_enabled"] is False

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, bob_id)
        assert user.totp_secret is None
        assert user.totp_enabled is False
        assert user.totp_last_counter is None
        assert user.recovery_codes is None


def test_expired_access_token_keeps_refresh_cookie_available(app, client):
    _create_user(app, "alice")
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(seconds=1)

    _login_session(client, "alice")
    assert _get_cookie(client, "refresh_token_cookie") is not None

    time.sleep(1.1)

    me_response = client.get("/api/v1/auth/me")
    refresh_cookie = _get_cookie(client, "refresh_token_cookie")
    refresh_response = client.post(
        "/api/v1/auth/refresh",
        headers=_csrf_headers(client, refresh=True),
    )

    assert me_response.status_code == 401
    assert refresh_cookie is not None
    assert refresh_response.status_code == 200


def test_login_is_rate_limited(app, client):
    _create_user(app, "alice")
    remote_addr = "198.51.100.23"

    responses = [
        _login(client, "alice", password="wrong-password", remote_addr=remote_addr)
        for _ in range(6)
    ]

    assert [response.status_code for response in responses[:5]] == [401] * 5
    assert responses[5].status_code == 429
    assert responses[5].get_json()["error"] == "Rate limit exceeded"


def test_username_change_rotates_cookie_session(app, client):
    alice_id = _create_user(app, "alice")

    _login_session(client, "alice")
    old_cookie = _get_cookie(client, "access_token_cookie")

    response = client.put(
        f"/api/v1/users/{alice_id}",
        json={"username": "alice_renamed"},
        headers=_csrf_headers(client),
    )
    me_response = client.get("/api/v1/auth/me")
    new_cookie = _get_cookie(client, "access_token_cookie")

    assert response.status_code == 200
    assert response.get_json()["username"] == "alice_renamed"
    assert old_cookie is not None
    assert new_cookie is not None
    assert new_cookie.value != old_cookie.value
    assert me_response.status_code == 200
    assert me_response.get_json()["username"] == "alice_renamed"


def test_place_owner_can_update_coordinates_without_full_payload(app, client):
    alice_id = _create_user(app, "alice")
    place_id = _create_place(app, "Coordinate Spot", created_by=alice_id)

    _login_session(client, "alice")
    response = client.put(
        f"/api/v1/places/{place_id}",
        json={"latitude": 40.4168, "longitude": -3.7038},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    place = _get_place(app, place_id)
    assert place["name"] == "Coordinate Spot"
    assert place["latitude"] == 40.4168
    assert place["longitude"] == -3.7038


def test_review_photo_limit_is_enforced_in_backend(app, client):
    alice_id = _create_user(app, "alice")
    place_id = _create_place(app, "Photo Spot", created_by=alice_id)
    review_id = _create_review(app, user_id=alice_id, place_id=place_id)

    for index in range(5):
        _create_photo(app, review_id, filename=f"existing-{index}.png")

    _login_session(client, "alice")
    response = client.post(
        f"/api/v1/reviews/{review_id}/photos",
        data={"photos": [_image_upload("extra.png")]},
        headers=_csrf_headers(client),
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Photo limit reached for this review"


def test_starting_2fa_setup_keeps_session_valid(app, client):
    user_id = _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    me_response = client.get("/api/v1/auth/me")
    setup_data = setup_response.get_json()

    assert setup_response.status_code == 200
    assert "qr_code" in setup_data
    assert setup_data["secret"]
    assert me_response.status_code == 200
    assert me_response.get_json()["username"] == "alice"

    with app.app_context():
        from app import db
        from app.models.user import User

        assert setup_data["secret"] == db.session.get(User, user_id).totp_secret


def test_version_endpoint_is_public(app, client):
    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert "version" in response.get_json()


def test_csrf_cookies_remain_readable_by_spa(app, client):
    _create_user(app, "alice")

    response = _login(client, "alice")

    assert response.status_code == 200
    assert client.get_cookie("csrf_access_token", path="/") is not None
    assert client.get_cookie("csrf_refresh_token", path="/") is not None


def test_2fa_recovery_code_logs_in_and_is_single_use(app, client):
    user_id = _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, user_id)
        totp_code = pyotp.TOTP(user.totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )
    assert confirm_response.status_code == 200
    recovery_code = confirm_response.get_json()["recovery_codes"][0]
    login_response = _login(client, "alice")
    assert login_response.status_code == 200
    temp_token = login_response.get_json()["temp_token"]

    with app.app_context():
        from app import db
        from app.models.user import User
        from app.utils.security import get_user_state_marker

        old_state_marker = get_user_state_marker(db.session.get(User, user_id))

    first_recovery_response = client.post(
        "/api/v1/auth/2fa/recover",
        json={
            "username": "alice",
            "temp_token": temp_token,
            "recovery_code": recovery_code.upper(),
        },
    )
    second_recovery_response = client.post(
        "/api/v1/auth/2fa/recover",
        json={
            "username": "alice",
            "temp_token": temp_token,
            "recovery_code": recovery_code,
        },
    )

    assert first_recovery_response.status_code == 200
    assert first_recovery_response.get_json()["user"]["username"] == "alice"
    assert first_recovery_response.get_json()["user"]["recovery_authenticated"] is True
    assert second_recovery_response.status_code == 401

    with app.app_context():
        from app import db
        from app.models.user import User
        from app.utils.security import get_user_state_marker

        assert get_user_state_marker(db.session.get(User, user_id)) != old_state_marker


def test_2fa_recovery_code_requires_pending_temp_token(app, client):
    _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        user = User.query.filter_by(username="alice").first()
        totp_code = pyotp.TOTP(user.totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )
    assert confirm_response.status_code == 200
    recovery_code = confirm_response.get_json()["recovery_codes"][0]

    missing_token_response = client.post(
        "/api/v1/auth/2fa/recover",
        json={"username": "alice", "recovery_code": recovery_code},
    )

    assert missing_token_response.status_code == 400
    assert missing_token_response.get_json()["error"] == "Validation error"
    assert "temp_token" in missing_token_response.get_json()["details"]


def test_2fa_recovery_code_rate_limit_applies_per_user_across_ips(app, client):
    _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        user = User.query.filter_by(username="alice").first()
        totp_code = pyotp.TOTP(user.totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )
    assert confirm_response.status_code == 200

    login_response = _login(client, "alice")
    assert login_response.status_code == 200
    temp_token = login_response.get_json()["temp_token"]

    response_statuses = []
    for index in range(4):
        response = client.post(
            "/api/v1/auth/2fa/recover",
            json={
                "username": "alice",
                "temp_token": temp_token,
                "recovery_code": "deadbeef",
            },
            environ_overrides={"REMOTE_ADDR": f"10.0.0.{index + 1}"},
        )
        response_statuses.append(response.status_code)

    assert response_statuses[:3] == [401, 401, 401]
    assert response_statuses[3] == 429


def test_recovery_authenticated_session_can_disable_2fa_without_totp_code(app, client):
    user_id = _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, user_id)
        totp_code = pyotp.TOTP(user.totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )
    assert confirm_response.status_code == 200
    recovery_code = confirm_response.get_json()["recovery_codes"][0]

    login_response = _login(client, "alice")
    assert login_response.status_code == 200
    temp_token = login_response.get_json()["temp_token"]

    recovery_response = client.post(
        "/api/v1/auth/2fa/recover",
        json={
            "username": "alice",
            "temp_token": temp_token,
            "recovery_code": recovery_code,
        },
    )
    assert recovery_response.status_code == 200
    assert recovery_response.get_json()["user"]["recovery_authenticated"] is True

    refresh_response = client.post(
        "/api/v1/auth/refresh",
        headers=_csrf_headers(client, refresh=True),
    )
    assert refresh_response.status_code == 200

    me_response = client.get("/api/v1/auth/me")
    assert me_response.status_code == 200
    assert me_response.get_json()["recovery_authenticated"] is True

    disable_response = client.post(
        "/api/v1/auth/2fa/disable",
        json={"password": "Password123!"},
        headers=_csrf_headers(client),
    )

    assert disable_response.status_code == 200
    assert disable_response.get_json()["user"]["totp_enabled"] is False
    assert disable_response.get_json()["user"]["recovery_authenticated"] is False

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, user_id)
        assert user.totp_secret is None
        assert user.totp_enabled is False
        assert user.totp_last_counter is None
        assert user.recovery_codes is None


def test_normal_session_still_requires_totp_code_to_disable_2fa(app, client):
    user_id = _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, user_id)
        totp_code = pyotp.TOTP(user.totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )
    assert confirm_response.status_code == 200

    disable_response = client.post(
        "/api/v1/auth/2fa/disable",
        json={"password": "Password123!"},
        headers=_csrf_headers(client),
    )

    assert disable_response.status_code == 400
    assert disable_response.get_json()["error"] == "TOTP code required"


def test_2fa_setup_reuses_pending_secret(app, client):
    user_id = _create_user(app, "alice")

    _login_session(client, "alice")
    first_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert first_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        first_secret = db.session.get(User, user_id).totp_secret

    second_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))

    with app.app_context():
        from app import db
        from app.models.user import User

        second_secret = db.session.get(User, user_id).totp_secret

    assert second_response.status_code == 200
    assert second_response.get_json()["qr_code"] == first_response.get_json()["qr_code"]
    assert second_response.get_json()["secret"] == first_response.get_json()["secret"]
    assert second_secret == first_secret


def test_auth_responses_disable_caching(app, client):
    _create_user(app, "alice")

    response = _login(client, "alice")
    data = response.get_json()

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Pragma"] == "no-cache"
    assert "access_token" not in data
    assert "refresh_token" not in data
    assert data["user"]["username"] == "alice"
    assert _get_cookie(client, "access_token_cookie") is not None
    assert _get_cookie(client, "refresh_token_cookie") is not None


def test_validated_json_endpoints_reject_non_object_payloads(app, client):
    response = client.post("/api/v1/auth/login", json=[])

    assert response.status_code == 400
    assert response.get_json()["error"] == "Request body must be a JSON object"


def test_media_requires_auth_and_visibility(app, client):
    """Photos on private places/reviews must be inaccessible to outsiders."""
    import os
    from flask import current_app as _  # noqa: just trigger app context

    alice_id = _create_user(app, "alice")
    _create_user(app, "bob")

    # Create a private place + review + photo record
    private_place_id = _create_place(app, "Private Spot", created_by=alice_id, is_private=True)
    review_id = _create_review(
        app, user_id=alice_id, place_id=private_place_id,
        rating=5, is_private=True, title="Secret review",
    )
    _create_photo(app, review_id, filename="secret.jpg")

    # Write a dummy file so send_from_directory can serve it
    with app.app_context():
        photos_dir = os.path.join(app.config["UPLOAD_FOLDER"], "photos")
        os.makedirs(photos_dir, exist_ok=True)
        with open(os.path.join(photos_dir, "secret.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xffDUMMY")

    # Unauthenticated access must fail
    anon_response = client.get("/api/v1/media/photos/secret.jpg")
    assert anon_response.status_code == 401

    # Bob (not the owner) must be denied
    _login_session(client, "bob")
    bob_response = client.get("/api/v1/media/photos/secret.jpg")
    assert bob_response.status_code == 404

    # Alice (the owner) should get the file
    _login_session(client, "alice")
    alice_response = client.get("/api/v1/media/photos/secret.jpg")
    assert alice_response.status_code == 200

    # Old /uploads/ path must be dead
    legacy_response = client.get("/uploads/photos/secret.jpg")
    assert legacy_response.status_code == 404


def test_shared_private_media_is_available_only_to_selected_users(app, client):
    """Whitelist-based visibility must also protect authenticated media."""
    import os

    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    _create_user(app, "charlie")

    _login_session(client, "alice")
    place_response = client.post(
        "/api/v1/places",
        json={
            "name": "Shared Photo Spot",
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )
    assert place_response.status_code == 201
    place_id = place_response.get_json()["id"]

    review_response = client.post(
        "/api/v1/reviews",
        json={
            "place_id": place_id,
            "rating": 5,
            "title": "Shared Photo Review",
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )
    assert review_response.status_code == 201
    review_id = review_response.get_json()["id"]

    _create_photo(app, review_id, filename="shared-secret.jpg")

    with app.app_context():
        photos_dir = os.path.join(app.config["UPLOAD_FOLDER"], "photos")
        os.makedirs(photos_dir, exist_ok=True)
        with open(os.path.join(photos_dir, "shared-secret.jpg"), "wb") as file_handle:
            file_handle.write(b"\xff\xd8\xffSHARED")

    _login_session(client, "bob")
    bob_response = client.get("/api/v1/media/photos/shared-secret.jpg")
    assert bob_response.status_code == 200

    _login_session(client, "charlie")
    charlie_response = client.get("/api/v1/media/photos/shared-secret.jpg")
    assert charlie_response.status_code == 404


def test_user_update_endpoint_rejects_password_changes(app, client):
    alice_id = _create_user(app, "alice")

    _login_session(client, "alice")
    response = client.put(
        f"/api/v1/users/{alice_id}",
        json={"password": "NewPassword123!"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Validation error"

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, alice_id)
        assert user.check_password("Password123!")
        assert not user.check_password("NewPassword123!")


def test_last_admin_cannot_demote_themselves(app, client):
    admin_id = _create_user(app, "admin", is_admin=True)

    _login_session(client, "admin")
    response = client.put(
        f"/api/v1/users/{admin_id}",
        json={"is_admin": False},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Cannot remove the last admin"


def test_place_partial_update_preserves_existing_fields(app, client):
    alice_id = _create_user(app, "alice")

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/places",
        json={
            "name": "Partial Spot",
            "address": "123 Main Street",
            "category": "park",
            "latitude": 1.0,
            "longitude": 2.0,
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    place_id = create_response.get_json()["id"]

    update_response = client.put(
        f"/api/v1/places/{place_id}",
        json={"latitude": 40.4168, "longitude": -3.7038},
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 200
    place = _get_place(app, place_id)
    assert place["name"] == "Partial Spot"
    assert place["address"] == "123 Main Street"
    assert place["category"] == "park"
    assert place["latitude"] == 40.4168
    assert place["longitude"] == -3.7038


def test_private_place_can_become_public_without_explicit_visibility_list(app, client):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/places",
        json={
            "name": "Shared Then Public",
            "is_private": True,
            "visibility_user_ids": [bob_id],
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    place_id = create_response.get_json()["id"]

    update_response = client.put(
        f"/api/v1/places/{place_id}",
        json={"is_private": False},
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 200
    assert update_response.get_json()["is_private"] is False
    assert update_response.get_json()["visibility_user_ids"] == []
    with app.app_context():
        from app import db
        from app.models.place import Place

        assert list(db.session.get(Place, place_id).visible_users) == []


def test_place_content_type_change_clears_incompatible_details(app, client):
    alice_id = _create_user(app, "alice")

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/places",
        json={
            "name": "Blade Runner",
            "content_type": "movie",
            "details": {"director": "Ridley Scott"},
        },
        headers=_csrf_headers(client),
    )
    assert create_response.status_code == 201
    place_id = create_response.get_json()["id"]

    update_response = client.put(
        f"/api/v1/places/{place_id}",
        json={"content_type": "book"},
        headers=_csrf_headers(client),
    )

    assert update_response.status_code == 200
    assert update_response.get_json()["details"] == {}


def test_pagination_parameters_are_clamped(app, client):
    alice_id = _create_user(app, "alice")
    _create_place(app, "Clamp Spot", created_by=alice_id)

    _login_session(client, "alice")
    places_response = client.get(
        "/api/v1/places", query_string={"page": 0, "per_page": -5}
    )
    reviews_response = client.get(
        "/api/v1/reviews", query_string={"page": -3, "per_page": 0}
    )

    assert places_response.status_code == 200
    assert places_response.get_json()["page"] == 1
    assert places_response.get_json()["per_page"] == 1
    assert reviews_response.status_code == 200
    assert reviews_response.get_json()["page"] == 1
    assert reviews_response.get_json()["per_page"] == 1


def test_corrupted_image_upload_returns_validation_error(app, client):
    alice_id = _create_user(app, "alice")
    place_id = _create_place(app, "Broken Image Spot", created_by=alice_id)
    review_id = _create_review(app, user_id=alice_id, place_id=place_id)

    _login_session(client, "alice")
    corrupted_png = (io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"not-a-real-image"), "bad.png")
    response = client.post(
        f"/api/v1/reviews/{review_id}/photos",
        data={"photos": [corrupted_png]},
        headers=_csrf_headers(client),
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["uploaded"] == []
    assert payload["errors"][0]["error"] == "Invalid or corrupted image file"


def test_invalid_webp_container_is_rejected(app, client):
    alice_id = _create_user(app, "alice")
    place_id = _create_place(app, "Fake WebP Spot", created_by=alice_id)
    review_id = _create_review(app, user_id=alice_id, place_id=place_id)

    _login_session(client, "alice")
    fake_webp = (io.BytesIO(b"RIFF\x00\x00\x00\x00WAVEfmt "), "fake.webp")
    response = client.post(
        f"/api/v1/reviews/{review_id}/photos",
        data={"photos": [fake_webp]},
        headers=_csrf_headers(client),
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["uploaded"] == []


def test_2fa_pending_token_is_invalidated_after_state_change(app, client):
    user_id = _create_user(app, "alice")

    _login_session(client, "alice")
    setup_response = client.post("/api/v1/auth/2fa/setup", headers=_csrf_headers(client))
    assert setup_response.status_code == 200

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, user_id)
        totp_code = pyotp.TOTP(user.totp_secret).now()

    confirm_response = client.post(
        "/api/v1/auth/2fa/confirm-setup",
        json={"totp_code": totp_code},
        headers=_csrf_headers(client),
    )
    assert confirm_response.status_code == 200

    login_response = _login(client, "alice")
    assert login_response.status_code == 200
    temp_token = login_response.get_json()["temp_token"]

    with app.app_context():
        from app import db
        from app.models.user import User

        user = db.session.get(User, user_id)
        user.set_password("ChangedPassword123!")
        db.session.commit()

    verify_response = client.post(
        "/api/v1/auth/2fa/verify",
        json={"temp_token": temp_token, "totp_code": totp_code},
    )

    assert verify_response.status_code == 401
    assert verify_response.get_json()["error"] == "Invalid token"


def test_delete_account_removes_photo_files(app, client):
    import os

    user_id = _create_user(app, "alice")
    place_id = _create_place(app, "Photo Cleanup Spot", created_by=user_id)
    review_id = _create_review(app, user_id=user_id, place_id=place_id)
    _create_photo(app, review_id, filename="cleanup.png")

    with app.app_context():
        photos_dir = os.path.join(app.config["UPLOAD_FOLDER"], "photos")
        thumbs_dir = os.path.join(photos_dir, "thumbnails")
        os.makedirs(thumbs_dir, exist_ok=True)
        photo_path = os.path.join(photos_dir, "cleanup.png")
        thumb_path = os.path.join(thumbs_dir, "cleanup.png")
        with open(photo_path, "wb") as photo_file:
            photo_file.write(b"photo")
        with open(thumb_path, "wb") as thumb_file:
            thumb_file.write(b"thumb")

    _login_session(client, "alice")
    response = client.post(
        "/api/v1/auth/delete-account",
        json={"password": "Password123!"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert not os.path.exists(photo_path)
    assert not os.path.exists(thumb_path)


def test_sqlite_foreign_keys_clean_associations_and_owner_references(app):
    from sqlalchemy import text

    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "FK Place", created_by=alice_id)
    review_id = _create_review(app, user_id=bob_id, place_id=place_id)

    with app.app_context():
        from app import db
        from app.models.place import Place
        from app.models.review import Review
        from app.models.user import User

        place = db.session.get(Place, place_id)
        place.visible_users = User.query.filter(User.id.in_([bob_id])).all()
        review = db.session.get(Review, review_id)
        review.visible_users = User.query.filter(User.id.in_([bob_id])).all()
        db.session.commit()

        db.session.delete(place)
        db.session.commit()

        place_rows = db.session.execute(
            text("SELECT COUNT(*) FROM place_visible_users WHERE place_id = :place_id"),
            {"place_id": place_id},
        ).scalar()
        review_rows = db.session.execute(
            text("SELECT COUNT(*) FROM review_visible_users WHERE review_id = :review_id"),
            {"review_id": review_id},
        ).scalar()
        assert place_rows == 0
        assert review_rows == 0

    owned_place_id = _create_place(app, "Owned Place", created_by=alice_id)
    with app.app_context():
        from app import db
        from app.models.place import Place
        from app.models.user import User

        db.session.delete(db.session.get(User, alice_id))
        db.session.commit()

        owned_place = db.session.get(Place, owned_place_id)
        assert owned_place is not None
        assert owned_place.created_by is None


def test_sanitize_string_does_not_double_escape_ampersands(app, client):
    alice_id = _create_user(app, "alice")

    _login_session(client, "alice")
    create_response = client.post(
        "/api/v1/places",
        json={"name": "Tom & Jerry"},
        headers=_csrf_headers(client),
    )

    assert create_response.status_code == 201
    place_id = create_response.get_json()["id"]
    assert _get_place(app, place_id)["name"] == "Tom & Jerry"


def test_media_responses_are_private_and_not_cached(app, client):
    import os

    alice_id = _create_user(app, "alice")
    place_id = _create_place(app, "Private Cache Spot", created_by=alice_id)
    review_id = _create_review(app, user_id=alice_id, place_id=place_id)
    _create_photo(app, review_id, filename="private-cache.png")

    with app.app_context():
        photos_dir = os.path.join(app.config["UPLOAD_FOLDER"], "photos")
        os.makedirs(photos_dir, exist_ok=True)
        with open(os.path.join(photos_dir, "private-cache.png"), "wb") as file_handle:
            file_handle.write(b"\x89PNG\r\n\x1a\nDUMMY")

    _login_session(client, "alice")
    response = client.get("/api/v1/media/photos/private-cache.png")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"


def test_admin_shareable_user_lookup_is_paginated(app, client):
    _create_user(app, "admin", is_admin=True)
    for name in ("alice", "bob", "charlie", "dave", "erin"):
        _create_user(app, name)

    _login_session(client, "admin")
    response = client.get(
        "/api/v1/users/shareable",
        query_string={"page": 2, "per_page": 2},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["total"] == 5
    assert payload["page"] == 2
    assert payload["pages"] == 3
    assert payload["per_page"] == 2
    assert [user["username"] for user in payload["users"]] == ["charlie", "dave"]


def test_create_user_handles_username_integrity_error(app, client, monkeypatch):
    _create_user(app, "admin", is_admin=True)
    _create_user(app, "taken")
    _login_session(client, "admin")

    class _NoExistingUserQuery:
        def filter_by(self, **kwargs):
            return self

        def first(self):
            return None

    from app.models.user import User

    monkeypatch.setattr(User, "query", _NoExistingUserQuery())

    response = client.post(
        "/api/v1/users",
        json={"username": "taken", "password": "Password123!"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 409
    assert response.get_json()["error"] == "Username already exists"


def test_logout_revokes_previously_issued_tokens(app, client):
    _create_user(app, "alice")
    _login_session(client, "alice")
    old_access = _get_cookie(client, "access_token_cookie").value
    old_refresh = _get_cookie(client, "refresh_token_cookie").value
    old_refresh_csrf = _get_cookie(client, "csrf_refresh_token").value

    logout_response = client.post(
        "/api/v1/auth/logout",
        headers=_csrf_headers(client),
    )
    assert logout_response.status_code == 200

    client.set_cookie("access_token_cookie", old_access, path="/api/")
    me_response = client.get("/api/v1/auth/me")
    assert me_response.status_code == 401

    client.set_cookie(
        "refresh_token_cookie",
        old_refresh,
        path="/api/v1/auth/refresh",
    )
    refresh_response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": old_refresh_csrf},
    )
    assert refresh_response.status_code == 401


def test_logout_requires_csrf_when_authenticated(app, client):
    _create_user(app, "alice")
    _login_session(client, "alice")

    response = client.post("/api/v1/auth/logout")

    assert response.status_code == 401
    assert response.get_json()["error"] == "Missing or invalid CSRF token"


def test_review_update_schema_does_not_inject_place_defaults():
    from app.schemas.review_schema import ReviewUpdateSchema

    loaded = ReviewUpdateSchema().load({"title": "Only title"})

    assert loaded == {"title": "Only title"}
    assert "place_is_private" not in loaded
    assert "place_content_type" not in loaded


def test_place_rating_properties_only_count_visible_reviews(app):
    alice_id = _create_user(app, "alice")
    bob_id = _create_user(app, "bob")
    place_id = _create_place(app, "Visible Rating Spot", created_by=alice_id)
    _create_review(app, user_id=alice_id, place_id=place_id, rating=5, is_private=False)
    _create_review(app, user_id=bob_id, place_id=place_id, rating=1, is_private=True)

    with app.app_context():
        from app import db
        from app.models.place import Place

        place = db.session.get(Place, place_id)
        assert place.review_count == 1
        assert place.avg_rating == 5.0


def test_api_responses_disable_caching_by_default(app, client):
    alice_id = _create_user(app, "alice")
    _create_place(app, "Cache Default Spot", created_by=alice_id)

    _login_session(client, "alice")
    places_response = client.get("/api/v1/places")
    stats_response = client.get(f"/api/v1/stats/user/{alice_id}")

    assert places_response.status_code == 200
    assert places_response.headers["Cache-Control"] == "no-store"
    assert stats_response.status_code == 200
    assert stats_response.headers["Cache-Control"] == "no-store"


def test_review_creation_is_rate_limited(app, client):
    alice_id = _create_user(app, "alice")
    place_id = _create_place(app, "Spam Spot", created_by=alice_id)

    _login_session(client, "alice")
    responses = [
        client.post(
            "/api/v1/reviews",
            json={"place_id": place_id, "rating": 5, "title": f"Spam {index}"},
            headers=_csrf_headers(client),
        )
        for index in range(31)
    ]

    assert all(response.status_code == 201 for response in responses[:30])
    assert responses[30].status_code == 429
    assert responses[30].get_json()["error"] == "Rate limit exceeded"
