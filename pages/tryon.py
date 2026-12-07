import streamlit as st
from gradio_client import Client, handle_file
import tempfile, os, sys
from dotenv import load_dotenv

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(PROJECT_ROOT, "Frontend")
if FRONTEND_DIR not in sys.path:
    sys.path.insert(0, FRONTEND_DIR)

import catalog as catalog_service
import studio_config

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

# ================= PAGE CONFIG =================
st.set_page_config(
    page_title="Lookify AI Studio | Try-On",
    page_icon=studio_config.get_page_icon(),
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ================= ITEM SELECTION (PRODUCT_ID + CART + CATALOG FALLBACK) =================
query_product_id = st.query_params.get("product_id")
if query_product_id:
    cat_prod = catalog_service.get_product_by_id(query_product_id)
    if cat_prod:
        st.session_state.tryon_item = {
            "id": cat_prod["id"],
            "name": cat_prod["name"],
            "price": cat_prod["price"],
            "size": cat_prod.get("default_size", "M"),
            "image": cat_prod["image"],
            "img": cat_prod["image"],
            "category": cat_prod.get("articleType", "Apparel"),
            "tryon_supported": bool(cat_prod.get("tryon_supported", True)),
        }

selected_item = st.session_state.get("tryon_item")

# Fallback if user refreshed or opened /tryon directly
if selected_item is None:
    if "cart" in st.session_state and len(st.session_state.cart) > 0:
        selected_item = st.session_state.cart[-1]
        st.session_state.tryon_item = selected_item
    else:
        tryon_catalog = [p for p in catalog_service.get_catalog()["products"] if p.get("tryon_supported")]
        if tryon_catalog:
            first_g = tryon_catalog[0]
            selected_item = {
                "id": first_g["id"],
                "name": first_g["name"],
                "price": first_g["price"],
                "size": first_g.get("default_size", "M"),
                "image": first_g["image"],
                "img": first_g["image"],
                "category": first_g.get("articleType", "Apparel"),
                "tryon_supported": True,
            }
            st.session_state.tryon_item = selected_item
        else:
            st.warning("🛒 Select an apparel item from the storefront or cart to begin Virtual Try-On.")
            st.markdown(studio_config.get_studio_footer_html(), unsafe_allow_html=True)
            st.stop()

selected_garment_path = selected_item.get("img") or selected_item.get("image")

# ================= CSS =================
st.markdown("""
<style>
#MainMenu, footer { visibility: hidden; }

html, body, [data-testid="stApp"] {
    background: radial-gradient(circle at top, #0b0b0b, #000000);
    color: white;
    font-family: 'Montserrat', sans-serif;
}

.main .block-container {
    max-width: 1300px;
    padding-top: 3rem;
}

h1 {
    text-align: center;
    font-size: 46px !important;
    font-weight: 900 !important;
    letter-spacing: 2px;
    margin-bottom: 2.5rem !important;
}

# .card {
#     background: #ffffff;
#     border-radius: 18px;
#     padding: 2rem;
#     color: black;
# }



.stButton button {
    background: white !important;
    color: black !important;
    font-weight: 700;
    border-radius: 12px;
    padding: 0.7rem 1.4rem;
}

[data-testid="stImage"] img {
    border-radius: 18px;
}
</style>
""", unsafe_allow_html=True)

# ================= TITLE =================
st.markdown("""
<style>
[data-testid="stToolbar"], header, footer {
    visibility: hidden;
    height: 0px;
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
    margin-bottom: 15px;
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
</style>
""", unsafe_allow_html=True)

st.markdown(studio_config.get_studio_common_css(), unsafe_allow_html=True)
st.markdown(
    studio_config.get_studio_nav_html("tryon", cart_id=st.session_state.get("cart_id", "")),
    unsafe_allow_html=True,
)
st.markdown("<h1 style='font-size:clamp(1.6rem,4vw,2.6rem);margin-bottom:1.5rem;'>AI Virtual Try-On Studio</h1>", unsafe_allow_html=True)

# ================= AI CLIENT (LAZY INIT) =================
@st.cache_resource
def get_client(hf_token=None):
    token_val = (hf_token or os.getenv("HF_TOKEN") or "").strip() or None
    if token_val and token_val.startswith("your_"):
        token_val = None
    return Client("yisol/IDM-VTON", token=token_val)

# ================= HELPERS =================
def resolve_local_path(path):
    """Resolve web/localhost/LAN URLs to local filesystem paths for IDM-VTON."""
    return studio_config.resolve_local_image_path(path)

def save_to_disk(file):
    if isinstance(file, str):
        return file
    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
        tmp.write(file.getvalue())
        return tmp.name

# ================= SIDEBAR =================
with st.sidebar:
    st.header("⚙️ Configuration")

    default_hf_token = os.getenv("HF_TOKEN", "").strip()
    if default_hf_token.startswith("your_"):
        default_hf_token = ""

    hf_token = st.text_input(
        "Hugging Face Token (Optional)",
        value=default_hf_token,
        type="password"
    )

    if hf_token:
        st.success("✅ Token Configured (Connects on Try-On)")
    else:
        st.info("ℹ️ Running in Guest Mode")

    st.divider()
    st.header("🧺 Selected Garment")
    resolved_preview = resolve_local_path(selected_garment_path)
    if resolved_preview and (str(resolved_preview).startswith("http") or os.path.exists(str(resolved_preview))):
        st.image(resolved_preview, width="stretch")
    else:
        st.warning("Garment image not found locally.")
    st.caption(f"{selected_item['name']} | Size: {selected_item['size']}")
    st.markdown(f"**₹{selected_item['price']}**")

# ================= MAIN UI (MOBILE-FIRST ACCESSIBLE) =================
tryon_catalog_items = [p for p in catalog_service.get_catalog()["products"] if p.get("tryon_supported")]
if tryon_catalog_items:
    garment_labels = [f"{p['name']} (₹{p['price']})" for p in tryon_catalog_items]
    cur_id = str(selected_item.get("id", ""))
    default_idx = next((idx for idx, p in enumerate(tryon_catalog_items) if str(p.get("id")) == cur_id), 0)
    chosen_label = st.selectbox("Select Garment for Try-On", garment_labels, index=default_idx)
    chosen_prod = tryon_catalog_items[garment_labels.index(chosen_label)]
    if str(chosen_prod.get("id")) != cur_id:
        selected_item = {
            "id": chosen_prod["id"],
            "name": chosen_prod["name"],
            "price": chosen_prod["price"],
            "size": chosen_prod.get("default_size", "M"),
            "image": chosen_prod["image"],
            "img": chosen_prod["image"],
            "category": chosen_prod.get("articleType", "Apparel"),
            "tryon_supported": True,
        }
        st.session_state.tryon_item = selected_item
        selected_garment_path = selected_item["image"]
        resolved_preview = resolve_local_path(selected_garment_path)

left, right = st.columns(2, gap="large")

with left:
    st.subheader("1. Your Photo & Garment")
    uploaded_person = st.file_uploader(
        "Upload Your Photo (Portrait / Front-Facing)",
        type=["jpg", "jpeg", "png"],
        key="tryon_person_upload",
    )
    with st.expander("📷 Or Take Photo with Camera"):
        cam_person = st.camera_input("Capture full/half-body photo", key="tryon_person_cam")
    person_img = uploaded_person or cam_person

    st.markdown("<div class='upload-box'>", unsafe_allow_html=True)

    if person_img:
        st.image(person_img, caption="Your Photo", width="stretch")

    if resolved_preview and (str(resolved_preview).startswith("http") or os.path.exists(str(resolved_preview))):
        st.image(
            resolved_preview,
            caption=f"Garment: {selected_item['name']} (₹{selected_item['price']})",
            width="stretch"
        )
    else:
        st.warning("Garment preview image is unavailable locally.")

    st.markdown("</div>", unsafe_allow_html=True)

with right:
    st.subheader("2. AI Transformation")
    st.markdown("<div class='card'>", unsafe_allow_html=True)

    if st.button("🪄 Try-On", width="stretch"):
        if not person_img:
            st.warning("Upload a person image first")
        else:
            g_path = resolve_local_path(selected_garment_path)
            if not (isinstance(g_path, str) and (os.path.exists(g_path) or (g_path.startswith("http") and "127.0.0.1" not in g_path and "localhost" not in g_path))):
                st.error("Garment image file could not be found locally to send to IDM-VTON. Please select an item with an available image.")
            else:
                with st.spinner("Connecting to Hugging Face IDM-VTON and stitching your look…"):
                    p_path = save_to_disk(person_img)
                    try:
                        client = get_client(hf_token or None)
                        result = client.predict(
                            dict={
                                "background": handle_file(p_path),
                                "layers": [],
                                "composite": None
                            },
                            garm_img=handle_file(g_path),
                            garment_des="a fashion garment",
                            is_checked=True,
                            is_checked_crop=False,
                            denoise_steps=30,
                            seed=42,
                            api_name="/tryon"
                        )

                        if result:
                            st.image(
                                result[0],
                                caption="✨ Lookify Result",
                                width="stretch"
                            )
                            st.success("Transformation Complete")
                            st.balloons()
                        else:
                            st.error("AI returned empty output")

                    except Exception as e:
                        st.error(
                            f"Virtual Try-On service (yisol/IDM-VTON on Hugging Face) is currently unavailable or rate-limited: {e}"
                        )

                    finally:
                        try:
                            os.remove(p_path)
                        except Exception:
                            pass

    st.markdown("</div>", unsafe_allow_html=True)

# ================= FOOTER =================
st.divider()
if st.button("⬅️ Back to Recommendations"):
    st.switch_page("app.py")

st.markdown(studio_config.get_studio_footer_html(), unsafe_allow_html=True)