import os
import sys
import json
import urllib.parse
import requests
import streamlit as st

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "Frontend")
if FRONTEND_DIR not in sys.path:
    sys.path.insert(0, FRONTEND_DIR)

import catalog as catalog_service
import orders_service
import studio_config

FLASK_INTERNAL_URL = studio_config.get_flask_internal_url()
FLASK_PUBLIC_URL = studio_config.get_flask_public_url()

# ---------------- PAGE ----------------
st.set_page_config(
    page_title="Lookify – Your Cart",
    page_icon=studio_config.get_page_icon(),
    layout="wide"
)

# ---------------- SESSION STATE ----------------
if "cart" not in st.session_state:
    st.session_state.cart = []
if "cart_id" not in st.session_state:
    st.session_state.cart_id = ""
if "delivery_pincode" not in st.session_state:
    st.session_state.delivery_pincode = ""
if "tryon_item" not in st.session_state:
    st.session_state.tryon_item = None


def normalize_img_for_streamlit(img_path):
    if not img_path:
        return ""
    s = str(img_path).strip()
    if s.startswith("http://") or s.startswith("https://"):
        return s
    if s.startswith("/"):
        return s
    if os.path.exists(s):
        return s
    return f"/{s.lstrip('./')}"


def normalize_cart_item(raw):
    pid = str(raw.get("id") or raw.get("product_id") or "").strip()
    cat_item = catalog_service.get_product_by_id(pid) if pid else None
    if not cat_item and (raw.get("image") or raw.get("img")):
        cat_item = catalog_service.get_product_by_image_path(raw.get("image") or raw.get("img"))

    if cat_item:
        img_url = normalize_img_for_streamlit(cat_item["image"])
        return {
            "id": cat_item["id"],
            "name": cat_item["name"],
            "price": int(cat_item["price"]),
            "image": img_url,
            "img": img_url,
            "size": str(raw.get("size") or cat_item.get("default_size") or "M"),
            "qty": max(1, int(raw.get("qty", 1) or 1)),
            "category": cat_item.get("articleType", "Fashion"),
            "tryon_supported": bool(cat_item.get("tryon_supported", False)),
        }

    img_url = normalize_img_for_streamlit(raw.get("image") or raw.get("img") or "")
    name = str(raw.get("name") or raw.get("productDisplayName") or "Lookify Item")
    return {
        "id": pid or name,
        "name": name,
        "price": int(round(float(raw.get("price", 0) or 0))),
        "image": img_url,
        "img": img_url,
        "size": str(raw.get("size") or "M"),
        "qty": max(1, int(raw.get("qty", 1) or 1)),
        "category": str(raw.get("category") or "Fashion"),
        "tryon_supported": bool(raw.get("tryon_supported", True)),
    }


def merge_into_local_cart(items):
    for raw in items:
        item = normalize_cart_item(raw)
        exists = False
        for existing in st.session_state.cart:
            if existing.get("id", existing.get("name")) == item["id"] and existing.get("size") == item["size"]:
                existing["qty"] = min(20, int(existing.get("qty", 1)) + int(item["qty"]))
                exists = True
                break
        if not exists:
            st.session_state.cart.append(item)


def sync_from_flask_cart(cart_id):
    if not cart_id:
        return False
    try:
        res = requests.get(f"{FLASK_INTERNAL_URL}/api/cart", params={"cart_id": cart_id}, timeout=4)
        if res.status_code == 200:
            data = res.json()
            st.session_state.cart_id = data.get("cart_id", cart_id)
            st.session_state.cart = [normalize_cart_item(it) for it in data.get("items", [])]
            return True
    except Exception as e:
        print(f"Error syncing from Flask cart: {e}")
    return False


def sync_qty_to_flask(item_id, size, qty):
    if not st.session_state.cart_id:
        return
    try:
        requests.put(
            f"{FLASK_INTERNAL_URL}/api/cart/update",
            json={"cart_id": st.session_state.cart_id, "id": item_id, "size": size, "qty": qty},
            timeout=4,
        )
    except Exception:
        pass


def sync_remove_to_flask(item_id, size):
    if not st.session_state.cart_id:
        return
    try:
        requests.post(
            f"{FLASK_INTERNAL_URL}/api/cart/remove",
            json={"cart_id": st.session_state.cart_id, "id": item_id, "size": size},
            timeout=4,
        )
    except Exception:
        pass


# ---------------- QUERY PARAMS & UNIFIED CART HANDOFF ----------------
try:
    params = st.query_params
    incoming_cart_id = params.get("cart_id")
    if incoming_cart_id:
        st.session_state.cart_id = str(incoming_cart_id)
        sync_from_flask_cart(st.session_state.cart_id)

    incoming_pin = params.get("pincode")
    if incoming_pin and orders_service.PINCODE_REGEX.match(str(incoming_pin).strip()):
        st.session_state.delivery_pincode = str(incoming_pin).strip()

    token = params.get("token")
    if token and not st.session_state.cart:
        res = requests.get(f"{FLASK_INTERNAL_URL}/api/get_cart/{token}", timeout=5)
        if res.status_code == 200:
            restored_data = res.json()
            raw_items = restored_data if isinstance(restored_data, list) else restored_data.get("cart", [])
            merge_into_local_cart(raw_items)
            if raw_items:
                st.toast("🛒 Cart restored from previous session!")

    # Legacy multi-item handoff
    if "add_items" in params:
        new_items = json.loads(params.get("add_items"))
        if st.session_state.cart_id:
            try:
                requests.post(
                    f"{FLASK_INTERNAL_URL}/api/cart/add",
                    json={"cart_id": st.session_state.cart_id, "items": new_items},
                    timeout=4,
                )
                sync_from_flask_cart(st.session_state.cart_id)
            except Exception:
                merge_into_local_cart(new_items)
        else:
            merge_into_local_cart(new_items)
        st.toast(f"✅ Added {len(new_items)} item(s) to Cart!")
        st.query_params.clear()
        if st.session_state.cart_id:
            st.query_params["cart_id"] = st.session_state.cart_id
        st.rerun()

    # Legacy single-item handoff
    elif "add_item" in params:
        raw_single = {
            "id": params.get("id", ""),
            "name": params.get("name", "Unknown Item"),
            "price": float(params.get("price", 0)),
            "image": params.get("image", ""),
            "size": params.get("size", "M"),
            "qty": int(params.get("qty", 1) or 1),
            "category": params.get("category", ""),
        }
        if st.session_state.cart_id:
            try:
                requests.post(
                    f"{FLASK_INTERNAL_URL}/api/cart/add",
                    json={"cart_id": st.session_state.cart_id, **raw_single},
                    timeout=4,
                )
                sync_from_flask_cart(st.session_state.cart_id)
            except Exception:
                merge_into_local_cart([raw_single])
        else:
            merge_into_local_cart([raw_single])
        st.toast(f"✅ Added {raw_single['name']} to Cart!")
        st.query_params.clear()
        if st.session_state.cart_id:
            st.query_params["cart_id"] = st.session_state.cart_id
        st.rerun()
except Exception as e:
    st.error(f"Error processing cart updates: {e}")

# Ensure qty and id exist on all items
for item in st.session_state.cart:
    if "qty" not in item:
        item["qty"] = 1
    if "id" not in item:
        item["id"] = item.get("name", "item")

# ---------------- CSS & BRANDING ----------------
st.markdown("""
<style>
[data-testid="stToolbar"], header, footer {
    visibility: hidden;
    height: 0px;
}
html, body, [data-testid="stApp"] {
    background: #000;
    color: #fff;
    font-family: 'Montserrat', sans-serif;
}
.main .block-container {
    padding-top: 0rem !important;
}
.logo-container {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    width: 100%;
    cursor: pointer;
    transition: transform 0.3s;
    text-decoration: none;
    margin-top: -30px;
    margin-bottom: 1rem;
}
.logo-container:hover {
    transform: scale(1.05);
}
.logo-main {
    font-size: 38px;
    font-family: 'Montserrat', sans-serif;
    font-weight: 900;
    font-style: italic;
    letter-spacing: -2px;
    text-transform: uppercase;
    color: #fff;
    text-shadow: 0 0 10px rgba(0, 0, 0, 0.5);
    position: relative;
    z-index: 2;
    display: inline-block;
}
.logo-main::after {
    content: '';
    position: absolute;
    top: 55%;
    left: -5%;
    width: 110%;
    height: 3px;
    background: repeating-linear-gradient(90deg, #E84A27 0, #E84A27 12px, transparent 12px, transparent 24px);
    transform: translateY(-50%) rotate(-3deg);
    z-index: 3;
    pointer-events: none;
}
.logo-main::before {
    content: '';
    position: absolute;
    right: 1px;
    top: 55%;
    width: 3px;
    height: 25px;
    background: #E84A27;
    transform: rotate(15deg);
    z-index: 3;
}
.cart-container {
    max-width: 1200px;
    margin: 30px auto 90px;
    padding: 0 40px;
}
.cart-title {
    text-align: center;
    font-size: 32px;
    margin-bottom: 36px;
}
.cart-card {
    background: #111;
    border: 1px solid #222;
    padding: 18px;
    border-radius: 16px;
    text-align: center;
    margin-bottom: 24px;
}
.cart-card img {
    width: 100%;
    border-radius: 12px;
    margin-bottom: 10px;
}
.stButton button {
    color: black !important;
}
</style>
""", unsafe_allow_html=True)

st.markdown(studio_config.get_studio_common_css(), unsafe_allow_html=True)
st.markdown(
    studio_config.get_studio_nav_html("cart", cart_id=st.session_state.get("cart_id", "")),
    unsafe_allow_html=True,
)

# ---------------- CART CONTENT ----------------
st.markdown("<div class='cart-container'>", unsafe_allow_html=True)
st.markdown("<h1 class='cart-title'>🛒 Your Shopping Cart</h1>", unsafe_allow_html=True)

if not st.session_state.cart:
    st.markdown(
        "<p style='opacity:0.65;text-align:center;margin-bottom:24px;'>Your cart is currently empty.</p>",
        unsafe_allow_html=True,
    )
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(
            f"<div style='text-align:right;'><a href='{FLASK_PUBLIC_URL}/index.html#search-section' "
            f"style='display:inline-block;padding:12px 26px;background:#fff;color:#000;font-weight:800;border-radius:8px;text-decoration:none;'>Continue Shopping</a></div>",
            unsafe_allow_html=True,
        )
    with c2:
        if st.button("Open Visual Search"):
            st.switch_page("app.py")
else:
    cols = st.columns(min(4, max(1, len(st.session_state.cart))))
    grand_total = 0
    total_qty = 0

    for i, item in enumerate(st.session_state.cart):
        with cols[i % len(cols)]:
            st.markdown("<div class='cart-card'>", unsafe_allow_html=True)

            img_src = item.get("img") or item.get("image")
            resolved_img = studio_config.resolve_local_image_path(str(img_src or ""))
            if resolved_img and (str(resolved_img).startswith("http") or os.path.exists(str(resolved_img))):
                st.image(resolved_img, width="stretch")
            else:
                st.info("Image unavailable locally")

            pid = item.get("id") or item.get("name")
            detail_url = f"{FLASK_PUBLIC_URL}/product.html?id={urllib.parse.quote(str(pid))}"
            st.markdown(
                f"<h3 style='font-size:16px;margin:8px 0 4px;'><a href='{detail_url}' target='_self' style='color:#fff;text-decoration:none;'>{item['name']}</a></h3>",
                unsafe_allow_html=True,
            )
            st.markdown(f"<p style='color:#999;font-size:13px;'>Size: {item['size']}</p>", unsafe_allow_html=True)

            # -------- QUANTITY --------
            q1, q2, q3 = st.columns([1, 2, 1])
            with q1:
                if st.button("➖", key=f"dec_{i}") and item["qty"] > 1:
                    item["qty"] -= 1
                    sync_qty_to_flask(pid, item["size"], item["qty"])
                    st.rerun()

            with q2:
                st.markdown(
                    f"<p style='text-align:center;margin-top:6px;'>Qty: {item['qty']}</p>",
                    unsafe_allow_html=True,
                )

            with q3:
                if st.button("➕", key=f"inc_{i}") and item["qty"] < 20:
                    item["qty"] += 1
                    sync_qty_to_flask(pid, item["size"], item["qty"])
                    st.rerun()

            total_price = int(item["price"]) * int(item["qty"])
            grand_total += total_price
            total_qty += int(item["qty"])

            st.markdown(f"<h4 style='margin:8px 0;'>₹{total_price:,}</h4>", unsafe_allow_html=True)

            if item.get("tryon_supported", True):
                if st.button("🪄 Virtual Try-On", key=f"tryon_{i}", width="stretch"):
                    st.session_state.tryon_item = item
                    st.switch_page("pages/tryon.py")

            if st.button("🗑️ Remove", key=f"del_{i}", width="stretch"):
                sync_remove_to_flask(pid, item["size"])
                st.session_state.cart.pop(i)
                st.rerun()

            st.markdown("</div>", unsafe_allow_html=True)

    # ---------------- TOTAL + CHECKOUT ----------------
    cart_for_checkout = []
    for item in st.session_state.cart:
        cart_for_checkout.append({
            "id": item.get("id", item["name"]),
            "name": item["name"],
            "price": int(item["price"]),
            "original_price": int(item.get("original_price") or item["price"]),
            "qty": int(item["qty"]),
            "size": item["size"],
            "image": item.get("image") or item.get("img"),
        })

    quote = orders_service.calculate_order_pricing(
        cart_for_checkout,
        pincode=st.session_state.delivery_pincode or None,
    )
    pricing = quote["pricing"]
    ship_txt = "Free" if pricing["shipping_charge"] == 0 else f"₹{pricing['shipping_charge']:,}"

    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown(
        f"<p style='text-align:center;color:#aaa;'>Items: {total_qty} · Subtotal: ₹{pricing['selling_subtotal']:,} · Shipping: {ship_txt} · GST ({pricing['tax_rate_percent']}%): ₹{pricing['tax_amount']:,}</p>"
        f"<h2 style='text-align:center;'>Total Amount: ₹{pricing['final_total']:,}</h2>",
        unsafe_allow_html=True,
    )

    checkoutUrl = "#"
    token = None
    try:
        res = requests.post(
            f"{FLASK_INTERNAL_URL}/api/init_checkout",
            json={
                "mode": "cart",
                "cart": cart_for_checkout,
                "cart_id": st.session_state.cart_id or None,
                "pincode": st.session_state.delivery_pincode or None,
            },
            timeout=5,
        )
        if res.status_code == 200:
            token = res.json().get("token")
            checkoutUrl = f"{FLASK_PUBLIC_URL}/payment.html?token={token}"
        else:
            st.error("Failed to connect to checkout server.")
    except Exception as e:
        st.error(f"Error connecting to checkout: {e}")

    first_seed = st.session_state.cart[0].get("id") or st.session_state.cart[0]["name"]
    sug_params = {"seed": first_seed}
    if token:
        sug_params["token"] = token
    if st.session_state.cart_id:
        sug_params["cart_id"] = st.session_state.cart_id
    suggestionUrl = f"{FLASK_PUBLIC_URL}/suggestions.html?{urllib.parse.urlencode(sug_params)}"

    st.markdown(f"""
        <div style="text-align: center; margin-top: 20px;">
            <a href="{checkoutUrl}" target="_self">
                <button style="
                    background: #fff;
                    color: #000;
                    border: none;
                    padding: 15px 40px;
                    font-size: 1.1rem;
                    font-weight: 800;
                    border-radius: 8px;
                    cursor: pointer;
                    margin-bottom: 16px;
                    letter-spacing: 1px;
                ">
                    🛍️ PROCEED TO CHECKOUT
                </button>
            </a>
            <br>
            <div style="display:flex;justify-content:center;gap:14px;flex-wrap:wrap;margin-top:8px;">
                <a href="{suggestionUrl}" target="_self">
                    <button style="
                        background: transparent;
                        color: #fff;
                        border: 1px solid #444;
                        padding: 10px 26px;
                        font-size: 0.85rem;
                        font-weight: 600;
                        border-radius: 30px;
                        cursor: pointer;
                        letter-spacing: 1px;
                    ">
                        ✨ COMPLETE YOUR LOOK
                    </button>
                </a>
                <a href="{FLASK_PUBLIC_URL}/index.html" target="_self">
                    <button style="
                        background: transparent;
                        color: #aaa;
                        border: 1px solid #333;
                        padding: 10px 26px;
                        font-size: 0.85rem;
                        font-weight: 600;
                        border-radius: 30px;
                        cursor: pointer;
                        letter-spacing: 1px;
                    ">
                        ← CONTINUE SHOPPING
                    </button>
                </a>
            </div>
        </div>
    """, unsafe_allow_html=True)

st.markdown("</div>", unsafe_allow_html=True)
st.markdown(studio_config.get_studio_footer_html(), unsafe_allow_html=True)
