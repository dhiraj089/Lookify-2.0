import numpy as np
import pandas as pd
import streamlit as st
try:
    import tensorflow as tf
    from tensorflow.keras.applications.resnet50 import ResNet50, preprocess_input
    from tensorflow.keras.preprocessing import image
    from tensorflow.keras.layers import GlobalMaxPool2D
except ImportError:
    tf = None
from sklearn.neighbors import NearestNeighbors
import os, sys, pickle as pkl, urllib.parse
import requests
from numpy.linalg import norm
import warnings
warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, "Frontend")
if FRONTEND_DIR not in sys.path:
    sys.path.insert(0, FRONTEND_DIR)

import catalog as catalog_service
import studio_config

FLASK_INTERNAL_URL = studio_config.get_flask_internal_url()
FLASK_PUBLIC_URL = studio_config.get_flask_public_url()

# ---------------- PAGE ----------------
st.set_page_config(page_title="Lookify — Visual Search", page_icon=studio_config.get_page_icon(), layout="centered")

# ---------------- CUSTOM SIDEBAR ----------------
with st.sidebar:
    st.markdown("AI Fashion Recommender System")

# ---------------- SESSION STATE (CART) ----------------
if "cart" not in st.session_state:
    st.session_state.cart = []
if "cart_id" not in st.session_state:
    st.session_state.cart_id = str(st.query_params.get("cart_id") or "")

# ---------------- CSS ----------------
st.markdown("""
<style>
[data-testid="stToolbar"], header, footer { visibility: hidden; height: 0px; }
html, body, [data-testid="stApp"] { background: #000000 !important; color: #ffffff; font-family: 'Montserrat', sans-serif; }
.main .block-container { max-width: 900px; padding-top: 0rem !important; }

/* BRANDING */
.logo-container {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: transform 0.3s;
    text-decoration: none;
    margin-top: -30px;
    margin-bottom: 1rem;
    width: 100%;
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

h1 { text-align: center; font-size: 2.4rem !important; font-weight: 800 !important; color: #fff !important; margin-bottom: 3rem !important; }
.upload-area { background: #0000; border: 2px dashed #e5e7eb; border-radius: 16px; padding: 3.5rem; text-align: center; }
.rec-title { text-align: center; font-size: 1.7rem; font-weight: 700; color: #ffffff; margin: 2rem 0 1.5rem 0; }
[data-testid="stImage"] img { border-radius: 14px; transition: transform 0.3s ease, box-shadow 0.3s ease; }
[data-testid="stImage"] img:hover { transform: scale(1.08); box-shadow: 0 12px 30px rgba(0,0,0,0.5); }
.price { color: #10b981; font-weight: 800; font-size: 1.15rem; text-align: center; margin-top: 6px; }
.cart-btn { background: linear-gradient(45deg, #10b981, #059669) !important; color: white !important; border-radius: 8px; font-weight: 700; border: none; width: 100%; padding: 0.5rem; }
.cart-btn:hover { background: linear-gradient(45deg, #059669, #047857) !important; }
[data-testid="stFileUploader"] button { color: black !important; }
.stButton button { color: black !important; }
.query-img-wrap [data-testid="stImage"] { max-width: 360px; margin: 0 auto; }
</style>
""", unsafe_allow_html=True)

st.markdown(studio_config.get_studio_common_css(), unsafe_allow_html=True)
st.markdown(
    studio_config.get_studio_nav_html("recommender", cart_id=st.session_state.get("cart_id", "")),
    unsafe_allow_html=True,
)

st.title("Fashion Recommender System")

# ---------------- DATA FUNCTIONS (PRESERVED ARCHITECTURE) ----------------
@st.cache_data
def load_dataset():
    img_folder = None
    for candidate in (
        os.path.join(BASE_DIR, "fashion-dataset", "images"),
        os.path.join(BASE_DIR, "images"),
    ):
        if os.path.isdir(candidate):
            img_folder = candidate
            break

    styles = pd.DataFrame()
    for csv_candidate in (
        os.path.join(BASE_DIR, "styles.csv"),
        os.path.join(BASE_DIR, "fashion-dataset", "styles.csv"),
    ):
        if os.path.exists(csv_candidate):
            try:
                styles = pd.read_csv(csv_candidate, on_bad_lines="skip")
                break
            except Exception:
                pass
    return img_folder, styles

@st.cache_resource
def load_model():
    if tf is None:
        return None
    base = ResNet50(weights="imagenet", include_top=False, input_shape=(224,224,3))
    model = tf.keras.Sequential([base, GlobalMaxPool2D()])
    model.trainable = False
    return model

def extract_feature(path, model):
    img = image.load_img(path, target_size=(224,224))
    arr = preprocess_input(np.expand_dims(image.img_to_array(img), 0))
    feat = model.predict(arr, verbose=0).flatten()
    n = norm(feat)
    return feat / n if n > 0 else feat

def resolve_dataset_image(path_str):
    if not isinstance(path_str, str):
        return path_str
    if os.path.exists(path_str):
        return path_str
    normalized = path_str.replace("\\", "/")
    candidate = os.path.join(BASE_DIR, normalized)
    if os.path.exists(candidate):
        return candidate
    basename = os.path.basename(normalized)
    for folder in (
        os.path.join(BASE_DIR, "fashion-dataset", "images"),
        os.path.join(BASE_DIR, "images"),
    ):
        alt = os.path.join(folder, basename)
        if os.path.exists(alt):
            return alt
    return path_str

@st.cache_data
def get_features(folder):
    features_file = os.path.join(BASE_DIR, "features.pkl")
    filenames_file = os.path.join(BASE_DIR, "filenames.pkl")
    if os.path.exists(features_file) and os.path.exists(filenames_file):
        with open(features_file, "rb") as f:
            feats = pkl.load(f)
        with open(filenames_file, "rb") as f:
            names = pkl.load(f)
        return np.asarray(feats), np.asarray(names)

    if not folder or not os.path.isdir(folder):
        return None, None

    valid_files = [
        f for f in sorted(os.listdir(folder))
        if f.lower().endswith((".jpg", ".png", ".jpeg"))
    ]
    if not valid_files:
        return None, None

    model = load_model()
    if model is None:
        return None, None

    feats, names = [], []
    for f in valid_files:
        p = os.path.join(folder, f)
        try:
            feats.append(extract_feature(p, model))
            names.append(p)
        except Exception:
            continue

    if not feats:
        return None, None

    feats = np.array(feats)
    with open(features_file, "wb") as f:
        pkl.dump(feats, f)
    with open(filenames_file, "wb") as f:
        pkl.dump(names, f)
    return feats, np.array(names)

# Check artifact availability early so users get a helpful notice without breaking navigation
_img_folder_check, _ = load_dataset()
_artifacts_ready = (
    (os.path.exists(os.path.join(BASE_DIR, "features.pkl")) and os.path.exists(os.path.join(BASE_DIR, "filenames.pkl")))
    or (_img_folder_check is not None and any(
        f.lower().endswith((".jpg", ".jpeg", ".png")) for f in os.listdir(_img_folder_check)
    ))
)
if not _artifacts_ready:
    st.info(
        "Visual recommendation catalog artifacts (`features.pkl`, `filenames.pkl`, and `fashion-dataset/images/`) "
        "are not yet present in this workspace. Download the Kaggle Fashion Product Images dataset and run "
        "`python scripts/extract_features.py` to enable visual similarity search. "
        "Other studio pages (Cart, Virtual Try-On, Storefront) remain available."
    )

# ---------------- UPLOAD UI ----------------
st.markdown('<div class="upload-area"><div style="font-size:2.8rem; color:#c7c7c7;">☁️</div><p style="color:#aaa;font-size:0.9rem;margin-top:8px;">Upload a garment photo from your gallery or take a photo to discover matching styles</p></div>', unsafe_allow_html=True)
uploaded_file = st.file_uploader("Upload or choose fashion image", type=["jpg", "png", "jpeg"])
with st.expander("📷 Take Photo with Camera (Mobile / Webcam)"):
    camera_file = st.camera_input("Capture outfit or garment photo")

query_file = uploaded_file or camera_file

# ---------------- RECOMMEND + CART REDIRECT ----------------
if query_file:
    temp_dir = os.path.join(BASE_DIR, "temp_upload")
    os.makedirs(temp_dir, exist_ok=True)
    raw_name = os.path.basename(getattr(query_file, "name", "") or "camera_capture.jpg")
    test_path = os.path.join(temp_dir, raw_name)
    with open(test_path, "wb") as f:
        f.write(query_file.getbuffer())

    st.markdown('<div class="query-img-wrap">', unsafe_allow_html=True)
    st.image(query_file, caption="Uploaded Query Look", width="stretch")
    st.markdown('</div>', unsafe_allow_html=True)

    model = load_model()
    if model is None:
        st.warning("⚠️ TensorFlow is required for visual feature extraction. Please install TensorFlow to run visual recommendations.")
        st.markdown(studio_config.get_studio_footer_html(), unsafe_allow_html=True)
        st.stop()

    img_folder, _ = load_dataset()
    features, filenames = get_features(img_folder)

    if features is None or filenames is None or len(features) == 0:
        st.error(
            "⚠️ Visual catalog embeddings (`features.pkl` / `filenames.pkl`) and dataset images "
            "(`fashion-dataset/images/` or `images/`) were not found. "
            "Please download the Kaggle Fashion Product Images dataset and run `python scripts/extract_features.py`."
        )
        st.markdown(studio_config.get_studio_footer_html(), unsafe_allow_html=True)
        st.stop()

    q = extract_feature(test_path, model)
    k_neighbors = min(6, len(features))
    knn = NearestNeighbors(n_neighbors=k_neighbors, algorithm="brute")
    knn.fit(features)
    _, idx = knn.kneighbors([q])

    st.markdown('<div class="rec-title">Top 5 Recommendations</div>', unsafe_allow_html=True)

    rec_indices = idx[0][1:6] if len(idx[0]) > 1 else idx[0]
    cols = st.columns(max(1, len(rec_indices)))
    for i, rec_i in enumerate(rec_indices):
        with cols[i]:
            img_path = resolve_dataset_image(str(filenames[rec_i]))
            if os.path.exists(img_path):
                st.image(img_path, width="stretch")
            else:
                st.warning(f"Missing image: {os.path.basename(img_path)}")

            cat_item = catalog_service.get_product_by_image_path(img_path)
            if cat_item:
                prod_id = cat_item["id"]
                prod_name = cat_item["name"]
                item_price = int(cat_item["price"])
                size_opts = cat_item.get("sizes") or ["S", "M", "L", "XL"]
                prod_img_url = cat_item["image"]
                prod_cat = cat_item.get("articleType", "Fashion")
                tryon_ok = bool(cat_item.get("tryon_supported", True))
            else:
                prod_id = os.path.splitext(os.path.basename(img_path))[0]
                prod_name = f"Lookify Style {prod_id}"
                item_price, _, _ = catalog_service.deterministic_demo_pricing(prod_id)
                size_opts = ["S", "M", "L", "XL"]
                prod_img_url = f"/fashion-dataset/images/{os.path.basename(img_path)}"
                prod_cat = "Fashion"
                tryon_ok = True

            encoded_id = urllib.parse.quote(str(prod_id))
            st.markdown(
                f"<div style='text-align:center;font-size:0.9rem;font-weight:700;margin-top:6px;'>"
                f"<a href='{FLASK_PUBLIC_URL}/product.html?id={encoded_id}' target='_self' style='color:#fff;text-decoration:none;'>{prod_name}</a>"
                f"</div>",
                unsafe_allow_html=True,
            )
            st.markdown(f"<div class='price'>₹{item_price:,}</div>", unsafe_allow_html=True)

            size = st.selectbox("Size", size_opts, key=f"size_{i}")

            if st.button("🛒 Add to Cart", key=f"cart_{i}"):
                cart_entry = {
                    "id": prod_id,
                    "img": img_path,
                    "image": prod_img_url,
                    "price": item_price,
                    "size": size,
                    "qty": 1,
                    "name": prod_name,
                    "category": prod_cat,
                    "tryon_supported": tryon_ok,
                }
                # Deduplicate in session state
                merged = False
                for ex in st.session_state.cart:
                    if ex.get("id", ex.get("name")) == prod_id and ex.get("size") == size:
                        ex["qty"] = int(ex.get("qty", 1)) + 1
                        merged = True
                        break
                if not merged:
                    st.session_state.cart.append(cart_entry)

                # Sync with Flask unified cart
                try:
                    payload = dict(cart_entry)
                    if st.session_state.get("cart_id"):
                        payload["cart_id"] = st.session_state["cart_id"]
                    r = requests.post(f"{FLASK_INTERNAL_URL}/api/cart/add", json=payload, timeout=4)
                    if r.ok:
                        st.session_state["cart_id"] = r.json().get("cart_id", st.session_state.get("cart_id"))
                except Exception:
                    pass

                st.switch_page("pages/cart1.py")

            st.markdown(
                f"<div style='text-align:center;margin-top:6px;'>"
                f"<a href='{FLASK_PUBLIC_URL}/product.html?id={encoded_id}' target='_self' "
                f"style='color:#E84A27;font-size:0.8rem;font-weight:700;text-decoration:underline;'>View Product Details →</a>"
                f"</div>",
                unsafe_allow_html=True,
            )

st.markdown(studio_config.get_studio_footer_html(), unsafe_allow_html=True)