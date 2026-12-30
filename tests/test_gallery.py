"""Tests for the admin-managed public gallery."""
import os
from io import BytesIO
from datetime import datetime, timedelta, timezone
from app import db
from app.models.announcement import Announcement
from app.models.user import User
from app.models.gallery import GalleryItem


def _create_admin(app, email="admin@test.com"):
    with app.app_context():
        u = User(email=email, first_name="Admin", last_name="One", role="admin")
        u.set_password("password123")
        db.session.add(u)
        db.session.commit()
        return u.id


def _create_student(app, email="stu@test.com"):
    with app.app_context():
        u = User(email=email, first_name="Stu", last_name="Dent", role="student")
        u.set_password("password123")
        db.session.add(u)
        db.session.commit()
        return u.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        sess["_sess_v"] = 1


def _gallery_folder(app):
    return app.config["GALLERY_UPLOAD_FOLDER"]


def test_gallery_admin_page_requires_admin(app, client):
    stu_id = _create_student(app)
    _login(client, stu_id)
    resp = client.get("/admin/gallery")
    assert resp.status_code == 302  # student redirected away


def test_admin_uploads_gallery_image(app, client):
    admin_id = _create_admin(app)
    _login(client, admin_id)
    png = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes"
    data = {
        "alt": "Grand Opening",
        "category": "events",
        "image": (BytesIO(png), "opening.png"),
    }
    resp = client.post(
        "/admin/gallery", data=data, content_type="multipart/form-data"
    )
    assert resp.status_code == 302

    with app.app_context():
        item = GalleryItem.query.first()
        assert item is not None
        assert item.alt == "Grand Opening"
        assert item.category == "events"
        assert item.filename.endswith("opening.png")
        saved = os.path.join(_gallery_folder(app), item.filename)
        assert os.path.exists(saved)
        with open(saved, "rb") as f:
            assert f.read() == png
        image_response = client.get(f"/media/gallery/{item.filename}")
        assert image_response.status_code == 200
        assert image_response.data == png
        # cleanup
        try:
            os.remove(saved)
        except OSError:
            pass


def test_admin_deletes_gallery_image(app, client):
    admin_id = _create_admin(app)
    with app.app_context():
        item = GalleryItem(filename="tmp_delete.jpg", alt="X", category="campus")
        db.session.add(item)
        db.session.commit()
        item_id = item.id
        # create a stub file on disk to confirm it is removed
        path = os.path.join(_gallery_folder(app), "tmp_delete.jpg")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"stub")
    _login(client, admin_id)
    resp = client.post(f"/admin/gallery/{item_id}/delete")
    assert resp.status_code == 302
    with app.app_context():
        assert GalleryItem.query.get(item_id) is None
        assert not os.path.exists(path)


def test_public_gallery_renders_db_images(app, client):
    with app.app_context():
        db.session.add(GalleryItem(filename="x.png", alt="Alpha", category="events"))
        db.session.commit()
    resp = client.get("/gallery")
    assert resp.status_code == 200
    assert b"Alpha" in resp.data
    assert b"/media/gallery/x.png" in resp.data


def test_seeded_gallery_assets_remain_available(app, client):
    response = client.get("/media/gallery/hero-img4.jpeg")
    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"


def test_gallery_images_are_not_blocked_by_site_rate_limit(app, client):
    app.config["RATELIMIT_DEFAULT"] = "1 per day"

    for _ in range(3):
        response = client.get("/media/gallery/hero-img4.jpeg")
        assert response.status_code == 200
        assert response.mimetype == "image/jpeg"


def test_landing_shows_latest_gallery_images(app, client):
    with app.app_context():
        for i in range(6):
            db.session.add(GalleryItem(filename=f"g{i}.png", alt=f"Alt {i}", category="events"))
        db.session.commit()
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "/media/gallery/g0.png" in html


def test_blog_posts_keep_own_images_when_gallery_changes(app, client):
    upload_folder = app.config["UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)
    filenames = [f"blog-own-{index}.jpg" for index in range(3)]
    paths = []

    try:
        with app.app_context():
            now = datetime.now(timezone.utc)
            db.session.add(GalleryItem(
                filename="original-gallery.jpg",
                alt="Original gallery image",
                category="events",
                created_at=now,
            ))
            for index, filename in enumerate(filenames):
                path = os.path.join(upload_folder, filename)
                paths.append(path)
                with open(path, "wb") as image_file:
                    image_file.write(b"blog image")
                db.session.add(Announcement(
                    title=f"Blog post {index}",
                    content=f"Content for post {index}",
                    image_filename=filename,
                    created_at=now - timedelta(days=index),
                ))
            db.session.commit()
            posts = Announcement.query.order_by(
                Announcement.is_pinned.desc(), Announcement.created_at.desc()
            ).all()
            post_ids = [post.id for post in posts]

            for index in range(3):
                db.session.add(GalleryItem(
                    filename=f"new-gallery-{index}.jpg",
                    alt=f"New gallery image {index}",
                    category="events",
                    created_at=now + timedelta(minutes=index + 1),
                ))
            db.session.commit()

        landing = client.get("/")
        assert landing.status_code == 200
        landing_html = landing.get_data(as_text=True)
        blog_section = landing_html.split('<section id="blog">', 1)[1].split(
            '<section class="gallery-section">', 1
        )[0]
        for filename in filenames:
            assert f"/media/uploads/{filename}" in blog_section
        assert "/media/gallery/" not in blog_section

        for index, post_id in enumerate(post_ids):
            detail = client.get(f"/blog/{post_id}")
            assert detail.status_code == 200
            detail_html = detail.get_data(as_text=True)
            assert (
                f"background-image: url('/media/uploads/{filenames[index]}')"
                in detail_html
            )
            for filename in filenames:
                assert f"/media/uploads/{filename}" in detail_html
            assert "/media/gallery/" not in detail_html
    finally:
        for path in paths:
            try:
                os.remove(path)
            except OSError:
                pass


def test_blog_without_image_uses_fixed_fallback_not_gallery(app, client):
    with app.app_context():
        db.session.add(Announcement(
            title="Post without an image",
            content="This post should use the fixed blog fallback.",
        ))
        db.session.add(GalleryItem(
            filename="newest-gallery.jpg",
            alt="Newest gallery image",
            category="events",
        ))
        db.session.commit()
        post_id = Announcement.query.first().id

    landing = client.get("/")
    assert landing.status_code == 200
    blog_section = landing.get_data(as_text=True).split(
        '<section id="blog">', 1
    )[1].split('<section class="gallery-section">', 1)[0]
    assert "/static/images/image2.jpeg" in blog_section
    assert "/media/gallery/" not in blog_section

    detail = client.get(f"/blog/{post_id}")
    assert detail.status_code == 200
    assert 'class="blog-hero blog-hero-gradient"' in detail.get_data(as_text=True)
