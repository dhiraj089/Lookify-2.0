"""Shared configuration, responsive CSS, and image resolution helpers for Lookify Streamlit AI Studio."""

from __future__ import annotations

import os
import urllib.parse
import streamlit as st

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, "Frontend")
ICONS_DIR = os.path.join(FRONTEND_DIR, "assets", "icons")

DEVELOPER_NAME = "Dhiraj Jadhav"
DEVELOPER_PORTFOLIO_URL = "https://dhirajjadhavportfolio.vercel.app/"


def is_unified_origin() -> bool:
    return os.getenv("LOOKIFY_UNIFIED_ORIGIN", "true").strip().lower() in {"1", "true", "yes"}


def get_flask_internal_url() -> str:
    default_url = "http://127.0.0.1:8001" if is_unified_origin() else "http://127.0.0.1:8000"
    return os.getenv("LOOKIFY_FLASK_INTERNAL_URL", default_url).strip().rstrip("/")


def get_studio_base_path() -> str:
    if is_unified_origin():
        prefix = os.getenv("LOOKIFY_STUDIO_URL", "/studio").strip()
        if prefix.startswith("/"):
            return prefix.rstrip("/") or "/studio"
        return "/studio"
    return ""


def get_flask_public_url() -> str:
    explicit = os.getenv("LOOKIFY_PUBLIC_URL")
    if explicit is not None and explicit.strip() != "":
        return explicit.strip().rstrip("/")

    if is_unified_origin():
        # Empty base produces root-relative paths (/index.html, /product.html, /payment.html)
        # so links always work over localhost, LAN IP, or HTTPS without port mismatches.
        return ""

    flask_port = os.getenv("FLASK_PORT", "8000").strip() or "8000"
    try:
        host_header = (st.context.headers.get("Host") or "").strip()
        if host_header:
            hostname = host_header.split(":")[0]
            proto = (st.context.headers.get("X-Forwarded-Proto") or "http").strip()
            return f"{proto}://{hostname}:{flask_port}"
    except Exception:
        pass
    return f"http://localhost:{flask_port}"


def get_page_icon() -> str:
    icon_path = os.path.join(ICONS_DIR, "icon-192x192.png")
    if os.path.exists(icon_path):
        return icon_path
    return "🖤"


def resolve_local_image_path(path_str: str) -> str:
    """Resolve web/HTTP/relative Lookify image paths to a local disk path when available."""
    if not isinstance(path_str, str):
        return path_str
    s = path_str.strip()
    if not s:
        return s

    if os.path.exists(s):
        return s

    rel = s
    if s.startswith("http://") or s.startswith("https://"):
        parsed = urllib.parse.urlparse(s)
        host = (parsed.hostname or "").lower()
        # Any Lookify local/LAN storefront path (/hoodie.jpg, /fashion-dataset/...)
        if parsed.path and (
            host in {"127.0.0.1", "localhost"}
            or parsed.path.startswith("/fashion-dataset/")
            or parsed.path.startswith("/demo-assets/")
            or os.path.exists(os.path.join(FRONTEND_DIR, parsed.path.lstrip("/").replace("/", os.sep)))
        ):
            rel = parsed.path
        else:
            return s

    stripped = rel.lstrip("/")
    if stripped.startswith("fashion-dataset/"):
        sub = stripped[len("fashion-dataset/"):].replace("/", os.sep)
        p1 = os.path.join(BASE_DIR, "fashion-dataset", sub)
        if os.path.exists(p1):
            return p1
        if sub.startswith("images" + os.sep):
            p2 = os.path.join(BASE_DIR, sub)
            if os.path.exists(p2):
                return p2

    if stripped.startswith("images/"):
        p_img = os.path.join(BASE_DIR, stripped.replace("/", os.sep))
        if os.path.exists(p_img):
            return p_img

    frontend_path = os.path.join(FRONTEND_DIR, stripped.replace("/", os.sep))
    if os.path.exists(frontend_path):
        return frontend_path

    root_path = os.path.join(BASE_DIR, stripped.replace("/", os.sep))
    if os.path.exists(root_path):
        return root_path

    return s


def get_studio_common_css() -> str:
    return """
<meta name="theme-color" content="#000000">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Lookify">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" sizes="180x180" href="/assets/icons/apple-touch-icon-180x180.png">
<style>
[data-testid="stToolbar"], [data-testid="stDecoration"], #MainMenu, footer {
    visibility: hidden !important;
    height: 0px !important;
}
/* Keep sidebar toggle visible on mobile while preserving clean dark header */
header[data-testid="stHeader"] {
    background: transparent !important;
}
html, body, [data-testid="stApp"] {
    background: #000000 !important;
    color: #ffffff !important;
    font-family: 'Montserrat', sans-serif !important;
    overflow-x: hidden !important;
}
.main .block-container {
    padding-top: calc(0.75rem + env(safe-area-inset-top)) !important;
    padding-bottom: calc(2rem + env(safe-area-inset-bottom)) !important;
    padding-left: max(1rem, env(safe-area-inset-left)) !important;
    padding-right: max(1rem, env(safe-area-inset-right)) !important;
}
.lkf-studio-header {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    margin-bottom: 1.25rem;
}
.lkf-studio-nav {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 8px;
    max-width: 100%;
}
.lkf-studio-pill {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-height: 36px;
    padding: 7px 14px;
    border-radius: 999px;
    border: 1px solid #2b2b2b;
    background: #0d0d0d;
    color: #e5e5e5 !important;
    text-decoration: none !important;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.9px;
    text-transform: uppercase;
    transition: border-color 0.2s ease, background 0.2s ease, color 0.2s ease;
}
.lkf-studio-pill:hover,
.lkf-studio-pill.active {
    border-color: #E84A27;
    background: rgba(232, 74, 39, 0.16);
    color: #ffffff !important;
}
.stButton button {
    min-height: 42px;
}
.lkf-studio-footer {
    margin-top: 3rem;
    padding: 26px 16px 20px;
    border-top: 1px solid #222222;
    text-align: center;
    color: #a3a3a3;
}
.lkf-studio-footer-brand {
    font-size: 16px;
    font-weight: 900;
    letter-spacing: 2.5px;
    color: #ffffff;
    text-transform: uppercase;
}
.lkf-studio-footer-copy {
    margin: 8px 0 0;
    font-size: 12px;
    color: #888888;
}
.lkf-studio-footer-credit {
    margin: 8px 0 0;
    font-size: 12px;
    letter-spacing: 0.8px;
    color: #a3a3a3;
}
.lkf-dev-link {
    color: #e5e5e5 !important;
    font-weight: 600;
    text-decoration: none !important;
    border-bottom: 1px solid rgba(255, 255, 255, 0.28);
    padding-bottom: 1px;
    transition: color 0.2s ease, border-color 0.2s ease;
}
.lkf-dev-link:hover,
.lkf-dev-link:focus-visible {
    color: #E84A27 !important;
    border-bottom-color: #E84A27 !important;
}
@media (max-width: 768px) {
    .main .block-container {
        padding-left: 0.85rem !important;
        padding-right: 0.85rem !important;
    }
    .logo-main {
        font-size: 28px !important;
    }
    h1 {
        font-size: 1.65rem !important;
        margin-bottom: 1.25rem !important;
    }
    .upload-area {
        padding: 1.75rem 1rem !important;
    }
    .cart-container {
        margin: 10px auto 50px !important;
        padding: 0 4px !important;
    }
    .cart-title {
        font-size: 24px !important;
        margin-bottom: 20px !important;
    }
    .lkf-studio-pill {
        font-size: 10px;
        padding: 6px 11px;
        min-height: 34px;
    }
}
@media (max-width: 420px) {
    .logo-main {
        font-size: 24px !important;
    }
}
</style>
"""


def get_studio_nav_html(active_page: str = "recommender", cart_id: str = "") -> str:
    flask_base = get_flask_public_url()
    studio_base = get_studio_base_path()

    home_url = f"{flask_base}/index.html"
    rec_url = f"{studio_base}/" if studio_base else "/"
    cart_url = f"{studio_base}/cart1" if studio_base else "/cart1"
    if cart_id:
        cart_url += f"?cart_id={urllib.parse.quote(str(cart_id))}"
    tryon_url = f"{studio_base}/tryon" if studio_base else "/tryon"
    chat_url = f"{flask_base}/chatbot.html"

    def cls(name: str) -> str:
        return "lkf-studio-pill active" if active_page == name else "lkf-studio-pill"

    return f"""
<div class="lkf-studio-header">
    <a href="{home_url}" target="_self" class="logo-container" style="margin-top:0;margin-bottom:4px;">
        <div class="logo-main">LOOKIFY</div>
    </a>
    <nav class="lkf-studio-nav" aria-label="Lookify Studio Navigation">
        <a href="{home_url}" target="_self" class="{cls('store')}">Storefront</a>
        <a href="{rec_url}" target="_self" class="{cls('recommender')}">Visual Search</a>
        <a href="{cart_url}" target="_self" class="{cls('cart')}">Cart</a>
        <a href="{tryon_url}" target="_self" class="{cls('tryon')}">Virtual Try-On</a>
        <a href="{chat_url}" target="_self" class="{cls('stylist')}">AI Stylist</a>
    </nav>
</div>
"""


def get_studio_footer_html() -> str:
    return f"""
<div class="lkf-studio-footer" role="contentinfo">
    <div class="lkf-studio-footer-brand">LOOKIFY</div>
    <p class="lkf-studio-footer-copy">© 2026 Lookify · AI Fashion Studio</p>
    <p class="lkf-studio-footer-credit">
        Developed by <a href="{DEVELOPER_PORTFOLIO_URL}" target="_blank" rel="noopener noreferrer" class="lkf-dev-link">{DEVELOPER_NAME}</a>
    </p>
</div>
"""
