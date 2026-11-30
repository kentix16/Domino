import re
import secrets
import sqlite3

from flask import Blueprint, current_app, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from .database import database
from .game_state import prepare_logout

auth_bp = Blueprint("auth", __name__)
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,24}$")


def current_username() -> str | None:
    user_id = session.get("user_id")
    if not user_id:
        return None
    with database() as connection:
        user = connection.execute(
            "SELECT username FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return user["username"] if user else None


def _json_data() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _credentials(data: dict, registering: bool) -> tuple[str, str]:
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not USERNAME_PATTERN.fullmatch(username.strip()):
        raise ValueError("L’identifiant doit contenir 3 à 24 lettres, chiffres ou _")
    if not isinstance(password, str) or not password or len(password) > 128:
        raise ValueError("Mot de passe invalide")
    if registering and len(password) < 8:
        raise ValueError("Le mot de passe doit contenir au moins 8 caractères")
    return username.strip(), password


@auth_bp.get("/auth")
def api_auth():
    username = current_username()
    return jsonify({"authenticated": username is not None, "username": username})


@auth_bp.post("/register")
def api_register():
    try:
        username, password = _credentials(_json_data(), registering=True)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    user_id = secrets.token_hex(16)
    try:
        with database() as connection:
            connection.execute(
                "INSERT INTO users (id, username, password_hash) VALUES (?, ?, ?)",
                (user_id, username, generate_password_hash(password)),
            )
    except sqlite3.IntegrityError:
        return jsonify({"error": "Cet identifiant est déjà utilisé"}), 409

    session.clear()
    session["user_id"] = user_id
    return jsonify({"authenticated": True, "username": username})


@auth_bp.post("/login")
def api_login():
    try:
        username, password = _credentials(_json_data(), registering=False)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    with database() as connection:
        user = connection.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if user is None or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Identifiant ou mot de passe incorrect"}), 401

    session.clear()
    session["user_id"] = user["id"]
    return jsonify({"authenticated": True, "username": user["username"]})


@auth_bp.post("/logout")
def api_logout():
    error = prepare_logout()
    if error:
        return jsonify({"error": error}), 409
    session.clear()
    return jsonify({"ok": True})
