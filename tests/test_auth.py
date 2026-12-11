"""Tests for login + roles. No database or camera needed: we build a tiny Flask app with the same rules."""
import pytest
from flask import Flask, session

import auth


@pytest.fixture
def client():
    app = Flask(__name__)
    app.secret_key = "test"

    @app.get("/set/<role>")                       # test helper: pretend this role logged in
    def set_role(role):
        session["role"] = role
        return "ok"

    @app.get("/exam")
    @auth.login_required("student")
    def exam():
        return "exam"

    @app.get("/dashboard")
    @auth.login_required("proctor", "admin")
    def dash():
        return "dash"

    @app.delete("/api/session/<sid>")
    @auth.login_required("admin")
    def delete(sid):
        return {"ok": True}

    return app.test_client()


def test_password_is_hashed_and_checked():
    h = auth.hash_password("secret1")
    assert h != "secret1"
    assert auth.password_ok(h, "secret1")
    assert not auth.password_ok(h, "wrong")


def test_same_password_gives_different_hashes():
    assert auth.hash_password("abc") != auth.hash_password("abc")      # random salt


def test_not_logged_in_page_goes_to_login(client):
    r = client.get("/dashboard")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_not_logged_in_api_gets_401(client):
    assert client.delete("/api/session/X").status_code == 401


def test_student_cannot_open_dashboard(client):
    client.get("/set/student")
    assert client.get("/dashboard").status_code == 403


def test_proctor_cannot_open_exam_page(client):
    client.get("/set/proctor")
    assert client.get("/exam").status_code == 403


def test_proctor_and_admin_can_open_dashboard(client):
    for role in ("proctor", "admin"):
        client.get(f"/set/{role}")
        assert client.get("/dashboard").status_code == 200


@pytest.mark.parametrize("role,code", [("student", 403), ("proctor", 403), ("admin", 200)])
def test_only_admin_can_delete(client, role, code):
    client.get(f"/set/{role}")
    assert client.delete("/api/session/X").status_code == code
