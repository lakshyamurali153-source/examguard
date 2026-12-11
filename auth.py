"""Login helpers: password hashing and the @login_required(...) role check.

PLAIN WORDS: a *role* is what kind of person you are (student, proctor, admin).
Every page/API says which roles may use it. If you are not logged in you are sent to the
login page; if you are logged in with the wrong role you get "not allowed".
"""
from functools import wraps

from flask import jsonify, redirect, request, session
from werkzeug.security import check_password_hash, generate_password_hash

ROLES = ("student", "proctor", "admin")


def hash_password(password):
    """Turn a password into a scrambled text. The real password is never stored."""
    return generate_password_hash(password)


def password_ok(stored_hash, password):
    return check_password_hash(stored_hash, password)


def login_required(*allowed_roles):
    """Put above a route:  @login_required("admin")  or  @login_required("proctor", "admin")."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            role = session.get("role")
            is_api = request.path.startswith("/api/")
            if role is None:                                   # not logged in
                return (jsonify(ok=False, error="login required"), 401) if is_api else redirect("/login")
            if role not in allowed_roles:                      # logged in, wrong role
                return (jsonify(ok=False, error="not allowed for your role"), 403) if is_api \
                    else ("Not allowed for your role", 403)
            return view(*args, **kwargs)
        return wrapper
    return decorator
