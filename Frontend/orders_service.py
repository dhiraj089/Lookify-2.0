"""
Lookify Order, Delivery, Address, Pricing & Invoice Engine (Phase 03)
=====================================================================
Centralized backend business logic shared across:
- Flask Storefront & REST API (Frontend/server.py)
- Streamlit Unified Cart (pages/cart1.py)

All pricing, catalog validation, delivery serviceability, tracking stages,
and after-sales eligibility rules live here on the server.
"""

import json
import os
import re
import secrets
import tempfile
import uuid
from datetime import datetime, timedelta
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import catalog as catalog_service

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
DB_DIR = os.path.join(BASE_DIR, "database")
CHECKOUT_SESSIONS_FILE = os.path.join(DB_DIR, "checkout_sessions.json")
DEMO_ADMIN_KEY_FILE = os.path.join(DB_DIR, ".demo_admin_key")

# --- CONFIGURABLE DEMONSTRATION POLICIES ---
FREE_DELIVERY_THRESHOLD = 1499
COD_MAX_AMOUNT = 15000
TAX_RATE = 0.05  # 5% GST
RETURN_WINDOW_DAYS = 7

TRACKING_STAGES = [
    "Order Placed",
    "Confirmed",
    "Packed",
    "Shipped",
    "Out for Delivery",
    "Delivered",
]
CANCELLABLE_STAGES = {"Order Placed", "Confirmed", "Packed"}
NON_RETURNABLE_CATEGORIES = {"accessories", "innerwear", "beauty"}

CANCELLATION_REASONS = [
    "Ordered by mistake",
    "Found a better price or alternative",
    "Want to change size or color",
    "Delivery estimate is too slow",
    "Need to change delivery address",
    "Other",
]

RETURN_REASONS = [
    "Size does not fit as expected",
    "Style or look did not match expectation",
    "Received damaged or defective item",
    "Received wrong item or size",
    "Quality not as expected",
]

EXCHANGE_REASONS = [
    "Need a larger size",
    "Need a smaller size",
    "Fit preference",
    "Received wrong size",
]

DEMO_COUPONS = {
    "LOOKIFY10": {
        "code": "LOOKIFY10",
        "type": "percent",
        "value": 10,
        "max_discount": 500,
        "min_subtotal": 999,
        "description": "10% off (up to ₹500) on orders ₹999+",
    },
    "WELCOME200": {
        "code": "WELCOME200",
        "type": "flat",
        "value": 200,
        "min_subtotal": 1499,
        "description": "Flat ₹200 off on orders ₹1,499+",
    },
    "FREESHIP": {
        "code": "FREESHIP",
        "type": "freeship",
        "value": 0,
        "min_subtotal": 0,
        "description": "Free standard delivery on any order",
    },
}

PINCODE_REGEX = re.compile(r"^[1-9][0-9]{5}$")
MOBILE_REGEX = re.compile(r"^[6-9][0-9]{9}$")
UPI_ID_REGEX = re.compile(r"^[a-zA-Z0-9._-]{2,64}@[a-zA-Z]{2,32}$")


# ---------------------------------------------------------------------------
# Atomic File Helpers & Local Dev Simulator Key
# ---------------------------------------------------------------------------

def atomic_write_json(path, data):
    """Safely write JSON via a temp file and atomic os.replace()."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def get_local_dev_sim_key():
    """Return local developer simulation key (env override or persistent local secret)."""
    env_key = os.getenv("LOOKIFY_DEMO_ADMIN_TOKEN", "").strip()
    if env_key:
        return env_key
    os.makedirs(DB_DIR, exist_ok=True)
    if os.path.isfile(DEMO_ADMIN_KEY_FILE):
        try:
            with open(DEMO_ADMIN_KEY_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
            if len(val) >= 16:
                return val
        except OSError:
            pass
    generated = secrets.token_hex(16)
    try:
        with open(DEMO_ADMIN_KEY_FILE, "w", encoding="utf-8") as f:
            f.write(generated)
    except OSError:
        pass
    return generated


def load_checkout_sessions_unlocked():
    """Load persisted checkout sessions from disk, pruning entries older than 24h."""
    os.makedirs(DB_DIR, exist_ok=True)
    if not os.path.exists(CHECKOUT_SESSIONS_FILE):
        return {}
    try:
        with open(CHECKOUT_SESSIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
    except Exception:
        return {}

    cutoff = (datetime.now() - timedelta(hours=24)).isoformat()
    pruned = {}
    for tok, sess in data.items():
        if isinstance(sess, dict):
            created = str(sess.get("created_at") or "")
            if not created or created >= cutoff or sess.get("used"):
                # Keep used sessions up to 24h as well for idempotency checks
                if not created or created >= cutoff:
                    pruned[tok] = sess
    if len(pruned) != len(data):
        try:
            atomic_write_json(CHECKOUT_SESSIONS_FILE, pruned)
        except OSError:
            pass
    return pruned


def save_checkout_sessions_unlocked(sessions):
    atomic_write_json(CHECKOUT_SESSIONS_FILE, sessions)


# ---------------------------------------------------------------------------
# Delivery Address Management
# ---------------------------------------------------------------------------

def normalize_indian_mobile(raw_mobile):
    digits = re.sub(r"\D", "", str(raw_mobile or "").strip())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not MOBILE_REGEX.match(digits):
        return None
    return digits


def validate_address_payload(data):
    if not isinstance(data, dict):
        return None, "Invalid address payload."

    full_name = str(data.get("full_name", "") or "").strip()
    if len(full_name) < 2 or len(full_name) > 100:
        return None, "Full name is required (2 to 100 characters)."

    mobile = normalize_indian_mobile(data.get("mobile", ""))
    if not mobile:
        return None, "Please enter a valid 10-digit Indian mobile number (starting with 6-9)."

    house_no = str(data.get("house_no", "") or "").strip()
    if len(house_no) < 1 or len(house_no) > 120:
        return None, "House or flat number is required (1 to 120 characters)."

    street = str(data.get("street", "") or "").strip()
    if len(street) < 2 or len(street) > 150:
        return None, "Building and street is required (2 to 150 characters)."

    locality = str(data.get("locality", "") or "").strip()
    if len(locality) < 2 or len(locality) > 120:
        return None, "Locality / area is required (2 to 120 characters)."

    landmark = str(data.get("landmark", "") or "").strip()
    if len(landmark) > 120:
        return None, "Landmark must be 120 characters or fewer."

    city = str(data.get("city", "") or "").strip()
    if len(city) < 2 or len(city) > 80:
        return None, "City is required (2 to 80 characters)."

    state = str(data.get("state", "") or "").strip()
    if len(state) < 2 or len(state) > 80:
        return None, "State is required (2 to 80 characters)."

    pincode = str(data.get("pincode", "") or "").strip()
    if not PINCODE_REGEX.match(pincode):
        return None, "Please enter a valid 6-digit Indian PIN code (cannot start with 0)."

    raw_type = str(data.get("address_type", "Home") or "Home").strip().lower()
    type_map = {"home": "Home", "work": "Work", "other": "Other"}
    if raw_type not in type_map:
        return None, "Address type must be Home, Work, or Other."

    is_default = bool(data.get("is_default", False))

    return {
        "full_name": full_name,
        "mobile": mobile,
        "house_no": house_no,
        "street": street,
        "locality": locality,
        "landmark": landmark,
        "city": city,
        "state": state,
        "pincode": pincode,
        "address_type": type_map[raw_type],
        "is_default": is_default,
    }, None


def format_address_summary(addr):
    if not isinstance(addr, dict):
        return str(addr or "")
    parts = [
        addr.get("house_no") or addr.get("line1"),
        addr.get("street"),
        addr.get("locality"),
        f"Near {addr['landmark']}" if addr.get("landmark") else "",
        addr.get("city"),
        addr.get("state"),
    ]
    joined = ", ".join([str(p).strip() for p in parts if p and str(p).strip()])
    pin = str(addr.get("pincode") or "").strip()
    if pin:
        joined = f"{joined} - {pin}" if joined else pin
    return joined


def get_user_address_book(user):
    """Return structured address list for user, non-destructively reading legacy addresses if needed."""
    if not isinstance(user, dict):
        return []

    book = user.get("address_book")
    if isinstance(book, list):
        cleaned = [dict(a) for a in book if isinstance(a, dict) and a.get("id")]
        if cleaned and not any(a.get("is_default") for a in cleaned):
            cleaned[0]["is_default"] = True
        return cleaned

    legacy = user.get("addresses")
    if isinstance(legacy, dict):
        converted = []
        default_name = str(user.get("name") or "").strip() or "Lookify Customer"
        default_mobile = normalize_indian_mobile(user.get("phone") or "") or ""
        for key in ("home", "work", "other"):
            raw = legacy.get(key)
            if not raw:
                continue
            if isinstance(raw, str) and raw.strip():
                converted.append({
                    "id": f"legacy-{key}",
                    "full_name": default_name,
                    "mobile": default_mobile,
                    "house_no": raw.strip(),
                    "street": "",
                    "locality": "",
                    "landmark": "",
                    "city": "",
                    "state": "",
                    "pincode": "",
                    "address_type": key.capitalize(),
                    "is_default": len(converted) == 0,
                    "is_legacy": True,
                    "created_at": user.get("created_at") or "",
                    "updated_at": user.get("created_at") or "",
                })
            elif isinstance(raw, dict) and any(str(v or "").strip() for v in raw.values()):
                converted.append({
                    "id": f"legacy-{key}",
                    "full_name": str(raw.get("full_name") or default_name).strip(),
                    "mobile": normalize_indian_mobile(raw.get("mobile")) or default_mobile,
                    "house_no": str(raw.get("house_no") or raw.get("line1") or "").strip(),
                    "street": str(raw.get("street") or "").strip(),
                    "locality": str(raw.get("locality") or "").strip(),
                    "landmark": str(raw.get("landmark") or "").strip(),
                    "city": str(raw.get("city") or "").strip(),
                    "state": str(raw.get("state") or "").strip(),
                    "pincode": str(raw.get("pincode") or "").strip(),
                    "address_type": key.capitalize(),
                    "is_default": len(converted) == 0,
                    "is_legacy": True,
                    "created_at": user.get("created_at") or "",
                    "updated_at": user.get("created_at") or "",
                })
        return converted
    return []


def _ensure_single_default(book, preferred_id=None):
    if not book:
        return []
    found_default = False
    for a in book:
        if preferred_id is not None:
            is_def = (a["id"] == preferred_id)
            a["is_default"] = is_def
            if is_def:
                found_default = True
        elif a.get("is_default") and not found_default:
            found_default = True
        else:
            a["is_default"] = False
    if not found_default:
        book[0]["is_default"] = True
    return book


def add_user_address(user, payload):
    cleaned, err = validate_address_payload(payload)
    if err:
        return None, None, err
    book = get_user_address_book(user)
    now_iso = datetime.now().isoformat(timespec="seconds")
    addr_id = f"addr-{uuid.uuid4().hex[:10]}"
    record = {
        "id": addr_id,
        **cleaned,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    if len(book) == 0:
        record["is_default"] = True
    book.append(record)
    preferred = addr_id if record["is_default"] else None
    book = _ensure_single_default(book, preferred_id=preferred)
    user["address_book"] = book
    return record, book, None


def update_user_address(user, address_id, payload):
    cleaned, err = validate_address_payload(payload)
    if err:
        return None, None, err
    book = get_user_address_book(user)
    target_idx = next((i for i, a in enumerate(book) if a.get("id") == address_id), None)
    if target_idx is None:
        return None, None, "Address not found."

    now_iso = datetime.now().isoformat(timespec="seconds")
    existing = book[target_idx]
    updated = {
        "id": existing["id"],
        **cleaned,
        "created_at": existing.get("created_at") or now_iso,
        "updated_at": now_iso,
    }
    book[target_idx] = updated
    preferred = updated["id"] if updated["is_default"] else None
    book = _ensure_single_default(book, preferred_id=preferred)
    user["address_book"] = book
    final_rec = next(a for a in book if a["id"] == updated["id"])
    return final_rec, book, None


def delete_user_address(user, address_id):
    book = get_user_address_book(user)
    new_book = [a for a in book if a.get("id") != address_id]
    if len(new_book) == len(book):
        return None, "Address not found."
    new_book = _ensure_single_default(new_book)
    user["address_book"] = new_book
    return new_book, None


def set_default_user_address(user, address_id):
    book = get_user_address_book(user)
    if not any(a.get("id") == address_id for a in book):
        return None, "Address not found."
    book = _ensure_single_default(book, preferred_id=address_id)
    user["address_book"] = book
    return book, None


# ---------------------------------------------------------------------------
# Delivery PIN Code Serviceability (Simulated Demo Rules)
# ---------------------------------------------------------------------------

def check_delivery_serviceability(pincode, subtotal=0):
    pin = str(pincode or "").strip()
    try:
        sub_val = max(0, int(round(float(subtotal or 0))))
    except (ValueError, TypeError):
        sub_val = 0

    disclaimer = "Simulated delivery estimate (Demo Mode — no external courier provider integrated)."

    if not PINCODE_REGEX.match(pin):
        return {
            "valid": False,
            "serviceable": False,
            "pincode": pin,
            "error": "Please enter a valid 6-digit Indian PIN code (cannot start with 0).",
            "is_simulated": True,
            "disclaimer": disclaimer,
        }

    # Demo unserviceable PIN rules (9xxxxx = APS / demo restricted; 899999 = explicit unserviceable test PIN)
    if pin.startswith("9") or pin == "899999":
        return {
            "valid": True,
            "serviceable": False,
            "pincode": pin,
            "zone": "Restricted / Unserviceable Demo Zone",
            "message": f"Sorry, PIN {pin} is currently not serviceable in our simulated delivery network.",
            "cod_available": False,
            "standard_delivery_charge": 0,
            "shipping_charge": 0,
            "free_delivery_threshold": FREE_DELIVERY_THRESHOLD,
            "free_delivery_eligible": False,
            "is_simulated": True,
            "disclaimer": disclaimer,
        }

    first_digit = pin[0]
    if first_digit in {"1", "4", "5", "6"}:
        zone = "Metro / Express Zone (Simulated)"
        eta_min, eta_max = 2, 3
        standard_charge = 79
        zone_cod = not pin.startswith("194")  # Demo remote high-altitude rule
    else:
        zone = "Regional Standard Zone (Simulated)"
        eta_min, eta_max = 4, 5
        standard_charge = 99
        zone_cod = True

    free_eligible = sub_val >= FREE_DELIVERY_THRESHOLD if sub_val > 0 else False
    shipping_charge = 0 if (sub_val == 0 or free_eligible) else standard_charge
    eta_dt = datetime.now() + timedelta(days=eta_max)
    cod_available = bool(zone_cod and sub_val <= COD_MAX_AMOUNT)
    cod_reason = ""
    if not zone_cod:
        cod_reason = "Cash on Delivery is unavailable for this remote PIN zone (Demo rule)."
    elif sub_val > COD_MAX_AMOUNT:
        cod_reason = f"Cash on Delivery is available only for orders up to ₹{COD_MAX_AMOUNT:,}."

    return {
        "valid": True,
        "serviceable": True,
        "pincode": pin,
        "zone": zone,
        "eta_min_days": eta_min,
        "eta_max_days": eta_max,
        "estimated_delivery_window": f"{eta_min}–{eta_max} business days",
        "estimated_delivery_date": eta_dt.strftime("%a, %d %b %Y"),
        "estimated_delivery_iso": eta_dt.date().isoformat(),
        "standard_delivery_charge": standard_charge,
        "shipping_charge": shipping_charge,
        "free_delivery_threshold": FREE_DELIVERY_THRESHOLD,
        "free_delivery_eligible": free_eligible,
        "amount_for_free_delivery": max(0, FREE_DELIVERY_THRESHOLD - sub_val) if sub_val > 0 else FREE_DELIVERY_THRESHOLD,
        "cod_available": cod_available,
        "cod_max_amount": COD_MAX_AMOUNT,
        "cod_reason": cod_reason,
        "is_simulated": True,
        "disclaimer": disclaimer,
    }


# ---------------------------------------------------------------------------
# Catalog Validation & Canonical Backend Pricing
# ---------------------------------------------------------------------------

def validate_and_resolve_items(raw_items):
    """
    Validate incoming cart/checkout items strictly against the central catalog.
    Never trusts client-submitted prices, names, or discounts.
    """
    if not isinstance(raw_items, list) or len(raw_items) == 0:
        return None, "Your checkout bag is empty."

    merged = {}
    order = []

    for raw in raw_items:
        if not isinstance(raw, dict):
            return None, "Invalid item format."
        pid = catalog_service.normalize_product_id(raw.get("id") or raw.get("product_id") or "")
        if not pid:
            return None, "Missing product ID in checkout item."

        product = catalog_service.get_product_by_id(pid)
        if not product:
            return None, f"Invalid or unavailable product ID: {pid}"

        if not product.get("in_stock", True):
            return None, f"{product['name']} is currently out of stock."

        available_sizes = product.get("sizes") or ["M"]
        size = str(raw.get("size") or "").strip()
        if not size:
            size = str(product.get("default_size") or available_sizes[0])
        if size not in available_sizes:
            return None, f"Selected size '{size}' is unavailable for {product['name']}. Available sizes: {', '.join(available_sizes)}."

        raw_qty = raw.get("qty", 1)
        try:
            qty = int(raw_qty)
            if str(raw_qty).strip() != str(qty) and not isinstance(raw_qty, (int, float)):
                return None, f"Invalid quantity for {product['name']}."
        except (ValueError, TypeError):
            return None, f"Invalid quantity for {product['name']}."

        if qty < 1 or qty > 20:
            return None, f"Quantity for {product['name']} must be between 1 and 20."

        key = (product["id"], size)
        if key in merged:
            new_qty = merged[key]["qty"] + qty
            if new_qty > 20:
                return None, f"Maximum quantity per item (20) exceeded for {product['name']} ({size})."
            merged[key]["qty"] = new_qty
        else:
            unit_price = int(product["price"])
            original_price = int(product.get("original_price") or unit_price)
            if original_price < unit_price:
                original_price = unit_price
            disc_pct = int(product.get("discount_percent") or (
                round(((original_price - unit_price) / original_price) * 100) if original_price > unit_price else 0
            ))
            merged[key] = {
                "id": product["id"],
                "name": product["name"],
                "brand": product.get("brand", "Lookify Studio"),
                "image": product["image"],
                "img": product["image"],
                "size": size,
                "qty": qty,
                "unit_price": unit_price,
                "price": unit_price,
                "original_price": original_price,
                "discount_percent": disc_pct,
                "category": product.get("articleType") or product.get("category") or "Fashion",
                "masterCategory": product.get("masterCategory") or "Apparel",
                "available_sizes": list(available_sizes),
                "tryon_supported": bool(product.get("tryon_supported", False)),
            }
            order.append(key)

    resolved = []
    for key in order:
        item = merged[key]
        q = item["qty"]
        item["line_mrp"] = item["original_price"] * q
        item["line_total"] = item["unit_price"] * q
        item["line_discount"] = max(0, item["line_mrp"] - item["line_total"])
        resolved.append(item)

    return resolved, None


def calculate_order_pricing(resolved_items, pincode=None, coupon_code=None):
    """Compute canonical integer-Rupee pricing breakdown for cart, checkout, order, and invoice."""
    mrp_total = sum(int(i.get("line_mrp") or (int(i.get("original_price", i["price"])) * int(i["qty"]))) for i in resolved_items)
    selling_subtotal = sum(int(i.get("line_total") or (int(i["price"]) * int(i["qty"]))) for i in resolved_items)
    product_discount = max(0, mrp_total - selling_subtotal)
    item_count = sum(int(i["qty"]) for i in resolved_items)

    coupon_applied = None
    coupon_discount = 0
    coupon_error = None
    freeship_coupon = False

    clean_coupon = str(coupon_code or "").strip().upper()
    if clean_coupon:
        spec = DEMO_COUPONS.get(clean_coupon)
        if not spec:
            coupon_error = f"Coupon '{clean_coupon}' is not valid. Try LOOKIFY10, WELCOME200, or FREESHIP."
        elif selling_subtotal < spec["min_subtotal"]:
            coupon_error = f"Coupon '{clean_coupon}' requires a minimum subtotal of ₹{spec['min_subtotal']:,}."
        else:
            coupon_applied = spec["code"]
            if spec["type"] == "percent":
                raw_disc = int(round(selling_subtotal * (spec["value"] / 100.0)))
                coupon_discount = min(spec.get("max_discount", raw_disc), raw_disc)
            elif spec["type"] == "flat":
                coupon_discount = min(selling_subtotal, int(spec["value"]))
            elif spec["type"] == "freeship":
                freeship_coupon = True

    discounted_subtotal = max(0, selling_subtotal - coupon_discount)

    pin_str = str(pincode or "").strip()
    delivery = None
    if pin_str:
        delivery = check_delivery_serviceability(pin_str, subtotal=selling_subtotal)
        if delivery.get("valid") and delivery.get("serviceable"):
            standard_charge = int(delivery["standard_delivery_charge"])
            shipping_charge = int(delivery["shipping_charge"])
        else:
            standard_charge = 99
            shipping_charge = 0 if (selling_subtotal == 0 or selling_subtotal >= FREE_DELIVERY_THRESHOLD) else standard_charge
    else:
        standard_charge = 99
        shipping_charge = 0 if (selling_subtotal == 0 or selling_subtotal >= FREE_DELIVERY_THRESHOLD) else standard_charge
        default_eta = datetime.now() + timedelta(days=4)
        delivery = {
            "valid": False,
            "serviceable": True,
            "pincode": "",
            "zone": "Standard Demo Estimate",
            "estimated_delivery_window": "3–5 business days",
            "estimated_delivery_date": default_eta.strftime("%a, %d %b %Y"),
            "estimated_delivery_iso": default_eta.date().isoformat(),
            "standard_delivery_charge": standard_charge,
            "shipping_charge": shipping_charge,
            "free_delivery_threshold": FREE_DELIVERY_THRESHOLD,
            "free_delivery_eligible": selling_subtotal >= FREE_DELIVERY_THRESHOLD if selling_subtotal > 0 else False,
            "amount_for_free_delivery": max(0, FREE_DELIVERY_THRESHOLD - selling_subtotal) if selling_subtotal > 0 else FREE_DELIVERY_THRESHOLD,
            "cod_available": selling_subtotal <= COD_MAX_AMOUNT,
            "cod_max_amount": COD_MAX_AMOUNT,
            "is_simulated": True,
            "disclaimer": "Simulated delivery estimate (Demo Mode — enter a PIN code for zone-specific estimates).",
        }

    if freeship_coupon and selling_subtotal > 0:
        shipping_charge = 0
        if delivery:
            delivery["shipping_charge"] = 0
            delivery["free_delivery_eligible"] = True

    tax_amount = int(round(discounted_subtotal * TAX_RATE)) if discounted_subtotal > 0 else 0
    final_total = discounted_subtotal + shipping_charge + tax_amount
    total_savings = product_discount + coupon_discount

    return {
        "pricing": {
            "item_count": item_count,
            "mrp_total": mrp_total,
            "selling_subtotal": selling_subtotal,
            "product_discount": product_discount,
            "coupon_applied": coupon_applied,
            "coupon_discount": coupon_discount,
            "coupon_error": coupon_error,
            "discounted_subtotal": discounted_subtotal,
            "standard_shipping_charge": standard_charge,
            "shipping_charge": shipping_charge,
            "tax_rate_percent": int(TAX_RATE * 100),
            "tax_amount": tax_amount,
            "total_savings": total_savings,
            "final_total": final_total,
            "free_delivery_threshold": FREE_DELIVERY_THRESHOLD,
        },
        "delivery": delivery,
    }


# ---------------------------------------------------------------------------
# Order Creation, Lifecycle, Tracking & After-Sales
# ---------------------------------------------------------------------------

def create_order_record(
    user,
    resolved_items,
    pricing,
    delivery,
    address,
    payment_type,
    payment_detail,
    checkout_token="",
    idempotency_key="",
    mode="cart",
):
    now = datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    now_iso = now.isoformat(timespec="seconds")
    date_tag = now.strftime("%Y%m%d")
    suffix = secrets.token_hex(3).upper()

    order_id = f"ORD-{date_tag}-{suffix}"
    invoice_number = f"INV-{date_tag}-{suffix}"

    if payment_type == "cod":
        payment_status = "Pending (Pay on Delivery - Demo)"
        payment_label = "Cash on Delivery (Demo)"
    elif payment_type == "upi_id":
        payment_status = "Paid (Demo UPI)"
        payment_label = f"UPI ID ({payment_detail})" if payment_detail else "UPI ID (Demo)"
    else:
        payment_status = "Paid (Demo UPI QR)"
        payment_label = "UPI QR (Demo)"

    estimated_date = (delivery or {}).get("estimated_delivery_date") or (now + timedelta(days=4)).strftime("%a, %d %b %Y")
    estimated_iso = (delivery or {}).get("estimated_delivery_iso") or (now + timedelta(days=4)).date().isoformat()
    estimated_window = (delivery or {}).get("estimated_delivery_window") or "3–5 business days"

    return {
        "order_id": order_id,
        "invoice_number": invoice_number,
        "date": now_str,
        "created_at": now_iso,
        "email": str(user.get("email", "")).strip().lower(),
        "customer_name": str(address.get("full_name") or user.get("name") or "Lookify Customer").strip(),
        "customer_mobile": str(address.get("mobile") or user.get("phone") or "").strip(),
        "items": resolved_items,
        "pricing": pricing,
        "total": int(pricing["final_total"]),
        "address": address,
        "delivery": {
            "pincode": str(address.get("pincode") or (delivery or {}).get("pincode") or ""),
            "zone": (delivery or {}).get("zone") or "Simulated Standard Zone",
            "estimated_delivery_window": estimated_window,
            "estimated_delivery_date": estimated_date,
            "estimated_delivery_iso": estimated_iso,
            "is_simulated": True,
            "disclaimer": "Simulated order tracking & delivery (Demo Mode — no actual courier integrated).",
        },
        "payment": payment_label,
        "payment_type": payment_type,
        "payment_detail": payment_detail or "",
        "payment_status": payment_status,
        "is_demo_payment": True,
        "status": "Confirmed",
        "tracking_stage": "Confirmed",
        "tracking_history": [
            {
                "stage": "Order Placed",
                "timestamp": now_iso,
                "note": "Order placed in Lookify Demo Checkout.",
                "simulated": True,
            },
            {
                "stage": "Confirmed",
                "timestamp": now_iso,
                "note": f"Order confirmed ({payment_label}).",
                "simulated": True,
            },
        ],
        "cancellation": None,
        "return_requests": [],
        "exchange_requests": [],
        "refund": None,
        "checkout_token": checkout_token or "",
        "idempotency_key": idempotency_key or "",
        "checkout_mode": mode or "cart",
    }


def _parse_order_datetime(order):
    for raw in (order.get("delivered_at"), order.get("created_at"), order.get("date")):
        if not raw:
            continue
        s = str(raw).strip()
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                pass
    return None


def _item_return_eligibility(order, item):
    pid = catalog_service.normalize_product_id(item.get("id") or "")
    cat_prod = catalog_service.get_product_by_id(pid) if pid else None
    master_cat = str((cat_prod or item).get("masterCategory") or item.get("category") or "").strip().lower()
    article_type = str((cat_prod or item).get("articleType") or item.get("category") or "").strip().lower()

    if master_cat in NON_RETURNABLE_CATEGORIES or any(nr in article_type for nr in ("watch", "sunglass", "handbag", "wallet", "belt", "jewel", "innerwear")):
        return False, False, [], "Non-returnable category (Accessories / Innerwear / Beauty)."

    available_sizes = list((cat_prod or {}).get("sizes") or item.get("available_sizes") or [])
    cur_size = str(item.get("size") or "").strip()
    alt_sizes = [sz for sz in available_sizes if sz != cur_size]

    existing_ret = any(
        r.get("item_id") == item.get("id") and r.get("item_size") == cur_size
        for r in (order.get("return_requests") or [])
    )
    existing_exc = any(
        e.get("item_id") == item.get("id") and e.get("item_size") == cur_size
        for e in (order.get("exchange_requests") or [])
    )

    if existing_ret:
        return False, False, alt_sizes, "Return request already submitted for this item."
    if existing_exc:
        return False, False, alt_sizes, "Exchange request already submitted for this item."

    can_ret = True
    can_exc = len(alt_sizes) > 0
    reason = "" if can_exc else "No alternative sizes available for exchange."
    return can_ret, can_exc, alt_sizes, reason


def normalize_order_for_response(raw_order):
    """Return a rich, backward-compatible view of an order (supports both Phase 03 & legacy orders)."""
    order = json.loads(json.dumps(raw_order))

    status = str(order.get("status") or "Confirmed").strip()
    tracking_stage = str(order.get("tracking_stage") or status or "Confirmed").strip()
    if tracking_stage not in TRACKING_STAGES and tracking_stage != "Cancelled":
        tracking_stage = "Confirmed"

    items = order.get("items") or []
    enriched_items = []
    for it in items:
        item_copy = dict(it)
        pid = catalog_service.normalize_product_id(item_copy.get("id") or "")
        cat_prod = catalog_service.get_product_by_id(pid) if pid else None
        qty = max(1, int(item_copy.get("qty") or 1))
        unit_price = int(round(float(item_copy.get("unit_price") or item_copy.get("price") or 0)))
        orig_price = int(round(float(item_copy.get("original_price") or unit_price)))
        if cat_prod and not item_copy.get("image"):
            item_copy["image"] = cat_prod["image"]
        item_copy["qty"] = qty
        item_copy["unit_price"] = unit_price
        item_copy["price"] = unit_price
        item_copy["original_price"] = max(orig_price, unit_price)
        item_copy["line_mrp"] = int(item_copy.get("line_mrp") or (item_copy["original_price"] * qty))
        item_copy["line_total"] = int(item_copy.get("line_total") or (unit_price * qty))
        item_copy["line_discount"] = max(0, item_copy["line_mrp"] - item_copy["line_total"])
        if cat_prod and not item_copy.get("available_sizes"):
            item_copy["available_sizes"] = list(cat_prod.get("sizes") or [])
        if cat_prod and not item_copy.get("masterCategory"):
            item_copy["masterCategory"] = cat_prod.get("masterCategory", "")
        enriched_items.append(item_copy)
    order["items"] = enriched_items

    if not order.get("pricing"):
        # Legacy order backward compatibility: preserve exact stored total!
        stored_total = int(round(float(order.get("total") or 0)))
        selling_sub = sum(i["line_total"] for i in enriched_items)
        mrp_tot = sum(i["line_mrp"] for i in enriched_items)
        order["pricing"] = {
            "item_count": sum(i["qty"] for i in enriched_items),
            "mrp_total": mrp_tot,
            "selling_subtotal": selling_sub,
            "product_discount": max(0, mrp_tot - selling_sub),
            "coupon_applied": None,
            "coupon_discount": 0,
            "discounted_subtotal": selling_sub,
            "shipping_charge": 0,
            "tax_rate_percent": 0,
            "tax_amount": 0,
            "total_savings": max(0, mrp_tot - selling_sub),
            "final_total": stored_total,
        }
    else:
        order["total"] = int(order["pricing"]["final_total"])

    if not order.get("invoice_number"):
        order["invoice_number"] = f"INV-{str(order.get('order_id', '000')).replace('ORD-', '')}"

    if not order.get("payment_status"):
        pay_str = str(order.get("payment") or "").lower()
        order["payment_status"] = "Pending (Pay on Delivery - Demo)" if "cod" in pay_str or "cash" in pay_str else "Paid (Demo)"

    if not order.get("delivery"):
        dt = _parse_order_datetime(order) or datetime.now()
        eta_dt = dt + timedelta(days=4)
        addr = order.get("address") if isinstance(order.get("address"), dict) else {}
        order["delivery"] = {
            "pincode": str(addr.get("pincode") or ""),
            "zone": "Simulated Standard Zone",
            "estimated_delivery_window": "3–5 business days",
            "estimated_delivery_date": eta_dt.strftime("%a, %d %b %Y"),
            "estimated_delivery_iso": eta_dt.date().isoformat(),
            "is_simulated": True,
            "disclaimer": "Simulated order tracking & delivery (Demo Mode — no actual courier integrated).",
        }

    history = order.get("tracking_history")
    if not isinstance(history, list) or not history:
        ts = order.get("created_at") or order.get("date") or ""
        history = [
            {"stage": "Order Placed", "timestamp": ts, "note": "Order placed.", "simulated": True},
            {"stage": tracking_stage if tracking_stage != "Cancelled" else "Confirmed", "timestamp": ts, "note": f"Status: {status}", "simulated": True},
        ]
    order["tracking_history"] = history

    stage_timestamps = {}
    for ev in history:
        st = ev.get("stage")
        if st and st not in stage_timestamps:
            stage_timestamps[st] = ev.get("timestamp", "")

    if tracking_stage == "Cancelled" or status == "Cancelled":
        current_idx = -1
    else:
        current_idx = TRACKING_STAGES.index(tracking_stage) if tracking_stage in TRACKING_STAGES else 1

    stages_view = []
    for idx, st_name in enumerate(TRACKING_STAGES):
        completed = current_idx >= idx
        is_current = current_idx == idx
        stages_view.append({
            "stage": st_name,
            "completed": completed,
            "current": is_current,
            "timestamp": stage_timestamps.get(st_name, ""),
        })

    order["status"] = status
    order["tracking_stage"] = tracking_stage
    order["tracking_stages"] = stages_view
    order["can_cancel"] = (status != "Cancelled") and (tracking_stage in CANCELLABLE_STAGES)

    delivered_dt = _parse_order_datetime({"delivered_at": order.get("delivered_at")}) or _parse_order_datetime(order)
    within_window = True
    if delivered_dt:
        within_window = (datetime.now() - delivered_dt).days <= RETURN_WINDOW_DAYS

    is_delivered = (tracking_stage == "Delivered" or status == "Delivered") and status != "Cancelled"
    eligible_items = []
    any_return = False
    any_exchange = False
    if is_delivered and within_window:
        for it in enriched_items:
            can_ret, can_exc, alt_sizes, msg = _item_return_eligibility(order, it)
            if can_ret:
                any_return = True
            if can_exc:
                any_exchange = True
            eligible_items.append({
                "id": it.get("id"),
                "name": it.get("name"),
                "size": it.get("size"),
                "qty": it.get("qty"),
                "unit_price": it.get("unit_price"),
                "can_return": can_ret,
                "can_exchange": can_exc,
                "alternative_sizes": alt_sizes,
                "note": msg,
            })

    order["can_return"] = any_return
    order["can_exchange"] = any_exchange
    order["eligible_after_sales_items"] = eligible_items
    order["return_requests"] = order.get("return_requests") or []
    order["exchange_requests"] = order.get("exchange_requests") or []
    order["cancellation"] = order.get("cancellation")
    order["refund"] = order.get("refund")
    return order


def advance_order_stage(order, target_stage=None):
    status = str(order.get("status") or "Confirmed")
    if status == "Cancelled":
        return None, "Cannot advance a cancelled order."
    current_stage = str(order.get("tracking_stage") or status or "Confirmed")
    if current_stage not in TRACKING_STAGES:
        current_stage = "Confirmed"
    cur_idx = TRACKING_STAGES.index(current_stage)
    if cur_idx >= len(TRACKING_STAGES) - 1:
        return None, "Order is already Delivered."

    if target_stage:
        if target_stage not in TRACKING_STAGES:
            return None, f"Invalid tracking stage: {target_stage}"
        next_idx = TRACKING_STAGES.index(target_stage)
        if next_idx <= cur_idx:
            return None, f"Target stage '{target_stage}' must be ahead of '{current_stage}'."
    else:
        next_idx = cur_idx + 1

    now_iso = datetime.now().isoformat(timespec="seconds")
    history = order.setdefault("tracking_history", [])
    for idx in range(cur_idx + 1, next_idx + 1):
        st_name = TRACKING_STAGES[idx]
        history.append({
            "stage": st_name,
            "timestamp": now_iso,
            "note": f"Simulated stage updated to {st_name} (Local Demo).",
            "simulated": True,
        })

    new_stage = TRACKING_STAGES[next_idx]
    order["tracking_stage"] = new_stage
    order["status"] = new_stage
    if new_stage == "Delivered":
        order["delivered_at"] = now_iso
        if str(order.get("payment_type") or "").lower() == "cod" or "cod" in str(order.get("payment") or "").lower():
            order["payment_status"] = "Paid on Delivery (Demo)"
    return order, None


def cancel_order(order, reason, note=""):
    status = str(order.get("status") or "Confirmed")
    tracking_stage = str(order.get("tracking_stage") or status or "Confirmed")
    if status == "Cancelled":
        return None, "Order is already cancelled."
    if tracking_stage not in CANCELLABLE_STAGES:
        return None, f"Order cannot be cancelled once it has reached '{tracking_stage}'."

    clean_reason = str(reason or "").strip()
    if len(clean_reason) < 3:
        return None, "Please select or enter a cancellation reason."

    now_iso = datetime.now().isoformat(timespec="seconds")
    pay_type = str(order.get("payment_type") or "").lower()
    pay_str = str(order.get("payment") or "").lower()
    is_cod = pay_type == "cod" or "cod" in pay_str or "cash" in pay_str

    if is_cod:
        refund_obj = {
            "status": "No Refund Required (Cash on Delivery)",
            "amount": 0,
            "is_simulated": True,
            "updated_at": now_iso,
        }
    else:
        refund_obj = {
            "status": "Simulated Refund Initiated (Demo)",
            "amount": int(order.get("total") or 0),
            "is_simulated": True,
            "updated_at": now_iso,
        }
        order["payment_status"] = "Refund Initiated (Demo)"

    order["status"] = "Cancelled"
    order["tracking_stage"] = "Cancelled"
    order["cancellation"] = {
        "cancellation_id": f"CAN-{secrets.token_hex(3).upper()}",
        "reason": clean_reason,
        "note": str(note or "").strip()[:300],
        "cancelled_at": now_iso,
        "previous_stage": tracking_stage,
    }
    order["refund"] = refund_obj
    order.setdefault("tracking_history", []).append({
        "stage": "Cancelled",
        "timestamp": now_iso,
        "note": f"Order cancelled by customer. Reason: {clean_reason}",
        "simulated": True,
    })
    return order, None


def create_return_request(order, item_id, item_size, reason, note=""):
    norm = normalize_order_for_response(order)
    if norm["status"] == "Cancelled":
        return None, "Cancelled orders are not eligible for return."
    if norm["tracking_stage"] != "Delivered":
        return None, "Return requests can only be submitted after the order is Delivered."

    delivered_dt = _parse_order_datetime({"delivered_at": order.get("delivered_at")}) or _parse_order_datetime(order)
    if delivered_dt and (datetime.now() - delivered_dt).days > RETURN_WINDOW_DAYS:
        return None, f"Return window of {RETURN_WINDOW_DAYS} days has expired."

    clean_reason = str(reason or "").strip()
    if len(clean_reason) < 3:
        return None, "Please select a return reason."

    pid = catalog_service.normalize_product_id(item_id)
    size_str = str(item_size or "").strip()
    matched_item = next(
        (it for it in norm["items"] if catalog_service.normalize_product_id(it.get("id")) == pid and (not size_str or str(it.get("size")) == size_str)),
        None,
    )
    if not matched_item:
        return None, "Selected item was not found in this order."

    can_ret, _, _, msg = _item_return_eligibility(order, matched_item)
    if not can_ret:
        return None, msg or "This item is not eligible for return."

    now_iso = datetime.now().isoformat(timespec="seconds")
    # Proportional refund estimate based on item share of order selling subtotal + tax share
    selling_sub = max(1, norm["pricing"]["selling_subtotal"])
    share_ratio = matched_item["line_total"] / float(selling_sub)
    refund_est = min(int(norm["total"]), max(1, int(round(norm["pricing"]["discounted_subtotal"] * share_ratio * (1 + (norm["pricing"].get("tax_rate_percent", 0) / 100.0))))))

    req = {
        "request_id": f"RET-{secrets.token_hex(3).upper()}",
        "order_id": order["order_id"],
        "item_id": matched_item["id"],
        "item_name": matched_item["name"],
        "item_image": matched_item.get("image", ""),
        "item_size": matched_item["size"],
        "qty": matched_item["qty"],
        "reason": clean_reason,
        "note": str(note or "").strip()[:300],
        "status": "Return Requested (Demo)",
        "simulated_refund_status": "Simulated Refund Pending Pickup (Demo)",
        "refund_amount": refund_est,
        "is_simulated": True,
        "requested_at": now_iso,
    }
    order.setdefault("return_requests", []).append(req)
    order["refund"] = {
        "status": "Simulated Refund Pending Pickup (Demo)",
        "amount": refund_est,
        "is_simulated": True,
        "updated_at": now_iso,
    }
    order.setdefault("tracking_history", []).append({
        "stage": "Return Requested",
        "timestamp": now_iso,
        "note": f"Return requested for {matched_item['name']} ({matched_item['size']}). Reason: {clean_reason}",
        "simulated": True,
    })
    return req, None


def create_exchange_request(order, item_id, item_size, new_size, reason, note=""):
    norm = normalize_order_for_response(order)
    if norm["status"] == "Cancelled":
        return None, "Cancelled orders are not eligible for exchange."
    if norm["tracking_stage"] != "Delivered":
        return None, "Exchange requests can only be submitted after the order is Delivered."

    delivered_dt = _parse_order_datetime({"delivered_at": order.get("delivered_at")}) or _parse_order_datetime(order)
    if delivered_dt and (datetime.now() - delivered_dt).days > RETURN_WINDOW_DAYS:
        return None, f"Exchange window of {RETURN_WINDOW_DAYS} days has expired."

    clean_reason = str(reason or "").strip()
    if len(clean_reason) < 3:
        return None, "Please select an exchange reason."

    pid = catalog_service.normalize_product_id(item_id)
    size_str = str(item_size or "").strip()
    target_size = str(new_size or "").strip()
    if not target_size:
        return None, "Please select a replacement size."

    matched_item = next(
        (it for it in norm["items"] if catalog_service.normalize_product_id(it.get("id")) == pid and (not size_str or str(it.get("size")) == size_str)),
        None,
    )
    if not matched_item:
        return None, "Selected item was not found in this order."

    _, can_exc, alt_sizes, msg = _item_return_eligibility(order, matched_item)
    if not can_exc:
        return None, msg or "This item is not eligible for size exchange."

    if target_size == matched_item["size"]:
        return None, "Please choose a different size from the ordered size."
    if target_size not in alt_sizes:
        return None, f"Size '{target_size}' is unavailable for {matched_item['name']}. Available options: {', '.join(alt_sizes)}."

    now_iso = datetime.now().isoformat(timespec="seconds")
    req = {
        "request_id": f"EXC-{secrets.token_hex(3).upper()}",
        "order_id": order["order_id"],
        "item_id": matched_item["id"],
        "item_name": matched_item["name"],
        "item_image": matched_item.get("image", ""),
        "item_size": matched_item["size"],
        "new_size": target_size,
        "qty": matched_item["qty"],
        "reason": clean_reason,
        "note": str(note or "").strip()[:300],
        "status": "Exchange Requested (Demo)",
        "is_simulated": True,
        "requested_at": now_iso,
    }
    order.setdefault("exchange_requests", []).append(req)
    order.setdefault("tracking_history", []).append({
        "stage": "Exchange Requested",
        "timestamp": now_iso,
        "note": f"Exchange requested for {matched_item['name']}: {matched_item['size']} -> {target_size}. Reason: {clean_reason}",
        "simulated": True,
    })
    return req, None


# ---------------------------------------------------------------------------
# ReportLab PDF Invoice Generator
# ---------------------------------------------------------------------------

def _resolve_local_image_for_pdf(raw_image):
    s = str(raw_image or "").strip().replace("\\", "/")
    if not s:
        return None
    rel = s.lstrip("/")
    candidates = [
        os.path.join(BASE_DIR, rel),
        os.path.join(BASE_DIR, os.path.basename(rel)),
        os.path.join(BASE_DIR, "demo-assets", os.path.basename(rel)),
        os.path.join(PROJECT_ROOT, rel),
        os.path.join(PROJECT_ROOT, "fashion-dataset", "images", os.path.basename(rel)),
        os.path.join(PROJECT_ROOT, "images", os.path.basename(rel)),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _pdf_escape(text):
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def generate_invoice_pdf(raw_order):
    """
    Generate a ReportLab PDF invoice matching checkout and saved order totals identically.
    Returns BytesIO buffer positioned at 0.
    """
    order = normalize_order_for_response(raw_order)
    pricing = order["pricing"]

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
    )
    elements = []
    styles = getSampleStyleSheet()

    brand_style = ParagraphStyle(
        "LookifyBrand",
        parent=styles["Heading1"],
        fontSize=24,
        fontName="Helvetica-Bold",
        textColor=colors.white,
        spaceAfter=2,
    )
    sub_brand_style = ParagraphStyle(
        "LookifySubBrand",
        parent=styles["Normal"],
        fontSize=9,
        fontName="Helvetica",
        textColor=colors.HexColor("#cccccc"),
    )
    section_header = ParagraphStyle(
        "SectionHeader",
        parent=styles["Heading3"],
        fontSize=11,
        fontName="Helvetica-Bold",
        textColor=colors.black,
        spaceBefore=14,
        spaceAfter=6,
    )
    small_muted = ParagraphStyle(
        "SmallMuted",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#555555"),
        leading=13,
    )

    # Dark Lookify Header Banner
    banner_table = Table(
        [
            [
                Paragraph("<b>LOOKIFY</b>", brand_style),
                Paragraph(
                    "<b>TAX / DEMO INVOICE</b><br/>"
                    f"Invoice #: {_pdf_escape(order['invoice_number'])}<br/>"
                    f"Order ID: {_pdf_escape(order['order_id'])}",
                    ParagraphStyle("InvRight", parent=styles["Normal"], fontSize=9, textColor=colors.white, alignment=2, leading=13),
                ),
            ],
            [
                Paragraph("AI FASHION STUDIO &nbsp;|&nbsp; DEMONSTRATION INVOICE", sub_brand_style),
                Paragraph(
                    f"Order Date: {_pdf_escape(order.get('date') or '')}",
                    ParagraphStyle("InvDate", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#cccccc"), alignment=2),
                ),
            ],
        ],
        colWidths=[3.7 * inch, 3.6 * inch],
    )
    banner_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#111111")),
        ("TOPPADDING", (0, 0), (-1, 0), 14),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 12),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, -1), (-1, -1), 2, colors.HexColor("#E84A27")),
    ]))
    elements.append(banner_table)
    elements.append(Spacer(1, 0.18 * inch))

    # Customer & Delivery Address Info
    addr = order.get("address") if isinstance(order.get("address"), dict) else {}
    cust_name = order.get("customer_name") or addr.get("full_name") or "Lookify Customer"
    cust_email = order.get("email") or ""
    cust_phone = order.get("customer_mobile") or addr.get("mobile") or "Not provided"
    addr_type = addr.get("address_type") or "Delivery"
    addr_line = format_address_summary(addr) if addr else str(order.get("address") or "Not specified")

    info_table = Table(
        [
            [
                Paragraph(
                    f"<b>Customer Details</b><br/>"
                    f"{_pdf_escape(cust_name)}<br/>"
                    f"Email: {_pdf_escape(cust_email)}<br/>"
                    f"Mobile: {_pdf_escape(cust_phone)}",
                    small_muted,
                ),
                Paragraph(
                    f"<b>Delivery Address ({_pdf_escape(addr_type)})</b><br/>"
                    f"{_pdf_escape(addr_line)}<br/>"
                    f"Est. Delivery (Simulated): {_pdf_escape(order['delivery'].get('estimated_delivery_date', 'TBD'))}",
                    small_muted,
                ),
            ]
        ],
        colWidths=[3.4 * inch, 3.9 * inch],
    )
    info_table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fafafa")),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    elements.append(info_table)

    # Order Items Table
    elements.append(Paragraph("Ordered Items", section_header))
    item_rows = [[
        Paragraph("<b>Item</b>", styles["Normal"]),
        Paragraph("<b>Details</b>", styles["Normal"]),
        Paragraph("<b>Unit Price</b>", styles["Normal"]),
        Paragraph("<b>Qty</b>", styles["Normal"]),
        Paragraph("<b>Line Total</b>", styles["Normal"]),
    ]]

    for it in order["items"]:
        img_path = _resolve_local_image_for_pdf(it.get("image") or it.get("img"))
        img_flow = Paragraph("No Img", small_muted)
        if img_path:
            try:
                img_flow = RLImage(img_path, width=0.65 * inch, height=0.8 * inch)
            except Exception:
                img_flow = Paragraph("No Img", small_muted)

        disc_note = ""
        if it["original_price"] > it["unit_price"]:
            disc_note = f"<br/><font size='8' color='#666666'>MRP: Rs. {it['original_price']} (-Rs. {it['line_discount']})</font>"

        details_para = Paragraph(
            f"<b>{_pdf_escape(it.get('name', 'Item'))}</b><br/>"
            f"<font size='8' color='#555555'>ID: {_pdf_escape(it.get('id', ''))} | Size: {_pdf_escape(it.get('size', 'N/A'))}</font>",
            styles["Normal"],
        )
        unit_para = Paragraph(f"Rs. {it['unit_price']}{disc_note}", styles["Normal"])
        item_rows.append([
            img_flow,
            details_para,
            unit_para,
            Paragraph(str(it["qty"]), styles["Normal"]),
            Paragraph(f"<b>Rs. {it['line_total']}</b>", styles["Normal"]),
        ])

    items_table = Table(item_rows, colWidths=[0.85 * inch, 3.15 * inch, 1.3 * inch, 0.6 * inch, 1.4 * inch])
    items_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#efefef")),
        ("LINEBELOW", (0, 0), (-1, 0), 1, colors.black),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, colors.HexColor("#dddddd")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (3, 0), (4, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(items_table)

    # Price Summary Table (Guaranteed Exact Match to Checkout & Order Total)
    elements.append(Paragraph("Payment Breakdown", section_header))
    pay_rows = [
        ["Original MRP Total", f"Rs. {pricing['mrp_total']}"],
        ["Product Discount", f"- Rs. {pricing['product_discount']}"],
        ["Selling Subtotal", f"Rs. {pricing['selling_subtotal']}"],
    ]
    if pricing.get("coupon_applied") and pricing.get("coupon_discount", 0) > 0:
        pay_rows.append([f"Coupon Discount ({pricing['coupon_applied']})", f"- Rs. {pricing['coupon_discount']}"])
    ship_val = pricing.get("shipping_charge", 0)
    pay_rows.append(["Shipping Charges", "FREE" if ship_val == 0 else f"Rs. {ship_val}"])
    tax_rate_pct = pricing.get("tax_rate_percent", 0)
    pay_rows.append([f"Applicable Taxes (GST {tax_rate_pct}%)", f"Rs. {pricing.get('tax_amount', 0)}"])
    if pricing.get("total_savings", 0) > 0:
        pay_rows.append(["Total Savings", f"Rs. {pricing['total_savings']}"])
    pay_rows.append([
        Paragraph("<b>Final Payable Amount</b>", styles["Normal"]),
        Paragraph(f"<b>Rs. {order['total']}</b>", styles["Normal"]),
    ])

    pay_table = Table(pay_rows, colWidths=[5.1 * inch, 2.2 * inch])
    pay_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LINEABOVE", (0, -1), (-1, -1), 1.5, colors.black),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f5f5f5")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    elements.append(pay_table)

    # Payment & Order Status Footer
    elements.append(Spacer(1, 0.18 * inch))
    refund_line = ""
    if order.get("refund"):
        refund_line = f"<br/><b>Refund Status:</b> {_pdf_escape(order['refund'].get('status', ''))} (Rs. {order['refund'].get('amount', 0)})"

    elements.append(Paragraph(
        f"<b>Payment Method:</b> {_pdf_escape(order.get('payment', 'Demo'))} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Payment Status:</b> {_pdf_escape(order.get('payment_status', 'Confirmed'))}<br/>"
        f"<b>Order Status:</b> {_pdf_escape(order.get('status', 'Confirmed'))}"
        f"{refund_line}",
        small_muted,
    ))
    elements.append(Spacer(1, 0.14 * inch))
    elements.append(Paragraph(
        "<i>Note: Lookify is an academic/demonstration AI fashion storefront. Payment and delivery estimates on this invoice are simulated.</i>",
        small_muted,
    ))

    doc.build(elements)
    buffer.seek(0)
    return buffer
