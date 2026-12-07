import os
import re
import json
import hmac
import secrets
import smtplib
import csv
import random
import uuid
import requests
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from datetime import datetime, date

import sys
import threading
from io import BytesIO
from flask import Flask, request, jsonify, send_from_directory, redirect, abort, session, make_response, send_file
from flask_cors import CORS
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import catalog as catalog_service
import orders_service

# Load environment variables from project root .env (fallback to Frontend/.env)
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__, static_folder=None)


def _load_or_create_secret_key():
    env_key = os.getenv("FLASK_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    secret_path = os.path.join(BASE_DIR, "database", ".session_secret")
    os.makedirs(os.path.dirname(secret_path), exist_ok=True)
    if os.path.exists(secret_path):
        try:
            with open(secret_path, "r", encoding="utf-8") as f:
                stored_key = f.read().strip()
            if len(stored_key) >= 32:
                return stored_key
        except OSError:
            pass
    generated_key = secrets.token_hex(32)
    try:
        with open(secret_path, "w", encoding="utf-8") as f:
            f.write(generated_key)
    except OSError:
        pass
    return generated_key


app.secret_key = _load_or_create_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_NAME"] = "lookify_session"
CORS(app, supports_credentials=True)  # Enable Cross-Origin Resource Sharing with credentials

WEB_LOGIN_DIR = BASE_DIR

# --- CONFIGURATION (Loaded from Environment) ---
SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SENDER_EMAIL = os.getenv("SENDER_EMAIL", "").strip()
SENDER_PASSWORD = os.getenv("SENDER_PASSWORD", "").strip()
ENABLE_EMAIL_SENDING = os.getenv("ENABLE_EMAIL_SENDING", "false").strip().lower() == "true"
ENABLE_TEST_EMAIL = os.getenv("ENABLE_TEST_EMAIL", "false").strip().lower() == "true"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

DB_FILE = os.path.join(BASE_DIR, "database", "orders.json")
USERS_FILE = os.path.join(BASE_DIR, "database", "users.json")
CARTS_FILE = os.path.join(BASE_DIR, "database", "carts.json")
db_lock = threading.Lock()

# Ensure database directory exists
os.makedirs(os.path.join(BASE_DIR, "database"), exist_ok=True)
for file in [DB_FILE, USERS_FILE]:
    if not os.path.exists(file):
        with open(file, "w", encoding="utf-8") as f:
            json.dump([], f)
if not os.path.exists(CARTS_FILE):
    with open(CARTS_FILE, "w", encoding="utf-8") as f:
        json.dump({}, f)


def verify_db():
    os.makedirs(os.path.join(BASE_DIR, "database"), exist_ok=True)
    for file in [DB_FILE, USERS_FILE]:
        if not os.path.exists(file):
            with open(file, "w", encoding="utf-8") as f:
                json.dump([], f)
    if not os.path.exists(CARTS_FILE):
        with open(CARTS_FILE, "w", encoding="utf-8") as f:
            json.dump({}, f)


def is_password_hashed(password_value):
    return isinstance(password_value, str) and (
        password_value.startswith("scrypt:") or password_value.startswith("pbkdf2:")
    )


def sanitize_user(user):
    return {k: v for k, v in user.items() if k != "password"}


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_CHARS_PATTERN = re.compile(r"^[0-9+\-\s()]+$")
ALLOWED_GENDERS = {"", "male", "female", "other", "prefer_not_to_say"}


def get_authenticated_email():
    return str(session.get("user_email", "")).strip().lower()


def load_users_unlocked():
    verify_db()
    with open(USERS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_users_unlocked(users):
    orders_service.atomic_write_json(USERS_FILE, users)


def load_orders_unlocked():
    verify_db()
    with open(DB_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
        return data if isinstance(data, list) else []


def save_orders_unlocked(orders):
    orders_service.atomic_write_json(DB_FILE, orders)


def find_order_by_id(orders, order_id):
    target = str(order_id or "").strip()
    if not target:
        return None, None
    for idx, o in enumerate(orders):
        if str(o.get("order_id", "")).strip() == target:
            return idx, o
    return None, None


def find_user_by_email(users, email):
    target = str(email or "").strip().lower()
    if not target:
        return None, None
    for idx, user in enumerate(users):
        if str(user.get("email", "")).strip().lower() == target:
            return idx, user
    return None, None


def validate_profile_updates(data, require_name=False):
    cleaned = {}

    if require_name or "name" in data:
        name = str(data.get("name", "")).strip()
        if not name:
            return None, "Full name is required."
        if len(name) < 2 or len(name) > 100:
            return None, "Full name must be between 2 and 100 characters."
        cleaned["name"] = name

    if "phone" in data:
        phone = str(data.get("phone", "") or "").strip()
        if phone:
            digits = re.sub(r"\D", "", phone)
            if not PHONE_CHARS_PATTERN.match(phone) or len(digits) < 7 or len(digits) > 15:
                return None, "Please enter a valid mobile number (7 to 15 digits)."
        cleaned["phone"] = phone

    if "dob" in data:
        dob = str(data.get("dob", "") or "").strip()
        if dob:
            try:
                parsed_dob = date.fromisoformat(dob)
            except ValueError:
                return None, "Date of birth must be in YYYY-MM-DD format."
            if parsed_dob > date.today():
                return None, "Date of birth cannot be in the future."
            if parsed_dob.year < 1900:
                return None, "Please enter a valid date of birth."
        cleaned["dob"] = dob

    if "gender" in data:
        gender = str(data.get("gender", "") or "").strip().lower()
        if gender not in ALLOWED_GENDERS:
            return None, "Invalid gender selection."
        cleaned["gender"] = gender

    return cleaned, None


def get_styles_csv_path():
    return catalog_service.get_dataset_status().get("styles_csv_path")


@app.route('/api/health', methods=['GET'])
def health_check():
    cat = catalog_service.get_catalog()
    ds = cat["dataset_status"]
    return jsonify({
        "status": "ok",
        "service": "lookify-flask",
        "api_version": "2.0-phase03",
        "catalog_mode": cat.get("catalog_mode", "local_demo_fallback"),
        "styles_csv_available": ds["styles_csv_available"],
        "images_available": ds["images_available"],
        "features_pkl_available": ds["features_pkl_available"],
        "filenames_pkl_available": ds["filenames_pkl_available"],
        "catalog_total": cat["total_count"],
        "curated_count": cat["curated_count"],
        "dataset_count": cat["dataset_count"],
        "gemini_configured": bool(GEMINI_API_KEY and not GEMINI_API_KEY.startswith("your_")),
        "email_enabled": ENABLE_EMAIL_SENDING and bool(SENDER_EMAIL and SENDER_PASSWORD),
        "pwa_enabled": True,
        "unified_origin": os.getenv("LOOKIFY_UNIFIED_ORIGIN", "true").strip().lower() in {"1", "true", "yes"},
    })


@app.route('/api/config', methods=['GET'])
def public_runtime_config():
    unified = os.getenv("LOOKIFY_UNIFIED_ORIGIN", "true").strip().lower() in {"1", "true", "yes"}
    studio_url = os.getenv("LOOKIFY_STUDIO_URL", "/studio" if unified else "").strip()
    streamlit_port = int(os.getenv("STREAMLIT_PORT", "8501"))
    return jsonify({
        "unified_origin": unified,
        "studio_base_url": studio_url,
        "streamlit_port": streamlit_port,
        "pwa_enabled": True,
    })


@app.route('/js/lookify-config.js', methods=['GET'])
def public_runtime_config_js():
    unified = os.getenv("LOOKIFY_UNIFIED_ORIGIN", "true").strip().lower() in {"1", "true", "yes"}
    studio_url = os.getenv("LOOKIFY_STUDIO_URL", "/studio" if unified else "").strip()
    streamlit_port = int(os.getenv("STREAMLIT_PORT", "8501"))
    payload = json.dumps({
        "unifiedOrigin": unified,
        "studioBase": studio_url,
        "streamlitPort": streamlit_port,
        "pwaEnabled": True,
    })
    resp = make_response(f"window.LOOKIFY_CONFIG = Object.assign({payload}, window.LOOKIFY_CONFIG || {{}});\n")
    resp.headers["Content-Type"] = "application/javascript; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp

# --- USER APIs ---

@app.route('/api/signup', methods=['POST'])
def signup():
    try:
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        email = str(data.get('email', '')).strip().lower()
        password = str(data.get('password', ''))
        if not email or not password:
            return jsonify({"error": "Email and password are required"}), 400
        if not EMAIL_PATTERN.match(email):
            return jsonify({"error": "Please enter a valid email address"}), 400
        if len(password) < 6:
            return jsonify({"error": "Password must be at least 6 characters"}), 400
        if name and (len(name) < 2 or len(name) > 100):
            return jsonify({"error": "Full name must be between 2 and 100 characters"}), 400

        optional_updates, validation_err = validate_profile_updates(
            {k: data[k] for k in ("phone", "dob", "gender") if k in data},
            require_name=False,
        )
        if validation_err:
            return jsonify({"error": validation_err}), 400

        new_user = {
            "name": name,
            "email": email,
            "password": generate_password_hash(password),
            "phone": optional_updates.get("phone", ""),
            "dob": optional_updates.get("dob", ""),
            "gender": optional_updates.get("gender", ""),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "addresses": data.get("addresses", {"home": "", "work": "", "other": ""}),
            "wishlist": data.get("wishlist", []),
        }

        with db_lock:
            users = load_users_unlocked()

            if any(str(u.get('email', '')).strip().lower() == email for u in users):
                return jsonify({"error": "User already exists"}), 400

            users.append(new_user)
            save_users_unlocked(users)

        session.clear()
        session["user_email"] = email

        return jsonify({
            "success": True,
            "message": "Account created successfully",
            "user": sanitize_user(new_user),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/login', methods=['POST'])
def login():
    try:
        data = request.get_json(silent=True) or {}
        email = str(data.get('email', '')).strip().lower()
        password = str(data.get('password', ''))
        if not email or not password:
            return jsonify({"error": "Email and password are required"}), 400

        with db_lock:
            users = load_users_unlocked()

            matched_user = None
            migrated = False
            for idx, u in enumerate(users):
                if str(u.get('email', '')).strip().lower() != email:
                    continue
                stored_pw = str(u.get('password', ''))
                if is_password_hashed(stored_pw):
                    if check_password_hash(stored_pw, password):
                        matched_user = u
                elif hmac.compare_digest(stored_pw, password):
                    # Safe migration: upgrade legacy plaintext password to hash on login
                    users[idx]['password'] = generate_password_hash(password)
                    matched_user = users[idx]
                    migrated = True
                break

            if migrated:
                save_users_unlocked(users)

        if not matched_user:
            return jsonify({"error": "Invalid email or password"}), 401

        session.clear()
        session["user_email"] = email

        return jsonify({"success": True, "user": sanitize_user(matched_user)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({"success": True, "message": "Logged out successfully"})


@app.route('/api/session', methods=['GET'])
def get_session_status():
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"authenticated": False, "user": None})

    with db_lock:
        users = load_users_unlocked()
        _, user = find_user_by_email(users, auth_email)

    if not user:
        session.clear()
        return jsonify({"authenticated": False, "user": None})

    return jsonify({"authenticated": True, "user": sanitize_user(user)})


@app.route('/api/profile', methods=['GET', 'PUT', 'POST'])
def profile_endpoint():
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required", "authenticated": False}), 401

    if request.method == 'GET':
        with db_lock:
            users = load_users_unlocked()
            _, user = find_user_by_email(users, auth_email)
        if not user:
            session.clear()
            return jsonify({"error": "User not found", "authenticated": False}), 401
        return jsonify({"success": True, "authenticated": True, "user": sanitize_user(user)})

    try:
        data = request.get_json(silent=True) or {}
        requested_email = str(data.get("email", "") or "").strip().lower()
        if requested_email and requested_email != auth_email:
            return jsonify({"error": "Unauthorized: cannot modify another user's profile"}), 403

        safe_updates, validation_err = validate_profile_updates(data, require_name=True)
        if validation_err:
            return jsonify({"error": validation_err}), 400

        with db_lock:
            users = load_users_unlocked()
            idx, found_user = find_user_by_email(users, auth_email)
            if found_user is None:
                session.clear()
                return jsonify({"error": "User not found"}), 404

            users[idx].update(safe_updates)
            found_user = users[idx]
            save_users_unlocked(users)

        return jsonify({
            "success": True,
            "message": "Profile updated successfully",
            "user": sanitize_user(found_user),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/update_user', methods=['POST'])
def update_user():
    try:
        auth_email = get_authenticated_email()
        if not auth_email:
            return jsonify({"error": "Authentication required"}), 401

        data = request.get_json(silent=True) or {}
        requested_email = str(data.get('email', '') or '').strip().lower()
        if requested_email and requested_email != auth_email:
            return jsonify({"error": "Unauthorized: cannot modify another user's profile"}), 403

        profile_updates, validation_err = validate_profile_updates(data, require_name=False)
        if validation_err:
            return jsonify({"error": validation_err}), 400

        safe_updates = dict(profile_updates)
        if "wishlist" in data and isinstance(data["wishlist"], list):
            safe_updates["wishlist"] = data["wishlist"]

        with db_lock:
            users = load_users_unlocked()
            idx, found_user = find_user_by_email(users, auth_email)
            if found_user is None:
                session.clear()
                return jsonify({"error": "User not found"}), 404

            # Preserve structured address_book; only accept legacy addresses if address_book is absent
            if "addresses" in data and isinstance(data["addresses"], dict) and not found_user.get("address_book"):
                safe_updates["addresses"] = data["addresses"]

            users[idx].update(safe_updates)
            found_user = users[idx]
            save_users_unlocked(users)

        return jsonify({
            "success": True,
            "message": "Profile updated",
            "user": sanitize_user(found_user),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/chat', methods=['POST'])
def ai_stylist_chat():
    """Server-side proxy for Gemini AI Fashion Stylist (keeps API key out of browser)."""
    data = request.get_json(silent=True) or {}
    user_message = str(data.get("message", "")).strip()
    if not user_message:
        return jsonify({"error": "Message is required"}), 400

    if not GEMINI_API_KEY or GEMINI_API_KEY.startswith("your_"):
        return jsonify({
            "error": (
                "AI Stylist is not configured yet. Please set GEMINI_API_KEY in your .env file "
                "(see .env.example) and restart the Flask server."
            )
        }), 503

    system_prompt = data.get("system_prompt") or (
        "You are Lookify, a high-end AI fashion consultant.\n"
        "Your Style: Minimalist, chic, confident, and trend-aware.\n"
        "Goal: Provide sophisticated, DETAILED, and COMPLETE outfit advice.\n"
        "IMPORTANT: Ensure you finish your entire thought. Do not stop mid-sentence.\n"
        "Tone: Professional yet conversational, like a luxury personal shopper.\n"
        "Formatting: Use bullet points for lists. Be thorough."
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    payload = {
        "contents": [{
            "parts": [{
                "text": f"{system_prompt}\n\nUser Question: {user_message}\n\nProvide a full and complete answer:"
            }]
        }],
        "generationConfig": {
            "temperature": 0.7,
            "maxOutputTokens": 4096,
        },
    }

    try:
        resp = requests.post(
            url,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": GEMINI_API_KEY,
            },
            json=payload,
            timeout=30,
        )
        resp_data = resp.json()
        if not resp.ok:
            err_msg = resp_data.get("error", {}).get("message", f"Gemini API returned HTTP {resp.status_code}")
            return jsonify({"error": err_msg}), 502

        candidates = resp_data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        reply_text = parts[0].get("text") if parts else None
        if not reply_text:
            return jsonify({"error": "No response text returned by Gemini."}), 502

        return jsonify({"success": True, "reply": reply_text})
    except requests.RequestException as e:
        return jsonify({"error": f"Failed to reach Gemini API: {e}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# --- ROUTES ---

BLOCKED_STATIC_EXTENSIONS = {".py", ".pyc", ".pyo", ".json", ".env", ".sql", ".pkl", ".log", ".bat"}


@app.route('/')
def home():
    return send_from_directory(BASE_DIR, 'index.html')


@app.route('/manifest.webmanifest')
@app.route('/manifest.json')
def serve_manifest():
    resp = make_response(send_from_directory(BASE_DIR, 'manifest.webmanifest'))
    resp.headers["Content-Type"] = "application/manifest+json; charset=utf-8"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route('/sw.js')
def serve_service_worker():
    resp = make_response(send_from_directory(BASE_DIR, 'sw.js'))
    resp.headers["Content-Type"] = "application/javascript; charset=utf-8"
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@app.route('/favicon.ico')
def serve_favicon():
    icons_dir = os.path.join(BASE_DIR, 'assets', 'icons')
    return send_from_directory(icons_dir, 'favicon.ico', mimetype='image/x-icon')


@app.route('/offline.html')
def serve_offline_page():
    return send_from_directory(BASE_DIR, 'offline.html')


@app.route('/<path:path>')
def serve_static(path):
    normalized = path.replace("\\", "/").lstrip("/")
    parts = [p for p in normalized.split("/") if p]
    if parts and parts[0].lower() == "api":
        return jsonify({"error": "API endpoint not found", "code": "endpoint_not_found"}), 404
    if (
        not parts
        or ".." in parts
        or parts[0].lower() in {"database", "__pycache__"}
        or any(p.startswith(".") for p in parts)
    ):
        abort(403)

    _, ext = os.path.splitext(parts[-1].lower())
    if ext in BLOCKED_STATIC_EXTENSIONS:
        abort(403)

    return send_from_directory(BASE_DIR, normalized)


# Serve dataset images from parent directory
@app.route('/fashion-dataset/<path:filename>')
def serve_images(filename):
    folder = os.path.join(PROJECT_ROOT, 'fashion-dataset')
    if not os.path.isdir(folder):
        # Fallback if images were placed directly in project root 'images/'
        alt_folder = os.path.join(PROJECT_ROOT, 'images')
        if filename.startswith('images/') and os.path.isdir(alt_folder):
            return send_from_directory(alt_folder, filename[len('images/'):])
        abort(404)
    return send_from_directory(folder, filename)


@app.route('/checkout')
def checkout_page():
    if os.path.exists(os.path.join(BASE_DIR, 'checkout.html')):
        return send_from_directory(BASE_DIR, 'checkout.html')
    return redirect('/payment.html')


@app.route('/checkout/address')
def legacy_address_redirect():
    return redirect('/payment.html')


@app.route('/web_login/checkout.html')
def legacy_checkout_redirect():
    return redirect('/payment.html')


@app.route('/payment.html')
@app.route('/web_login/payment.html')
def payment_page():
    return send_from_directory(BASE_DIR, 'payment.html')


@app.route('/track')
@app.route('/track.html')
def track_page():
    return send_from_directory(BASE_DIR, 'track.html')


# --- ADDRESS BOOK APIs (Authenticated & User-Scoped) ---

@app.route('/api/addresses', methods=['GET', 'POST'])
def addresses_collection():
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    if request.method == 'GET':
        with db_lock:
            users = load_users_unlocked()
            _, user = find_user_by_email(users, auth_email)
        if not user:
            session.clear()
            return jsonify({"error": "User not found"}), 401
        return jsonify({"success": True, "addresses": orders_service.get_user_address_book(user)})

    data = request.get_json(silent=True) or {}
    with db_lock:
        users = load_users_unlocked()
        idx, user = find_user_by_email(users, auth_email)
        if user is None:
            session.clear()
            return jsonify({"error": "User not found"}), 404
        record, book, err = orders_service.add_user_address(user, data)
        if err:
            return jsonify({"error": err}), 400
        users[idx] = user
        save_users_unlocked(users)
    return jsonify({"success": True, "address": record, "addresses": book}), 201


@app.route('/api/addresses/<address_id>', methods=['PUT', 'DELETE'])
def address_item(address_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    if request.method == 'PUT':
        data = request.get_json(silent=True) or {}
        with db_lock:
            users = load_users_unlocked()
            idx, user = find_user_by_email(users, auth_email)
            if user is None:
                return jsonify({"error": "User not found"}), 404
            record, book, err = orders_service.update_user_address(user, address_id, data)
            if err:
                status_code = 404 if err == "Address not found." else 400
                return jsonify({"error": err}), status_code
            users[idx] = user
            save_users_unlocked(users)
        return jsonify({"success": True, "address": record, "addresses": book})

    with db_lock:
        users = load_users_unlocked()
        idx, user = find_user_by_email(users, auth_email)
        if user is None:
            return jsonify({"error": "User not found"}), 404
        book, err = orders_service.delete_user_address(user, address_id)
        if err:
            return jsonify({"error": err}), 404
        users[idx] = user
        save_users_unlocked(users)
    return jsonify({"success": True, "addresses": book})


@app.route('/api/addresses/<address_id>/default', methods=['POST'])
def set_default_address(address_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    with db_lock:
        users = load_users_unlocked()
        idx, user = find_user_by_email(users, auth_email)
        if user is None:
            return jsonify({"error": "User not found"}), 404
        book, err = orders_service.set_default_user_address(user, address_id)
        if err:
            return jsonify({"error": err}), 404
        users[idx] = user
        save_users_unlocked(users)
    return jsonify({"success": True, "addresses": book})


# --- DELIVERY SERVICEABILITY API (Simulated Demo Rules) ---

def _resolve_delivery_pincode(explicit_pincode=None):
    pin = str(explicit_pincode or "").strip()
    if not pin:
        pin = str(request.args.get("pincode") or request.headers.get("X-Lookify-Pincode") or "").strip()
    if not pin:
        pin = str(session.get("delivery_pincode") or "").strip()
    return pin


@app.route('/api/delivery/check', methods=['GET', 'POST'])
def check_delivery():
    data = request.get_json(silent=True) or {} if request.method == 'POST' else {}
    pincode = str(data.get("pincode") or request.args.get("pincode") or "").strip()
    subtotal = data.get("subtotal") if "subtotal" in data else request.args.get("subtotal", 0)
    result = orders_service.check_delivery_serviceability(pincode, subtotal=subtotal)
    if result.get("valid") and result.get("serviceable"):
        session["delivery_pincode"] = result["pincode"]
    return jsonify(result), (200 if result.get("valid") else 400)


# --- CHECKOUT SESSION & ORDER APIs ---

def _selectively_remove_purchased_from_cart(cart_items, purchased_items):
    remaining_to_deduct = {}
    for it in purchased_items:
        key = (catalog_service.normalize_product_id(it.get("id")), str(it.get("size") or "").strip())
        remaining_to_deduct[key] = remaining_to_deduct.get(key, 0) + int(it.get("qty", 1) or 1)

    updated_cart = []
    for ex in cart_items:
        key = (catalog_service.normalize_product_id(ex.get("id")), str(ex.get("size") or "").strip())
        deduct = remaining_to_deduct.get(key, 0)
        if deduct > 0:
            ex_qty = int(ex.get("qty", 1) or 1)
            if ex_qty > deduct:
                ex_copy = dict(ex)
                ex_copy["qty"] = ex_qty - deduct
                updated_cart.append(ex_copy)
                remaining_to_deduct[key] = 0
            else:
                remaining_to_deduct[key] = deduct - ex_qty
        else:
            updated_cart.append(ex)
    return updated_cart


@app.route('/api/init_checkout', methods=['POST'])
def init_checkout():
    try:
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode") or "cart").strip().lower()
        if mode not in {"cart", "buy_now"}:
            mode = "cart"

        raw_items = data.get("items") if isinstance(data.get("items"), list) else data.get("cart")
        source_cart_key = str(data.get("cart_id") or "").strip()
        if raw_items is None and source_cart_key:
            with db_lock:
                carts = _load_carts_unlocked()
                raw_items = _dedupe_cart_items(carts.get(source_cart_key, []))

        resolved_items, err = orders_service.validate_and_resolve_items(raw_items or [])
        if err:
            return jsonify({"error": err}), 400

        pincode = _resolve_delivery_pincode(data.get("pincode"))
        if pincode and orders_service.PINCODE_REGEX.match(pincode):
            session["delivery_pincode"] = pincode

        token = str(uuid.uuid4())
        idempotency_key = str(uuid.uuid4())
        session_record = {
            "token": token,
            "idempotency_key": idempotency_key,
            "mode": mode,
            "source_cart_key": source_cart_key,
            "items": resolved_items,
            "pincode": pincode,
            "used": False,
            "order_id": None,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

        with db_lock:
            sessions = orders_service.load_checkout_sessions_unlocked()
            sessions[token] = session_record
            orders_service.save_checkout_sessions_unlocked(sessions)

        quote = orders_service.calculate_order_pricing(resolved_items, pincode=pincode)
        return jsonify({
            "success": True,
            "token": token,
            "idempotency_key": idempotency_key,
            "mode": mode,
            "items": resolved_items,
            "pricing": quote["pricing"],
            "delivery": quote["delivery"],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/get_cart/<token>', methods=['GET'])
def get_cart(token):
    with db_lock:
        sessions = orders_service.load_checkout_sessions_unlocked()
        sess = sessions.get(token)

    if not sess:
        return jsonify({"error": "Checkout session expired or invalid"}), 404

    if request.args.get("meta") in {"1", "true", "yes"}:
        pincode = _resolve_delivery_pincode(request.args.get("pincode") or sess.get("pincode"))
        quote = orders_service.calculate_order_pricing(
            sess.get("items") or [],
            pincode=pincode,
            coupon_code=request.args.get("coupon_code"),
        )
        return jsonify({
            "success": True,
            "token": token,
            "idempotency_key": sess.get("idempotency_key", ""),
            "mode": sess.get("mode", "cart"),
            "used": bool(sess.get("used", False)),
            "order_id": sess.get("order_id"),
            "pincode": pincode,
            "items": sess.get("items") or [],
            "pricing": quote["pricing"],
            "delivery": quote["delivery"],
        })

    return jsonify(sess.get("items") or [])


@app.route('/api/checkout/quote', methods=['POST'])
def checkout_quote():
    data = request.get_json(silent=True) or {}
    token = str(data.get("token") or "").strip()
    raw_items = data.get("items")
    pincode = _resolve_delivery_pincode(data.get("pincode"))
    coupon_code = data.get("coupon_code")

    sess = None
    if token:
        with db_lock:
            sessions = orders_service.load_checkout_sessions_unlocked()
            sess = sessions.get(token)
        if not sess:
            return jsonify({"error": "Checkout session expired or invalid"}), 404
        if raw_items is None:
            raw_items = sess.get("items")

    resolved_items, err = orders_service.validate_and_resolve_items(raw_items or [])
    if err:
        return jsonify({"error": err}), 400

    if token and sess and not sess.get("used"):
        with db_lock:
            sessions = orders_service.load_checkout_sessions_unlocked()
            if token in sessions and not sessions[token].get("used"):
                sessions[token]["items"] = resolved_items
                if pincode:
                    sessions[token]["pincode"] = pincode
                orders_service.save_checkout_sessions_unlocked(sessions)

    if pincode and orders_service.PINCODE_REGEX.match(pincode):
        session["delivery_pincode"] = pincode

    quote = orders_service.calculate_order_pricing(resolved_items, pincode=pincode, coupon_code=coupon_code)
    return jsonify({
        "success": True,
        "items": resolved_items,
        "pricing": quote["pricing"],
        "delivery": quote["delivery"],
        "coupon_applied": quote["pricing"].get("coupon_applied"),
        "coupon_error": quote["pricing"].get("coupon_error"),
    })


@app.route('/api/checkout', methods=['POST'])
def checkout():
    try:
        auth_email = get_authenticated_email()
        if not auth_email:
            return jsonify({"error": "Please sign in to place an order."}), 401

        data = request.get_json(silent=True) or {}
        checkout_token = str(data.get("checkout_token") or data.get("token") or "").strip()
        idempotency_key = str(data.get("idempotency_key") or "").strip()
        coupon_code = str(data.get("coupon_code") or "").strip()

        # Payment method validation (accepts payment_type or legacy payment_method)
        raw_pay_type = str(data.get("payment_type") or data.get("payment_method") or "").strip().lower()
        payment_detail = str(data.get("payment_detail") or data.get("upi_id") or "").strip()
        if raw_pay_type in {"upi_qr", "qr"} or (raw_pay_type == "upi" and not payment_detail):
            payment_type = "upi_qr"
        elif raw_pay_type in {"upi_id", "upi"} or raw_pay_type.startswith("upi ("):
            payment_type = "upi_id"
            if not payment_detail and "(" in raw_pay_type and ")" in raw_pay_type:
                payment_detail = raw_pay_type.split("(", 1)[1].rsplit(")", 1)[0].strip()
        elif raw_pay_type in {"cod", "cash on delivery"}:
            payment_type = "cod"
        else:
            return jsonify({"error": "Please select a valid payment method (UPI QR, UPI ID, or Cash on Delivery)."}), 400

        if payment_type == "upi_id" and not orders_service.UPI_ID_REGEX.match(payment_detail):
            return jsonify({"error": "Please enter a valid UPI ID (e.g. name@upi)."}), 400

        with db_lock:
            users = load_users_unlocked()
            _, user = find_user_by_email(users, auth_email)
            if not user:
                session.clear()
                return jsonify({"error": "Authenticated user not found."}), 401

            orders = load_orders_unlocked()
            sessions = orders_service.load_checkout_sessions_unlocked()
            sess = sessions.get(checkout_token) if checkout_token else None

            # Duplicate order prevention (idempotency via token or idempotency_key)
            existing_dup = None
            if sess and sess.get("used") and sess.get("order_id"):
                _, existing_dup = find_order_by_id(orders, sess.get("order_id"))
            if not existing_dup and idempotency_key:
                for o in orders:
                    if str(o.get("email", "")).strip().lower() == auth_email and o.get("idempotency_key") == idempotency_key:
                        existing_dup = o
                        break
            if existing_dup:
                return jsonify({
                    "success": False,
                    "duplicate": True,
                    "error": "Order already placed for this checkout session.",
                    "order_id": existing_dup["order_id"],
                    "order": orders_service.normalize_order_for_response(existing_dup),
                }), 409

            # Resolve items strictly from central catalog
            raw_items = data.get("items")
            if (not raw_items) and sess:
                raw_items = sess.get("items")
            resolved_items, item_err = orders_service.validate_and_resolve_items(raw_items or [])
            if item_err:
                return jsonify({"error": item_err}), 400

            # Resolve and validate delivery address strictly for this user
            address_id = str(data.get("address_id") or "").strip()
            selected_addr = None
            if address_id:
                user_book = orders_service.get_user_address_book(user)
                selected_addr = next((a for a in user_book if a.get("id") == address_id), None)
                if not selected_addr:
                    return jsonify({"error": "Selected delivery address was not found in your address book."}), 404
                validated_addr, addr_err = orders_service.validate_address_payload(selected_addr)
                if addr_err:
                    return jsonify({"error": f"Saved address is incomplete: {addr_err} Please edit it before ordering."}), 400
                selected_addr = {**selected_addr, **validated_addr}
            else:
                raw_addr = data.get("address")
                validated_addr, addr_err = orders_service.validate_address_payload(raw_addr)
                if addr_err:
                    return jsonify({"error": addr_err}), 400
                selected_addr = validated_addr

            # Delivery serviceability check
            serviceability = orders_service.check_delivery_serviceability(
                selected_addr["pincode"],
                subtotal=sum(i["line_total"] for i in resolved_items),
            )
            if not serviceability.get("valid") or not serviceability.get("serviceable"):
                return jsonify({
                    "error": serviceability.get("message") or serviceability.get("error") or "Delivery is not available for this PIN code."
                }), 400

            # Canonical backend pricing (never trusts client totals)
            quote = orders_service.calculate_order_pricing(
                resolved_items,
                pincode=selected_addr["pincode"],
                coupon_code=coupon_code,
            )
            pricing = quote["pricing"]
            delivery = quote["delivery"]
            if coupon_code and pricing.get("coupon_error"):
                return jsonify({"error": pricing["coupon_error"]}), 400

            if payment_type == "cod" and not delivery.get("cod_available"):
                return jsonify({
                    "error": delivery.get("cod_reason") or "Cash on Delivery is unavailable for this order."
                }), 400

            # Simulated demo payment failure handling (does NOT persist order or consume token)
            if data.get("simulate_failure") is True or (payment_type == "upi_id" and payment_detail.lower().startswith("fail@")):
                return jsonify({
                    "success": False,
                    "payment_status": "Failed (Simulated)",
                    "error": "Simulated demo payment declined. No order was placed—please retry or choose another payment method.",
                }), 402

            mode = str((sess or {}).get("mode") or data.get("mode") or "cart").strip().lower()
            order = orders_service.create_order_record(
                user=user,
                resolved_items=resolved_items,
                pricing=pricing,
                delivery=delivery,
                address=selected_addr,
                payment_type=payment_type,
                payment_detail=payment_detail,
                checkout_token=checkout_token,
                idempotency_key=idempotency_key,
                mode=mode,
            )

            # Persist order atomically BEFORE returning confirmation
            orders.append(order)
            save_orders_unlocked(orders)

            # Mark checkout session used
            if checkout_token:
                if sess is None:
                    sessions[checkout_token] = {
                        "token": checkout_token,
                        "idempotency_key": idempotency_key,
                        "mode": mode,
                        "items": resolved_items,
                        "used": True,
                        "order_id": order["order_id"],
                        "created_at": datetime.now().isoformat(timespec="seconds"),
                    }
                else:
                    sessions[checkout_token]["used"] = True
                    sessions[checkout_token]["order_id"] = order["order_id"]
                orders_service.save_checkout_sessions_unlocked(sessions)

            # Selective cart clearing: preserve cart for Buy Now; remove only purchased items for Cart checkout
            if mode != "buy_now":
                carts = _load_carts_unlocked()
                candidate_keys = {
                    f"user:{auth_email}",
                    str(data.get("cart_id") or "").strip(),
                    str(request.cookies.get("lookify_cart_id") or "").strip(),
                    str((sess or {}).get("source_cart_key") or "").strip(),
                }
                changed_carts = False
                for ckey in candidate_keys:
                    if ckey and ckey in carts and isinstance(carts[ckey], list):
                        carts[ckey] = _selectively_remove_purchased_from_cart(carts[ckey], resolved_items)
                        changed_carts = True
                if changed_carts:
                    _save_carts_unlocked(carts)

            session["delivery_pincode"] = selected_addr["pincode"]

        # Asynchronous email invoice only when explicitly configured; failures never fail checkout
        if ENABLE_EMAIL_SENDING and SENDER_EMAIL and SENDER_PASSWORD:
            threading.Thread(target=send_invoice_email, args=(auth_email, order), daemon=True).start()

        normalized_order = orders_service.normalize_order_for_response(order)
        return jsonify({
            "success": True,
            "order_id": order["order_id"],
            "invoice_number": order["invoice_number"],
            "order": normalized_order,
        }), 201

    except Exception as e:
        print(f"Checkout Error: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/orders', methods=['GET'])
def get_orders():
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    requested_email = str(request.args.get('email', '') or '').strip().lower()
    if requested_email and requested_email != auth_email:
        return jsonify({"error": "Unauthorized: cannot view another user's orders"}), 403

    with db_lock:
        orders = load_orders_unlocked()

    user_orders = [
        orders_service.normalize_order_for_response(o)
        for o in orders
        if str(o.get('email', '')).strip().lower() == auth_email
    ]
    return jsonify(user_orders)


@app.route('/api/orders/<order_id>', methods=['GET'])
def get_order_detail(order_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    with db_lock:
        orders = load_orders_unlocked()
        _, order = find_order_by_id(orders, order_id)

    if not order:
        return jsonify({"error": "Order not found"}), 404
    if str(order.get("email", "")).strip().lower() != auth_email:
        return jsonify({"error": "Unauthorized: you cannot access another user's order"}), 403

    return jsonify({"success": True, "order": orders_service.normalize_order_for_response(order)})


@app.route('/api/orders/<order_id>/invoice', methods=['GET'])
def download_order_invoice(order_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    with db_lock:
        orders = load_orders_unlocked()
        _, order = find_order_by_id(orders, order_id)

    if not order:
        return jsonify({"error": "Order not found"}), 404
    if str(order.get("email", "")).strip().lower() != auth_email:
        return jsonify({"error": "Unauthorized: you cannot download another user's invoice"}), 403

    pdf_buffer = orders_service.generate_invoice_pdf(order)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(order["order_id"]))
    return send_file(
        pdf_buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Lookify_Invoice_{safe_id}.pdf",
    )


@app.route('/api/orders/<order_id>/cancel', methods=['POST'])
def cancel_order_endpoint(order_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    data = request.get_json(silent=True) or {}
    reason = data.get("reason", "")
    note = data.get("note", "")

    with db_lock:
        orders = load_orders_unlocked()
        idx, order = find_order_by_id(orders, order_id)
        if not order:
            return jsonify({"error": "Order not found"}), 404
        if str(order.get("email", "")).strip().lower() != auth_email:
            return jsonify({"error": "Unauthorized: cannot modify another user's order"}), 403

        updated, err = orders_service.cancel_order(order, reason=reason, note=note)
        if err:
            return jsonify({"error": err}), 400
        orders[idx] = updated
        save_orders_unlocked(orders)

    return jsonify({
        "success": True,
        "message": "Order cancelled successfully.",
        "order": orders_service.normalize_order_for_response(updated),
    })


@app.route('/api/orders/<order_id>/return', methods=['POST'])
def return_order_item_endpoint(order_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    data = request.get_json(silent=True) or {}
    item_id = data.get("item_id", "")
    item_size = data.get("item_size", "")
    reason = data.get("reason", "")
    note = data.get("note", "")

    with db_lock:
        orders = load_orders_unlocked()
        idx, order = find_order_by_id(orders, order_id)
        if not order:
            return jsonify({"error": "Order not found"}), 404
        if str(order.get("email", "")).strip().lower() != auth_email:
            return jsonify({"error": "Unauthorized: cannot modify another user's order"}), 403

        req_rec, err = orders_service.create_return_request(order, item_id, item_size, reason, note=note)
        if err:
            return jsonify({"error": err}), 400
        orders[idx] = order
        save_orders_unlocked(orders)

    return jsonify({
        "success": True,
        "message": "Return request submitted (Demo Mode).",
        "return_request": req_rec,
        "order": orders_service.normalize_order_for_response(order),
    })


@app.route('/api/orders/<order_id>/exchange', methods=['POST'])
def exchange_order_item_endpoint(order_id):
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    data = request.get_json(silent=True) or {}
    item_id = data.get("item_id", "")
    item_size = data.get("item_size", "")
    new_size = data.get("new_size", "")
    reason = data.get("reason", "")
    note = data.get("note", "")

    with db_lock:
        orders = load_orders_unlocked()
        idx, order = find_order_by_id(orders, order_id)
        if not order:
            return jsonify({"error": "Order not found"}), 404
        if str(order.get("email", "")).strip().lower() != auth_email:
            return jsonify({"error": "Unauthorized: cannot modify another user's order"}), 403

        req_rec, err = orders_service.create_exchange_request(order, item_id, item_size, new_size, reason, note=note)
        if err:
            return jsonify({"error": err}), 400
        orders[idx] = order
        save_orders_unlocked(orders)

    return jsonify({
        "success": True,
        "message": "Exchange request submitted (Demo Mode).",
        "exchange_request": req_rec,
        "order": orders_service.normalize_order_for_response(order),
    })


@app.route('/api/after-sales', methods=['GET'])
def get_after_sales_summary():
    auth_email = get_authenticated_email()
    if not auth_email:
        return jsonify({"error": "Authentication required"}), 401

    with db_lock:
        orders = load_orders_unlocked()

    records = []
    eligible_orders = []
    for raw in reversed(orders):
        if str(raw.get("email", "")).strip().lower() != auth_email:
            continue
        norm = orders_service.normalize_order_for_response(raw)
        if norm.get("cancellation"):
            can = norm["cancellation"]
            records.append({
                "type": "Cancellation",
                "request_id": can.get("cancellation_id", norm["order_id"]),
                "order_id": norm["order_id"],
                "item_name": ", ".join([it.get("name", "Item") for it in norm["items"]]),
                "reason": can.get("reason", ""),
                "status": "Cancelled",
                "refund_status": (norm.get("refund") or {}).get("status", ""),
                "refund_amount": (norm.get("refund") or {}).get("amount", 0),
                "timestamp": can.get("cancelled_at", norm.get("date", "")),
            })
        for ret in norm.get("return_requests") or []:
            records.append({
                "type": "Return",
                "request_id": ret.get("request_id"),
                "order_id": norm["order_id"],
                "item_name": ret.get("item_name"),
                "item_size": ret.get("item_size"),
                "reason": ret.get("reason"),
                "status": ret.get("status"),
                "refund_status": ret.get("simulated_refund_status"),
                "refund_amount": ret.get("refund_amount", 0),
                "timestamp": ret.get("requested_at"),
            })
        for exc in norm.get("exchange_requests") or []:
            records.append({
                "type": "Exchange",
                "request_id": exc.get("request_id"),
                "order_id": norm["order_id"],
                "item_name": exc.get("item_name"),
                "item_size": exc.get("item_size"),
                "new_size": exc.get("new_size"),
                "reason": exc.get("reason"),
                "status": exc.get("status"),
                "refund_status": "No refund required (Size Exchange)",
                "refund_amount": 0,
                "timestamp": exc.get("requested_at"),
            })
        if norm.get("can_return") or norm.get("can_exchange"):
            eligible_orders.append(norm)

    return jsonify({
        "success": True,
        "records": records,
        "eligible_orders": eligible_orders,
        "policy": {
            "return_window_days": orders_service.RETURN_WINDOW_DAYS,
            "non_returnable_categories": sorted(list(orders_service.NON_RETURNABLE_CATEGORIES)),
            "cancellation_reasons": orders_service.CANCELLATION_REASONS,
            "return_reasons": orders_service.RETURN_REASONS,
            "exchange_reasons": orders_service.EXCHANGE_REASONS,
        },
    })


@app.route('/api/dev/orders/<order_id>/advance', methods=['POST'])
def dev_advance_order_stage(order_id):
    # Strictly restrict to loopback + valid local dev key
    remote = str(request.remote_addr or "")
    forwarded = str(request.headers.get("X-Forwarded-For", "") or "").strip()
    if remote not in {"127.0.0.1", "::1", "::ffff:127.0.0.1"} or forwarded:
        return jsonify({"error": "Forbidden: local loopback access only"}), 403

    data = request.get_json(silent=True) or {}
    provided_key = str(request.headers.get("X-Lookify-Dev-Key") or data.get("dev_key") or "").strip()
    expected_key = orders_service.get_local_dev_sim_key()
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        return jsonify({"error": "Forbidden: invalid local developer simulation key"}), 403

    target_stage = data.get("target_stage")
    with db_lock:
        orders = load_orders_unlocked()
        idx, order = find_order_by_id(orders, order_id)
        if not order:
            return jsonify({"error": "Order not found"}), 404
        updated, err = orders_service.advance_order_stage(order, target_stage=target_stage)
        if err:
            return jsonify({"error": err}), 400
        orders[idx] = updated
        save_orders_unlocked(orders)

    return jsonify({
        "success": True,
        "message": f"Simulated stage advanced to {updated['tracking_stage']}",
        "order": orders_service.normalize_order_for_response(updated),
    })




# --- UNIFIED CART STORAGE & API (Shared across Flask & Streamlit) ---

def _load_carts_unlocked():
    verify_db()
    try:
        with open(CARTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_carts_unlocked(carts):
    orders_service.atomic_write_json(CARTS_FILE, carts)


def _resolve_cart_key(explicit_cart_id=None):
    if explicit_cart_id and str(explicit_cart_id).strip():
        return str(explicit_cart_id).strip()
    auth_email = get_authenticated_email()
    if auth_email:
        return f"user:{auth_email}"
    cookie_id = request.cookies.get("lookify_cart_id", "").strip()
    if cookie_id:
        return cookie_id
    if session.get("cart_id"):
        return str(session["cart_id"])
    new_id = f"guest:{uuid.uuid4().hex[:16]}"
    session["cart_id"] = new_id
    return new_id


def _normalize_cart_item(raw):
    pid = catalog_service.normalize_product_id(raw.get("id") or raw.get("product_id") or "")
    catalog_item = catalog_service.get_product_by_id(pid) if pid else None
    if not catalog_item and raw.get("image"):
        catalog_item = catalog_service.get_product_by_image_path(raw.get("image"))

    if catalog_item:
        pid = catalog_item["id"]
        name = catalog_item["name"]
        price = int(catalog_item["price"])
        original_price = int(catalog_item.get("original_price", price))
        image = catalog_item["image"]
        category = catalog_item["articleType"]
        tryon_supported = bool(catalog_item.get("tryon_supported", False))
        default_size = catalog_item.get("default_size", "M")
    else:
        name = str(raw.get("name") or raw.get("productDisplayName") or "Lookify Item").strip()
        pid = pid or re.sub(r"[^a-zA-Z0-9_-]", "_", name.lower())[:32]
        price = int(round(float(raw.get("price") or 0)))
        original_price = int(round(float(raw.get("original_price") or price)))
        image = str(raw.get("image") or raw.get("img") or "/hoodie.jpg").strip()
        category = str(raw.get("category") or raw.get("articleType") or "Fashion").strip()
        tryon_supported = bool(raw.get("tryon_supported", True))
        default_size = "M"

    size = str(raw.get("size") or default_size).strip()
    try:
        qty = int(raw.get("qty", 1))
    except (ValueError, TypeError):
        qty = 1
    qty = max(1, min(qty, 20))

    return {
        "id": pid,
        "name": name,
        "price": price,
        "original_price": original_price,
        "size": size,
        "qty": qty,
        "image": image,
        "img": image,
        "category": category,
        "tryon_supported": tryon_supported,
    }


def _dedupe_cart_items(items):
    merged = {}
    order = []
    for raw in items:
        item = _normalize_cart_item(raw)
        key = (item["id"], item["size"])
        if key in merged:
            merged[key]["qty"] = min(20, merged[key]["qty"] + item["qty"])
        else:
            merged[key] = item
            order.append(key)
    return [merged[k] for k in order]


def _cart_payload(cart_key, items, pincode=None):
    pin = _resolve_delivery_pincode(pincode)
    quote = orders_service.calculate_order_pricing(items, pincode=pin)
    p = quote["pricing"]
    delivery = quote["delivery"]
    return {
        "success": True,
        "cart_id": cart_key,
        "items": items,
        "item_count": p["item_count"],
        "subtotal": p["selling_subtotal"],
        "mrp_total": p["mrp_total"],
        "product_discount": p["product_discount"],
        "shipping": p["shipping_charge"],
        "tax": p["tax_amount"],
        "tax_rate_percent": p["tax_rate_percent"],
        "total_savings": p["total_savings"],
        "total": p["final_total"],
        "free_delivery_threshold": p["free_delivery_threshold"],
        "pincode": delivery.get("pincode", ""),
        "delivery": delivery,
    }


def _cart_response(cart_key, items, pincode=None):
    resp = make_response(jsonify(_cart_payload(cart_key, items, pincode=pincode)))
    if not cart_key.startswith("user:"):
        resp.set_cookie("lookify_cart_id", cart_key, max_age=60 * 60 * 24 * 30, httponly=False, samesite="Lax")
    return resp


@app.route("/api/cart", methods=["GET"])
def get_unified_cart():
    explicit_id = request.args.get("cart_id") or request.headers.get("X-Lookify-Cart-Id")
    cart_key = _resolve_cart_key(explicit_id)
    with db_lock:
        carts = _load_carts_unlocked()
        items = _dedupe_cart_items(carts.get(cart_key, []))
    return _cart_response(cart_key, items)


@app.route("/api/cart/add", methods=["POST"])
def add_to_unified_cart():
    data = request.get_json(silent=True) or {}
    explicit_id = data.get("cart_id") or request.args.get("cart_id") or request.headers.get("X-Lookify-Cart-Id")
    cart_key = _resolve_cart_key(explicit_id)

    raw_items = data.get("items") if isinstance(data.get("items"), list) else [data]
    incoming = [_normalize_cart_item(r) for r in raw_items if isinstance(r, dict)]
    if not incoming:
        return jsonify({"error": "No valid product item provided"}), 400

    with db_lock:
        carts = _load_carts_unlocked()
        existing = _dedupe_cart_items(carts.get(cart_key, []))
        for item in incoming:
            found = False
            for ex in existing:
                if ex["id"] == item["id"] and ex["size"] == item["size"]:
                    ex["qty"] = min(20, ex["qty"] + item["qty"])
                    found = True
                    break
            if not found:
                existing.append(item)
        carts[cart_key] = existing
        _save_carts_unlocked(carts)

    return _cart_response(cart_key, existing, pincode=data.get("pincode"))


@app.route("/api/cart/update", methods=["PUT", "POST"])
def update_unified_cart():
    data = request.get_json(silent=True) or {}
    explicit_id = data.get("cart_id") or request.args.get("cart_id") or request.headers.get("X-Lookify-Cart-Id")
    cart_key = _resolve_cart_key(explicit_id)

    pid = catalog_service.normalize_product_id(data.get("id") or data.get("product_id") or "")
    canonical = catalog_service.get_product_by_id(pid)
    if canonical:
        pid = canonical["id"]
    size = str(data.get("size") or "M").strip()
    try:
        qty = int(data.get("qty", 1))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid quantity"}), 400

    with db_lock:
        carts = _load_carts_unlocked()
        existing = _dedupe_cart_items(carts.get(cart_key, []))
        updated = []
        for ex in existing:
            if ex["id"] == pid and ex["size"] == size:
                if qty > 0:
                    ex["qty"] = min(20, qty)
                    updated.append(ex)
            else:
                updated.append(ex)
        carts[cart_key] = updated
        _save_carts_unlocked(carts)

    return _cart_response(cart_key, updated, pincode=data.get("pincode"))

@app.route("/api/cart/remove", methods=["POST", "DELETE"])
def remove_from_unified_cart():
    data = request.get_json(silent=True) or {}
    explicit_id = data.get("cart_id") or request.args.get("cart_id") or request.headers.get("X-Lookify-Cart-Id")
    cart_key = _resolve_cart_key(explicit_id)

    pid = catalog_service.normalize_product_id(data.get("id") or data.get("product_id") or request.args.get("id") or "")
    canonical = catalog_service.get_product_by_id(pid)
    if canonical:
        pid = canonical["id"]
    size = str(data.get("size") or request.args.get("size") or "").strip()

    with db_lock:
        carts = _load_carts_unlocked()
        existing = _dedupe_cart_items(carts.get(cart_key, []))
        updated = [
            ex for ex in existing
            if not (ex["id"] == pid and (not size or ex["size"] == size))
        ]
        carts[cart_key] = updated
        _save_carts_unlocked(carts)

    return _cart_response(cart_key, updated)


@app.route("/api/cart/clear", methods=["POST"])
def clear_unified_cart():
    data = request.get_json(silent=True) or {}
    explicit_id = data.get("cart_id") or request.args.get("cart_id") or request.headers.get("X-Lookify-Cart-Id")
    cart_key = _resolve_cart_key(explicit_id)

    with db_lock:
        carts = _load_carts_unlocked()
        carts[cart_key] = []
        _save_carts_unlocked(carts)

    return _cart_response(cart_key, [])


# --- CATALOG, PRODUCT & INTELLIGENT SEARCH APIs ---

def _parse_optional_int(val):
    if val is None or str(val).strip() == "":
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


@app.route("/api/products", methods=["GET"])
def list_products():
    collection = request.args.get("collection")
    gender = request.args.get("gender")
    category = request.args.get("category")
    color = request.args.get("color")
    size = request.args.get("size")
    query = request.args.get("q", "")
    sort_by = request.args.get("sort", "relevance")
    min_price = _parse_optional_int(request.args.get("min_price"))
    max_price = _parse_optional_int(request.args.get("max_price"))
    page = max(1, _parse_optional_int(request.args.get("page")) or 1)
    limit = min(60, max(1, _parse_optional_int(request.args.get("limit")) or 24))

    payload = catalog_service.search_catalog(
        query=query,
        collection=collection,
        gender=gender,
        category=category,
        color=color,
        size=size,
        min_price=min_price,
        max_price=max_price,
        sort_by=sort_by,
        page=page,
        limit=limit,
    )
    payload["facets"] = catalog_service.get_filter_facets(collection=collection)
    return jsonify(payload)


@app.route("/api/products/<product_id>", methods=["GET"])
def get_product_detail(product_id):
    cat = catalog_service.get_catalog()
    if cat.get("total_count", 0) == 0:
        return jsonify({
            "error": "Product catalog is currently unavailable.",
            "code": "catalog_unavailable",
        }), 503
    product = catalog_service.get_product_by_id(product_id)
    if not product:
        return jsonify({
            "error": "Product not found",
            "code": "product_not_found",
            "product_id": product_id,
        }), 404
    similar = catalog_service.get_similar_products(product["id"], limit=4)
    complementary = catalog_service.get_complementary_suggestions(seed=product["id"], limit=4)
    return jsonify({
        "success": True,
        "product": product,
        "similar": similar,
        "complementary": complementary,
    })


@app.route("/api/products/<product_id>/similar", methods=["GET"])
def get_product_similar(product_id):
    limit = min(12, max(1, _parse_optional_int(request.args.get("limit")) or 4))
    return jsonify(catalog_service.get_similar_products(product_id, limit=limit))


@app.route("/api/search/suggestions", methods=["GET"])
def search_suggestions():
    prefix = request.args.get("q", "")
    return jsonify({"suggestions": catalog_service.get_query_suggestions(prefix)})


@app.route("/api/search", methods=["GET"])
def search_products():
    try:
        query = request.args.get("q", "").strip()
        gender = request.args.get("gender")
        collection = request.args.get("collection")
        category = request.args.get("category")
        color = request.args.get("color")
        size = request.args.get("size")
        sort_by = request.args.get("sort", "relevance")
        min_price = _parse_optional_int(request.args.get("min_price"))
        max_price = _parse_optional_int(request.args.get("max_price"))
        page = max(1, _parse_optional_int(request.args.get("page")) or 1)
        limit = min(60, max(1, _parse_optional_int(request.args.get("limit")) or 24))
        fmt = request.args.get("format", "object").lower()

        if catalog_service.get_catalog().get("total_count", 0) == 0:
            if fmt == "list":
                return jsonify([])
            return jsonify({
                "status": "catalog_unavailable",
                "results": [],
                "alternatives": [],
                "total": 0,
                "error": "Product catalog is currently unavailable.",
            }), 503

        if not query and not any([gender, collection, category, color, size, min_price, max_price]):
            if fmt == "list":
                return jsonify([])
            return jsonify({
                "status": "ok",
                "results": [],
                "total": 0,
                "page": page,
                "limit": limit,
                "exact_match": True,
                "alternatives": [],
                "notice": "",
                "suggestions": catalog_service.get_query_suggestions(""),
            })

        payload = catalog_service.search_catalog(
            query=query,
            collection=collection,
            gender=gender,
            category=category,
            color=color,
            size=size,
            min_price=min_price,
            max_price=max_price,
            sort_by=sort_by,
            page=page,
            limit=limit,
        )
        if fmt == "list":
            return jsonify(payload["results"] or payload["alternatives"])
        return jsonify(payload)
    except Exception as e:
        print(f"Search Error: {e}")
        return jsonify({"results": [], "alternatives": [], "total": 0, "error": str(e)}), 500


@app.route("/api/suggestions", methods=["GET"])
def get_suggestions():
    try:
        seed = request.args.get("seed", "")
        limit = min(8, max(1, _parse_optional_int(request.args.get("limit")) or 4))
        items = catalog_service.get_complementary_suggestions(seed=seed, limit=limit)
        formatted = []
        for p in items:
            formatted.append({
                "id": p["id"],
                "name": p["name"],
                "productDisplayName": p["name"],
                "price": p["price"],
                "original_price": p.get("original_price", p["price"]),
                "discount_percent": p.get("discount_percent", 0),
                "image": p["image"],
                "category": p["articleType"],
                "subCategory": p["subCategory"],
                "gender": p["gender"],
                "default_size": p.get("default_size", "M"),
                "tryon_supported": p.get("tryon_supported", False),
            })
        return jsonify(formatted)
    except Exception as e:
        print(f"Suggestion Error: {e}")
        return jsonify([])


# --- HELPERS ---

def generate_pdf_receipt(order):
    """Backward-compatible wrapper around Phase 03 PDF invoice generator."""
    return orders_service.generate_invoice_pdf(order)

def send_invoice_email(to_email, order):
    if not ENABLE_EMAIL_SENDING or not SENDER_EMAIL or not SENDER_PASSWORD:
        print("INFO: Email sending is disabled or credentials are not configured. Skipping email.")
        return

    subject = f"Lookify Order Receipt - {order['order_id']}"
    
    subject = f"Order Confirmation #{order['order_id']}"
    
    # HTML Email Body (Clean Light Theme)
    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <style>
            body {{ font-family: 'Helvetica', 'Arial', sans-serif; background-color: #f4f4f4; color: #333333; margin: 0; padding: 0; }}
            .container {{ max-width: 600px; margin: 20px auto; background-color: #ffffff; border: 1px solid #e0e0e0; box-shadow: 0 4px 10px rgba(0,0,0,0.05); }}
            .header {{ background-color: #000000; padding: 40px 20px; text-align: center; }}
            .logo {{ font-size: 32px; font-weight: 900; letter-spacing: 4px; color: #ffffff; text-decoration: none; }}
            .subtitle {{ color: #cccccc; font-size: 12px; letter-spacing: 2px; margin-top: 10px; text-transform: uppercase; }}
            .content {{ padding: 40px 30px; }}
            .greeting {{ font-size: 16px; margin-bottom: 20px; color: #000; font-weight: bold; }}
            .order-table {{ width: 100%; border-collapse: collapse; margin: 30px 0; }}
            .order-table th {{ text-align: left; padding: 12px; border-bottom: 2px solid #000; color: #000; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; }}
            .order-table td {{ padding: 15px 12px; border-bottom: 1px solid #eee; color: #333; vertical-align: middle; }}
            .item-name {{ font-weight: bold; font-size: 14px; display: block; }}
            .item-meta {{ font-size: 12px; color: #666; }}
            .total-row td {{ border-top: 2px solid #000; border-bottom: none; font-size: 18px; font-weight: bold; color: #000; padding-top: 20px; }}
            .footer {{ background-color: #f9f9f9; padding: 20px; text-align: center; font-size: 12px; color: #888; border-top: 1px solid #eee; }}
        </style>
    </head>
    <body style="background-color: #f4f4f4;">
        <div class="container">
            <!-- HEADER -->
            <div class="header">
                <div class="logo">LOOKIFY</div>
                <div class="subtitle">Premium Fashion Studio</div>
            </div>

            <!-- CONTENT -->
            <div class="content">
                <p class="greeting">Dear Customer,</p>
                <p style="color: #555; line-height: 1.6;">Thank you for your purchase. Your order <b>#{order['order_id']}</b> has been confirmed.</p>
                
                <table class="order-table">
                    <thead>
                        <tr>
                            <th>Item Details</th>
                            <th style="text-align: right;">Price</th>
                        </tr>
                    </thead>
                    <tbody>
                        {"".join([f'''
                        <tr>
                            <td>
                                <span class="item-name">{item["name"]}</span>
                                <span class="item-meta">Size: {item.get("size", "-")}</span>
                            </td>
                            <td style="text-align: right;">Rs. {item["price"]}</td>
                        </tr>
                        ''' for item in order['items']])}
                        <tr class="total-row">
                            <td>Total Amount</td>
                            <td style="text-align: right;">Rs. {order['total']}</td>
                        </tr>
                    </tbody>
                </table>

                <div style="text-align: center; margin-top: 40px;">
                    <p style="color: #666; font-size: 13px; margin-bottom: 20px;">A detailed PDF receipt is attached to this email.</p>
                </div>
            </div>

            <!-- FOOTER -->
            <div class="footer">
                &copy; 2026 Lookify Fashion. All rights reserved.<br>
                Mumbai, India
            </div>
        </div>
    </body>
    </html>
    """

    msg = MIMEMultipart()
    msg['From'] = SENDER_EMAIL
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(html_body, 'html'))

    try:
        # Generate PDF
        pdf_buffer = generate_pdf_receipt(order)
        
        # Attach PDF
        part = MIMEBase("application", "octet-stream")
        part.set_payload(pdf_buffer.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f"attachment; filename=Invoice_{order['order_id']}.pdf")
        msg.attach(part)
        
        # Send Email
        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        server.starttls()
        server.login(SENDER_EMAIL, SENDER_PASSWORD)
        server.sendmail(SENDER_EMAIL, to_email, msg.as_string())
        server.quit()
        print(f"✅ Invoice Email sent to {to_email}")
        
    except Exception as e:
        print(f"❌ Failed to send email: {e}")
        import traceback
        traceback.print_exc()

@app.route('/test-email')
def test_email_route():
    if not ENABLE_TEST_EMAIL:
        return jsonify({"error": "Test email endpoint is disabled. Set ENABLE_TEST_EMAIL=true in .env to enable."}), 403
    if not SENDER_EMAIL or not SENDER_PASSWORD:
        return jsonify({"error": "SMTP credentials are not configured in .env."}), 400
    email = request.args.get('email')
    if not email:
        return "Please provide email param: /test-email?email=your@email.com", 400
    
    try:
        # Simple Test
        msg = MIMEMultipart()
        msg['From'] = SENDER_EMAIL
        msg['To'] = email
        msg['Subject'] = "Lookify Test Email"
        msg.attach(MIMEText("This is a test email from your Lookify Server.", 'plain'))

        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        server.set_debuglevel(1) # Show SMTP interaction in console
        server.starttls()
        server.login(SENDER_EMAIL, SENDER_PASSWORD)
        server.sendmail(SENDER_EMAIL, email, msg.as_string())
        server.quit()
        return f"✅ Email sent to {email}. Check server logs for details."
    except Exception as e:
        return f"❌ Error: {str(e)}"

if __name__ == '__main__':
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "8000"))
    debug = os.getenv("FLASK_DEBUG", "false").strip().lower() == "true"
    print(f"Starting Lookify Flask Server on http://{host}:{port} ...")
    app.run(host=host, port=port, debug=debug)