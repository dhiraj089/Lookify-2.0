import base64
import json
import os
import re
import shutil
import sys
import tempfile
import zlib

WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(WORKSPACE_ROOT, "Frontend")
if FRONTEND_DIR not in sys.path:
    sys.path.insert(0, FRONTEND_DIR)

import server as srv
import orders_service


def extract_pdf_text(pdf_bytes):
    texts = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\n?endstream", pdf_bytes, re.S):
        raw = match.group(1).strip()
        if raw.endswith(b"~>"):
            try:
                raw_a85 = base64.a85decode(raw[:-2], adobe=False)
                dec = zlib.decompress(raw_a85).decode("latin1", errors="ignore")
                texts.append(dec)
                continue
            except Exception:
                pass
        try:
            dec = zlib.decompress(raw).decode("latin1", errors="ignore")
            texts.append(dec)
        except Exception:
            texts.append(raw.decode("latin1", errors="ignore"))
    joined = "\n".join(texts)
    parts = re.findall(r"\(([^()]*)\)", joined)
    return " ".join(parts)


def run_tests():
    tmp_dir = tempfile.mkdtemp(prefix="lookify_p3_test_")
    orig_db = srv.DB_FILE
    orig_users = srv.USERS_FILE
    orig_carts = srv.CARTS_FILE
    orig_sessions = orders_service.CHECKOUT_SESSIONS_FILE

    try:
        srv.DB_FILE = os.path.join(tmp_dir, "orders.json")
        srv.USERS_FILE = os.path.join(tmp_dir, "users.json")
        srv.CARTS_FILE = os.path.join(tmp_dir, "carts.json")
        orders_service.CHECKOUT_SESSIONS_FILE = os.path.join(tmp_dir, "checkout_sessions.json")

        for p in (srv.DB_FILE, srv.USERS_FILE):
            with open(p, "w", encoding="utf-8") as f:
                json.dump([], f)
        with open(srv.CARTS_FILE, "w", encoding="utf-8") as f:
            json.dump({}, f)

        srv.app.config["TESTING"] = True
        client_a = srv.app.test_client()
        client_b = srv.app.test_client()
        anon = srv.app.test_client()

        # 1. Health check
        r = anon.get("/api/health")
        assert r.status_code == 200 and r.get_json()["api_version"] == "2.0-phase03", r.get_json()
        print("[PASS] 1. Health check api_version=2.0-phase03")

        # 2. Unauthenticated protection
        for ep in ("/api/addresses", "/api/orders", "/api/after-sales"):
            assert anon.get(ep).status_code == 401, ep
        assert anon.post("/api/checkout", json={"items": [{"id": "LKF-M-001", "size": "M", "qty": 1}]}).status_code == 401
        print("[PASS] 2. Unauthenticated endpoints return 401")

        # 3. Signup User A & User B
        r = client_a.post("/api/signup", json={"name": "User Alpha", "email": "alpha@test.local", "password": "password123"})
        assert r.status_code == 200 and r.get_json()["success"]
        r = client_b.post("/api/signup", json={"name": "User Beta", "email": "beta@test.local", "password": "password123"})
        assert r.status_code == 200 and r.get_json()["success"]
        print("[PASS] 3. Isolated test accounts created")

        # 4. Address validation & CRUD
        r = client_a.post("/api/addresses", json={"full_name": "A", "mobile": "123", "pincode": "012345"})
        assert r.status_code == 400
        addr1_payload = {
            "full_name": "User Alpha",
            "mobile": "+91 9876543210",
            "house_no": "Flat 402",
            "street": "Lokhandwala Complex",
            "locality": "Andheri West",
            "landmark": "Near Infinity Mall",
            "city": "Mumbai",
            "state": "Maharashtra",
            "pincode": "400053",
            "address_type": "Home",
            "is_default": True,
        }
        r = client_a.post("/api/addresses", json=addr1_payload)
        assert r.status_code == 201, r.get_json()
        addr1 = r.get_json()["address"]
        assert addr1["mobile"] == "9876543210" and addr1["is_default"] is True

        addr2_payload = dict(addr1_payload, house_no="Suite 9", city="Jaipur", state="Rajasthan", pincode="302001", address_type="Work", is_default=False)
        r = client_a.post("/api/addresses", json=addr2_payload)
        assert r.status_code == 201
        addr2 = r.get_json()["address"]

        r = client_a.post(f"/api/addresses/{addr2['id']}/default")
        assert r.status_code == 200 and any(a["id"] == addr2["id"] and a["is_default"] for a in r.get_json()["addresses"])
        r = client_a.put(f"/api/addresses/{addr1['id']}", json=dict(addr1_payload, landmark="Opp Metro", is_default=True))
        assert r.status_code == 200 and r.get_json()["address"]["landmark"] == "Opp Metro"
        assert client_b.delete(f"/api/addresses/{addr1['id']}").status_code == 404
        assert client_a.delete(f"/api/addresses/{addr2['id']}").status_code == 200
        print("[PASS] 4. Address CRUD, validation, default switch, and cross-user isolation")

        # 5. Delivery PIN serviceability
        assert anon.get("/api/delivery/check?pincode=012345").status_code == 400
        d_unserv = anon.get("/api/delivery/check?pincode=900001&subtotal=1000").get_json()
        assert d_unserv["valid"] is True and d_unserv["serviceable"] is False
        d_metro = anon.get("/api/delivery/check?pincode=400053&subtotal=999").get_json()
        assert d_metro["serviceable"] is True and d_metro["shipping_charge"] == 79 and d_metro["free_delivery_eligible"] is False and d_metro["cod_available"] is True
        d_free = anon.get("/api/delivery/check?pincode=400053&subtotal=2499").get_json()
        assert d_free["free_delivery_eligible"] is True and d_free["shipping_charge"] == 0
        d_remote = anon.get("/api/delivery/check?pincode=194101&subtotal=2000").get_json()
        assert d_remote["serviceable"] is True and d_remote["cod_available"] is False
        print("[PASS] 5. Delivery PIN serviceability rules verified")

        # 6. Catalog validation on checkout/init
        assert client_a.post("/api/init_checkout", json={"items": [{"id": "BAD-ID", "size": "M", "qty": 1}]}).status_code == 400
        assert client_a.post("/api/init_checkout", json={"items": [{"id": "LKF-M-001", "size": "ZZ", "qty": 1}]}).status_code == 400
        assert client_a.post("/api/init_checkout", json={"items": [{"id": "LKF-M-001", "size": "M", "qty": 0}]}).status_code == 400
        assert client_a.post("/api/init_checkout", json={"items": [{"id": "LKF-M-001", "size": "M", "qty": 99}]}).status_code == 400
        print("[PASS] 6. Invalid product, size, and quantity rejected with 400")

        # 7. Cart + Buy Now separation & price consistency (Cart == Quote == Order == PDF Invoice)
        r = client_a.post("/api/cart/add", json={"id": "LKF-M-002", "size": "M", "qty": 1, "pincode": "400053"})
        assert r.status_code == 200
        r = client_a.post("/api/cart/add", json={"id": "LKF-A-001", "size": "One Size", "qty": 1, "pincode": "400053"})
        assert r.status_code == 200
        cart_data = r.get_json()
        cart_total = cart_data["total"]

        r_bn = client_a.post("/api/init_checkout", json={"mode": "buy_now", "items": [{"id": "LKF-M-001", "size": "L", "qty": 1}], "pincode": "400053"})
        assert r_bn.status_code == 200
        bn_meta = r_bn.get_json()
        bn_token = bn_meta["token"]

        r_fail = client_a.post("/api/checkout", json={
            "checkout_token": bn_token,
            "idempotency_key": bn_meta["idempotency_key"],
            "address_id": addr1["id"],
            "payment_type": "upi_id",
            "payment_detail": "fail@upi",
        })
        assert r_fail.status_code == 402
        assert len(client_a.get("/api/orders").get_json()) == 0

        r_ok = client_a.post("/api/checkout", json={
            "checkout_token": bn_token,
            "idempotency_key": bn_meta["idempotency_key"],
            "address_id": addr1["id"],
            "payment_type": "upi_id",
            "payment_detail": "alpha@upi",
            "total": 1,
            "items": [{"id": "LKF-M-001", "size": "L", "qty": 1, "price": 1}],
        })
        assert r_ok.status_code == 201, r_ok.get_json()
        bn_order = r_ok.get_json()["order"]
        expected_bn_total = 2499 + round(2499 * 0.05)
        assert bn_order["total"] == expected_bn_total, (bn_order["total"], expected_bn_total)

        post_bn_cart = client_a.get("/api/cart?pincode=400053").get_json()
        assert post_bn_cart["item_count"] == 2 and post_bn_cart["total"] == cart_total

        r_dup = client_a.post("/api/checkout", json={
            "checkout_token": bn_token,
            "idempotency_key": bn_meta["idempotency_key"],
            "address_id": addr1["id"],
            "payment_type": "upi_qr",
        })
        assert r_dup.status_code == 409 and r_dup.get_json()["duplicate"] is True
        print("[PASS] 7. Buy Now preserved cart, tampered price ignored, 402 failure safe, 409 duplicate prevented")

        # 8. Cart checkout (selective clearing) & coupons
        r_full_q = client_a.post("/api/checkout/quote", json={"items": post_bn_cart["items"], "pincode": "400053"})
        assert r_full_q.get_json()["pricing"]["final_total"] == cart_total

        r_coup = client_a.post("/api/checkout/quote", json={"items": [{"id": "LKF-M-001", "size": "M", "qty": 1}], "pincode": "400053", "coupon_code": "LOOKIFY10"})
        cp = r_coup.get_json()["pricing"]
        assert cp["coupon_applied"] == "LOOKIFY10" and cp["coupon_discount"] == 250

        r_cinit = client_a.post("/api/init_checkout", json={"mode": "cart", "items": [{"id": "LKF-M-002", "size": "M", "qty": 1}], "pincode": "400053"})
        c_tok = r_cinit.get_json()["token"]
        c_idem = r_cinit.get_json()["idempotency_key"]
        r_cplace = client_a.post("/api/checkout", json={
            "checkout_token": c_tok,
            "idempotency_key": c_idem,
            "address_id": addr1["id"],
            "payment_type": "cod",
        })
        assert r_cplace.status_code == 201, r_cplace.get_json()
        cart_order = r_cplace.get_json()["order"]
        assert cart_order["total"] == 999 + 79 + 50, cart_order["total"]

        after_cart = client_a.get("/api/cart").get_json()
        assert len(after_cart["items"]) == 1 and after_cart["items"][0]["id"] == "LKF-A-001"
        print("[PASS] 8. Cart price consistency, coupons, COD, and selective cart clearing verified")

        # 9. PDF invoice generation & exact total verification
        r_inv = client_a.get(f"/api/orders/{bn_order['order_id']}/invoice")
        assert r_inv.status_code == 200 and r_inv.mimetype == "application/pdf"
        pdf_txt = extract_pdf_text(r_inv.data)
        assert f"Rs. {expected_bn_total}" in pdf_txt and bn_order["order_id"] in pdf_txt, pdf_txt[:400]
        print("[PASS] 9. PDF invoice generated and matches checkout/order total identically")

        # 10. Cross-user authorization checks (403)
        oid = bn_order["order_id"]
        assert client_b.get(f"/api/orders/{oid}").status_code == 403
        assert client_b.get(f"/api/orders/{oid}/invoice").status_code == 403
        assert client_b.post(f"/api/orders/{oid}/cancel", json={"reason": "Test"}).status_code == 403
        assert client_b.post(f"/api/orders/{oid}/return", json={"item_id": "LKF-M-001", "item_size": "L", "reason": "Test"}).status_code == 403
        assert client_b.post(f"/api/orders/{oid}/exchange", json={"item_id": "LKF-M-001", "item_size": "L", "new_size": "M", "reason": "Test"}).status_code == 403
        print("[PASS] 10. Cross-user access blocked with 403 across order, invoice, cancel, return, exchange")

        # 11. Cancellation eligibility & dev simulator protection
        r_can = client_a.post(f"/api/orders/{cart_order['order_id']}/cancel", json={"reason": "Ordered by mistake"})
        assert r_can.status_code == 200
        can_ord = r_can.get_json()["order"]
        assert can_ord["status"] == "Cancelled" and "No Refund Required" in can_ord["refund"]["status"]

        dev_key = orders_service.get_local_dev_sim_key()
        assert client_a.post(f"/api/dev/orders/{oid}/advance", json={"dev_key": "wrong"}).status_code == 403
        assert client_a.post(f"/api/dev/orders/{cart_order['order_id']}/advance", headers={"X-Lookify-Dev-Key": dev_key}, json={}).status_code == 400
        print("[PASS] 11. Order cancellation, simulated refund, and dev simulator protection verified")

        # 12. Tracking stages, Shipped cancel block, Return/Exchange rules & persistence
        assert client_a.post(f"/api/orders/{oid}/return", json={"item_id": "LKF-M-001", "item_size": "L", "reason": "Size issue"}).status_code == 400
        client_a.post(f"/api/dev/orders/{oid}/advance", headers={"X-Lookify-Dev-Key": dev_key}, json={})
        client_a.post(f"/api/dev/orders/{oid}/advance", headers={"X-Lookify-Dev-Key": dev_key}, json={})
        assert client_a.post(f"/api/orders/{oid}/cancel", json={"reason": "Too late"}).status_code == 400
        r_deliv = client_a.post(f"/api/dev/orders/{oid}/advance", headers={"X-Lookify-Dev-Key": dev_key}, json={"target_stage": "Delivered"})
        assert r_deliv.status_code == 200 and r_deliv.get_json()["order"]["status"] == "Delivered"

        assert client_a.post(f"/api/orders/{oid}/exchange", json={"item_id": "LKF-M-001", "item_size": "L", "new_size": "L", "reason": "Fit"}).status_code == 400
        assert client_a.post(f"/api/orders/{oid}/exchange", json={"item_id": "LKF-M-001", "item_size": "L", "new_size": "ZZ", "reason": "Fit"}).status_code == 400
        r_exc = client_a.post(f"/api/orders/{oid}/exchange", json={"item_id": "LKF-M-001", "item_size": "L", "new_size": "XL", "reason": "Need larger size"})
        assert r_exc.status_code == 200 and r_exc.get_json()["exchange_request"]["new_size"] == "XL"

        r_acc_init = client_a.post("/api/init_checkout", json={"mode": "cart", "items": [{"id": "LKF-A-001", "size": "One Size", "qty": 1}], "pincode": "400053"})
        r_acc_ord = client_a.post("/api/checkout", json={
            "checkout_token": r_acc_init.get_json()["token"],
            "idempotency_key": r_acc_init.get_json()["idempotency_key"],
            "address_id": addr1["id"],
            "payment_type": "upi_qr",
        })
        acc_oid = r_acc_ord.get_json()["order_id"]
        client_a.post(f"/api/dev/orders/{acc_oid}/advance", headers={"X-Lookify-Dev-Key": dev_key}, json={"target_stage": "Delivered"})
        assert client_a.post(f"/api/orders/{acc_oid}/return", json={"item_id": "LKF-A-001", "item_size": "One Size", "reason": "Changed mind"}).status_code == 400

        r_as = client_a.get("/api/after-sales")
        assert r_as.status_code == 200 and len(r_as.get_json()["records"]) >= 2
        print("[PASS] 12. Tracking stages, Shipped cancel block, Return/Exchange rules & persistence verified")

        print("\nALL 12 AUTOMATED BACKEND TEST SUITES PASSED!")
    finally:
        srv.DB_FILE = orig_db
        srv.USERS_FILE = orig_users
        srv.CARTS_FILE = orig_carts
        orders_service.CHECKOUT_SESSIONS_FILE = orig_sessions
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
