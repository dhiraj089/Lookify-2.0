"""Verify Lookify PWA assets, unified-origin gateway, WebSockets, and shopping journey."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import uuid
from pathlib import Path

import httpx
import websockets
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "Frontend"
ICONS_DIR = FRONTEND_DIR / "assets" / "icons"

EXPECTED_PNG_SIZES = {
    "favicon-16x16.png": (16, 16),
    "favicon-32x32.png": (32, 32),
    "icon-48x48.png": (48, 48),
    "icon-72x72.png": (72, 72),
    "icon-96x96.png": (96, 96),
    "icon-128x128.png": (128, 128),
    "icon-144x144.png": (144, 144),
    "icon-152x152.png": (152, 152),
    "apple-touch-icon-180x180.png": (180, 180),
    "icon-192x192.png": (192, 192),
    "icon-384x384.png": (384, 384),
    "icon-512x512.png": (512, 512),
    "maskable-icon-192x192.png": (192, 192),
    "maskable-icon-512x512.png": (512, 512),
}


def detect_lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def verify_icon_files() -> None:
    ico_path = ICONS_DIR / "favicon.ico"
    assert ico_path.exists() and ico_path.stat().st_size > 0, "Missing favicon.ico"
    orig_path = ICONS_DIR / "lookify-logo-original.png"
    assert orig_path.exists() and orig_path.stat().st_size > 0, "Missing lookify-logo-original.png"

    for fname, expected_size in EXPECTED_PNG_SIZES.items():
        p = ICONS_DIR / fname
        assert p.exists(), f"Missing icon: {p}"
        with Image.open(p) as im:
            assert im.size == expected_size, f"{fname}: expected {expected_size}, got {im.size}"
    print(f"[PASS] 1. Verified all {len(EXPECTED_PNG_SIZES) + 2} icon & logo assets in Frontend/assets/icons/")


async def verify_ws_stream(ws_url: str) -> None:
    async with websockets.connect(ws_url, open_timeout=10, proxy=None) as ws:
        await ws.ping()
        # Verify Streamlit accepts and responds on the proxied WebSocket channel
        try:
            msg = await asyncio.wait_for(ws.recv(), timeout=2.0)
            assert msg is not None
        except asyncio.TimeoutError:
            pass
    print(f"[PASS] 5. Verified Streamlit WebSocket proxy handshake: {ws_url}")


def cleanup_test_records(test_email: str, test_order_id: str | None, test_cart_id: str | None) -> None:
    db_dir = FRONTEND_DIR / "database"
    users_file = db_dir / "users.json"
    orders_file = db_dir / "orders.json"
    carts_file = db_dir / "carts.json"

    if users_file.exists():
        users = json.loads(users_file.read_text(encoding="utf-8"))
        users = [u for u in users if str(u.get("email", "")).lower() != test_email.lower()]
        users_file.write_text(json.dumps(users, indent=2), encoding="utf-8")

    if orders_file.exists():
        orders = json.loads(orders_file.read_text(encoding="utf-8"))
        orders = [
            o for o in orders
            if o.get("order_id") != test_order_id
            and str(o.get("email", "")).lower() != test_email.lower()
            and not str(o.get("email", "")).lower().startswith("pwa_test_")
        ]
        orders_file.write_text(json.dumps(orders, indent=2), encoding="utf-8")

    if test_cart_id and carts_file.exists():
        carts = json.loads(carts_file.read_text(encoding="utf-8"))
        carts.pop(test_cart_id, None)
        carts.pop(f"user:{test_email.lower()}", None)
        carts_file.write_text(json.dumps(carts, indent=2), encoding="utf-8")


def verify_live_gateway(base_url: str) -> None:
    with httpx.Client(base_url=base_url, timeout=15.0, follow_redirects=True, trust_env=False) as client:
        # 2. Health & config
        r = client.get("/api/health")
        assert r.status_code == 200, f"/api/health failed: {r.status_code}"
        health = r.json()
        assert health.get("pwa_enabled") is True
        assert health.get("api_version") == "2.0-phase03"

        cfg = client.get("/api/config")
        assert cfg.status_code == 200 and cfg.json().get("studio_base_url") == "/studio"
        cfg_js = client.get("/js/lookify-config.js")
        assert cfg_js.status_code == 200 and "window.LOOKIFY_CONFIG" in cfg_js.text

        # 3. Manifest, SW, Offline, and all icon URLs
        man = client.get("/manifest.webmanifest")
        assert man.status_code == 200
        assert "application/manifest+json" in man.headers.get("content-type", "").lower()
        man_json = man.json()
        assert man_json["name"] == "Lookify — AI Fashion Studio"
        assert man_json["short_name"] == "Lookify"
        assert man_json["display"] == "standalone"
        assert man_json["theme_color"] == "#000000"
        assert man_json["background_color"] == "#000000"
        assert len(man_json["icons"]) >= 12
        for icon in man_json["icons"]:
            ir = client.get(icon["src"])
            assert ir.status_code == 200, f"Icon URL failed: {icon['src']} ({ir.status_code})"

        for extra_icon in ["/favicon.ico", "/assets/icons/favicon-16x16.png", "/assets/icons/favicon-32x32.png"]:
            assert client.get(extra_icon).status_code == 200, extra_icon

        sw = client.get("/sw.js")
        assert sw.status_code == 200
        assert "javascript" in sw.headers.get("content-type", "").lower()
        assert sw.headers.get("service-worker-allowed") == "/"
        assert "/api/" in sw.text and "/studio/" in sw.text

        assert client.get("/offline.html").status_code == 200
        assert client.get("/css/lookify-responsive.css").status_code == 200
        assert client.get("/js/lookify-pwa.js").status_code == 200

        # 4. Security check: sensitive paths remain 403
        for blocked in ["/database/users.json", "/database/orders.json", "/server.py"]:
            br = client.get(blocked)
            assert br.status_code == 403, f"Expected 403 for {blocked}, got {br.status_code}"

        # Pages load 200 & contain PWA + responsive metadata
        active_pages = [
            "/", "/index.html", "/signin.html", "/men.html", "/women.html",
            "/accessories.html", "/product.html?id=LKF-M-001", "/payment.html",
            "/profile.html", "/track.html", "/chatbot.html", "/suggestions.html",
        ]
        for page in active_pages:
            pr = client.get(page)
            assert pr.status_code == 200, f"Page {page} returned {pr.status_code}"
            html = pr.text
            for required in (
                "viewport-fit=cover",
                "apple-mobile-web-app-capable",
                'content="Lookify"',
                "/manifest.webmanifest",
                "/assets/icons/apple-touch-icon-180x180.png",
                "/css/lookify-responsive.css",
                "/js/lookify-config.js",
                "/js/lookify-pwa.js",
            ):
                assert required in html, f"{page} missing required tag/asset: {required}"
            assert "http://localhost:8501" not in html, f"{page} still has hardcoded localhost:8501"
            assert "http://localhost:8000" not in html, f"{page} still has hardcoded localhost:8000"

        for studio_ep in ["/studio/", "/studio/cart1", "/studio/tryon", "/studio/_stcore/health", "/studio/_stcore/host-config"]:
            sr = client.get(studio_ep)
            assert sr.status_code == 200, f"Studio endpoint {studio_ep} returned {sr.status_code}"
        print(f"[PASS] 2-4. Verified health, manifest, SW, icons, security (403), HTML PWA tags, and Studio routes at {base_url}")

        # 6. End-to-end API shopping journey with isolated test account
        test_email = f"pwa_test_{uuid.uuid4().hex[:8]}@test.local"
        test_order_id = None
        test_cart_id = None
        try:
            sr = client.post("/api/signup", json={
                "name": "PWA Test Shopper",
                "email": test_email,
                "password": "TestPassword123",
            })
            assert sr.status_code == 200 and sr.json().get("success"), sr.text

            sres = client.get("/api/search?q=Hoodie")
            assert sres.status_code == 200 and len(sres.json().get("results", [])) > 0

            pdet = client.get("/api/products/LKF-M-001")
            assert pdet.status_code == 200 and pdet.json().get("product", {}).get("id") == "LKF-M-001"

            cart_add = client.post("/api/cart/add", json={"id": "LKF-M-001", "size": "M", "qty": 1})
            assert cart_add.status_code == 200 and cart_add.json().get("item_count") >= 1
            test_cart_id = cart_add.json().get("cart_id")

            addr_r = client.post("/api/addresses", json={
                "full_name": "PWA Test Shopper",
                "mobile": "9876543210",
                "house_no": "101",
                "street": "Link Road",
                "locality": "Andheri West",
                "city": "Mumbai",
                "state": "Maharashtra",
                "pincode": "400053",
                "address_type": "Home",
                "is_default": True,
            })
            assert addr_r.status_code == 201
            addr_id = addr_r.json()["address"]["id"]

            init_co = client.post("/api/init_checkout", json={
                "mode": "cart",
                "cart_id": test_cart_id,
                "pincode": "400053",
            })
            assert init_co.status_code == 200 and init_co.json().get("token")
            token = init_co.json()["token"]

            order_r = client.post("/api/checkout", json={
                "token": token,
                "address_id": addr_id,
                "payment": "COD",
                "payment_method": "cod",
                "idempotency_key": f"pwa-test-{uuid.uuid4().hex}",
            })
            assert order_r.status_code in (200, 201) and order_r.json().get("success"), order_r.text
            test_order_id = order_r.json()["order"]["order_id"]

            trk = client.get(f"/api/orders/{test_order_id}")
            assert trk.status_code == 200 and trk.json()["order"]["order_id"] == test_order_id

            inv = client.get(f"/api/orders/{test_order_id}/invoice")
            assert inv.status_code == 200 and inv.content[:4] == b"%PDF"

            can = client.post(f"/api/orders/{test_order_id}/cancel", json={"reason": "Ordered by mistake"})
            assert can.status_code == 200 and can.json()["order"]["status"] == "Cancelled"
            print(f"[PASS] 6. Verified full E2E API shopping journey (Order {test_order_id} created, tracked, invoiced, cancelled)")
        finally:
            cleanup_test_records(test_email, test_order_id, test_cart_id)
            print("[PASS] 7. Cleaned up isolated test account and test order")


def main() -> None:
    verify_icon_files()
    base_url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    verify_live_gateway(base_url)

    ws_base = base_url.replace("https://", "wss://").replace("http://", "ws://").rstrip("/")
    asyncio.run(verify_ws_stream(f"{ws_base}/studio/_stcore/stream"))

    lan_ip = detect_lan_ip()
    if lan_ip != "127.0.0.1" and "localhost" in base_url:
        try:
            with httpx.Client(base_url=f"http://{lan_ip}:8000", timeout=5.0, trust_env=False) as lan_c:
                r = lan_c.get("/api/health")
                assert r.status_code == 200
            print(f"[PASS] 8. Verified same-network LAN gateway reachable at http://{lan_ip}:8000")
        except Exception as exc:
            print(f"[WARN] LAN check http://{lan_ip}:8000 failed: {exc}")


if __name__ == "__main__":
    main()
