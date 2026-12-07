"""
Lookify Centralized Product Catalog & Intelligent Search Engine
===============================================================
Provides a single source of truth for products across:
- Flask Storefront & REST API (Frontend/server.py)
- Streamlit AI Studio (app.py, pages/cart1.py, pages/tryon.py)

Supports both:
1. Curated Lookify Storefront Catalog (Frontend/database/catalog.json) backed by verified local images.
2. Kaggle Fashion Product Images Dataset (styles.csv + fashion-dataset/images/) when present on disk.

All pricing for dataset/demo items is deterministic (hashed by product ID) and never changes on refresh.
"""

import csv
import difflib
import hashlib
import json
import os
import re
import threading

FRONTEND_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(FRONTEND_DIR)
CURATED_CATALOG_FILE = os.path.join(FRONTEND_DIR, "database", "catalog.json")

_catalog_lock = threading.Lock()
_catalog_cache = None

# ---------------------------------------------------------------------------
# Dataset Artifact Discovery
# ---------------------------------------------------------------------------

def get_dataset_status():
    """Locate styles.csv, dataset images, features.pkl, and filenames.pkl across known paths."""
    env_dir = os.getenv("LOOKIFY_DATASET_DIR", "").strip()

    csv_candidates = []
    img_candidates = []
    feat_candidates = []
    name_candidates = []

    if env_dir:
        csv_candidates.extend([
            os.path.join(env_dir, "styles.csv"),
            os.path.join(env_dir, "fashion-dataset", "styles.csv"),
        ])
        img_candidates.extend([
            os.path.join(env_dir, "images"),
            os.path.join(env_dir, "fashion-dataset", "images"),
        ])
        feat_candidates.append(os.path.join(env_dir, "features.pkl"))
        name_candidates.append(os.path.join(env_dir, "filenames.pkl"))

    csv_candidates.extend([
        os.path.join(PROJECT_ROOT, "styles.csv"),
        os.path.join(PROJECT_ROOT, "fashion-dataset", "styles.csv"),
        os.path.join(FRONTEND_DIR, "styles.csv"),
    ])
    img_candidates.extend([
        os.path.join(PROJECT_ROOT, "fashion-dataset", "images"),
        os.path.join(PROJECT_ROOT, "images"),
    ])
    feat_candidates.extend([
        os.path.join(PROJECT_ROOT, "features.pkl"),
        os.path.join(PROJECT_ROOT, "fashion-dataset", "features.pkl"),
    ])
    name_candidates.extend([
        os.path.join(PROJECT_ROOT, "filenames.pkl"),
        os.path.join(PROJECT_ROOT, "fashion-dataset", "filenames.pkl"),
    ])

    styles_csv = next((p for p in csv_candidates if os.path.isfile(p)), None)
    images_dir = next((p for p in img_candidates if os.path.isdir(p)), None)
    features_pkl = next((p for p in feat_candidates if os.path.isfile(p)), None)
    filenames_pkl = next((p for p in name_candidates if os.path.isfile(p)), None)

    image_count = 0
    if images_dir:
        try:
            image_count = sum(
                1 for f in os.listdir(images_dir)
                if f.lower().endswith((".jpg", ".jpeg", ".png"))
            )
        except OSError:
            image_count = 0

    return {
        "styles_csv_path": styles_csv,
        "styles_csv_available": styles_csv is not None,
        "images_dir": images_dir,
        "images_available": images_dir is not None and image_count > 0,
        "dataset_image_count": image_count,
        "features_pkl_path": features_pkl,
        "features_pkl_available": features_pkl is not None,
        "filenames_pkl_path": filenames_pkl,
        "filenames_pkl_available": filenames_pkl is not None,
    }


# ---------------------------------------------------------------------------
# Deterministic Pricing, Sizing & Normalization Helpers
# ---------------------------------------------------------------------------

def deterministic_demo_pricing(product_id, master_category="", article_type=""):
    """
    Generate stable, deterministic demo selling price and MRP from product_id.
    Never changes across server restarts or page refreshes.
    """
    digest = hashlib.md5(f"lookify-price-v2:{product_id}".encode("utf-8")).hexdigest()
    seed_int = int(digest[:8], 16)
    disc_seed = int(digest[8:12], 16)

    cat = (master_category or "").lower()
    art = (article_type or "").lower()

    if any(k in art for k in ("watch", "jacket", "blazer", "lehenga", "suit", "sherwani", "coat")):
        low, high = 18, 48  # 1899 - 4899
    elif any(k in art for k in ("saree", "dress", "heel", "shoe", "sneaker", "boot", "handbag", "backpack", "hoodie", "sweatshirt")):
        low, high = 12, 36  # 1299 - 3699
    elif cat == "accessories":
        low, high = 6, 28   # 699 - 2899
    else:
        low, high = 5, 22   # 599 - 2299

    selling = (low + (seed_int % (high - low + 1))) * 100 + 99
    discount_pct_bucket = [0, 15, 20, 25, 30][disc_seed % 5]
    if discount_pct_bucket == 0:
        original = selling
    else:
        raw_mrp = int(round((selling / (1.0 - discount_pct_bucket / 100.0)) / 100.0)) * 100 + 99
        original = max(raw_mrp, selling + 200)

    actual_discount = int(round(((original - selling) / original) * 100)) if original > selling else 0
    return selling, original, actual_discount


def infer_sizes(master_category="", sub_category="", article_type="", gender=""):
    cat = (master_category or "").lower()
    sub = (sub_category or "").lower()
    art = (article_type or "").lower()
    gen = (gender or "").lower()

    is_footwear = (
        cat == "footwear"
        or any(k in sub for k in ("shoe", "sandal", "flip"))
        or any(k in art for k in ("shoe", "sandal", "flat", "heel", "sneaker", "boot", "loafer", "slipper"))
    )
    if is_footwear:
        if gen in ("women", "girls"):
            return ["4", "5", "6", "7", "8", "9"], "6"
        return ["6", "7", "8", "9", "10", "11", "12"], "9"

    is_accessory = (
        cat in ("accessories", "personal care", "free items", "sporting goods")
        or any(k in sub for k in ("watch", "bag", "eyewear", "wallet", "belt", "jewel", "headwear", "scarf", "tie", "sock"))
        or any(k in art for k in ("watch", "handbag", "clutch", "wallet", "belt", "sunglass", "bag", "backpack", "cap", "hat", "earring", "necklace", "ring", "bracelet"))
    )
    if is_accessory:
        return ["One Size"], "One Size"

    if any(k in art for k in ("saree", "dupatta", "stole", "shawl")):
        return ["Free Size"], "Free Size"

    if gen in ("women", "girls"):
        return ["XS", "S", "M", "L", "XL"], "M"
    return ["S", "M", "L", "XL", "XXL"], "M"


def infer_tryon_supported(master_category="", sub_category="", article_type=""):
    """IDM-VTON supports upper/lower/full-body apparel garments, not footwear or accessories."""
    cat = (master_category or "").lower()
    sub = (sub_category or "").lower()
    art = (article_type or "").lower()
    if cat != "apparel":
        return False
    excluded = ("sock", "innerwear", "brief", "boxer", "bra", "trunk", "lingerie", "swimwear")
    if any(k in sub or k in art for k in excluded):
        return False
    return True


def infer_collection(gender="", master_category="", sub_category="", article_type=""):
    cat = (master_category or "").lower()
    sub = (sub_category or "").lower()
    art = (article_type or "").lower()
    gen = (gender or "").lower()

    if cat == "accessories" or any(k in sub for k in ("watch", "bag", "eyewear", "wallet", "belt", "jewel")) or any(k in art for k in ("watch", "handbag", "sunglass", "wallet", "belt", "backpack")):
        return "accessories"
    if gen in ("women", "girls"):
        return "women"
    if gen in ("men", "boys"):
        return "men"
    return "accessories" if cat != "apparel" else "men"


def normalize_product_id(product_id):
    """Normalize product IDs consistently (trim whitespace, strip float '.0' suffix)."""
    if product_id is None:
        return ""
    pid = str(product_id).strip()
    if not pid or pid.lower() in ("none", "null", "nan", "undefined"):
        return ""
    if re.fullmatch(r"\d+\.0+", pid):
        pid = pid.split(".", 1)[0]
    return pid


def normalize_product_record(raw):
    """Ensure every product record adheres to the unified catalog schema."""
    pid = normalize_product_id(raw.get("id", ""))
    name = str(raw.get("productDisplayName") or raw.get("name") or f"Lookify Style {pid}").strip()
    master_cat = str(raw.get("masterCategory") or "Apparel").strip()
    sub_cat = str(raw.get("subCategory") or "").strip()
    article_type = str(raw.get("articleType") or sub_cat or "Fashion").strip()
    gender = str(raw.get("gender") or "Unisex").strip()
    color = str(raw.get("baseColour") or raw.get("color") or "").strip()
    season = str(raw.get("season") or "").strip()
    usage = str(raw.get("usage") or "").strip()
    fit = str(raw.get("fit") or "").strip()
    material = str(raw.get("material") or "").strip()
    brand = str(raw.get("brand") or "").strip()

    if not brand and raw.get("catalog_source") == "kaggle_fashion_dataset":
        # Extract brand only if clearly present as first word in Kaggle productDisplayName
        first_word = name.split()[0] if name.split() else ""
        if first_word and first_word.lower() not in ("men", "women", "boys", "girls", "unisex", "black", "white", "blue", "red"):
            brand = first_word

    price = int(round(float(raw["price"]))) if raw.get("price") is not None else None
    original_price = int(round(float(raw["original_price"]))) if raw.get("original_price") is not None else None
    if price is None:
        price, original_price, discount_percent = deterministic_demo_pricing(pid, master_cat, article_type)
    else:
        if original_price is None or original_price < price:
            original_price = price
        discount_percent = int(round(((original_price - price) / original_price) * 100)) if original_price > price else 0

    sizes = raw.get("sizes")
    default_size = raw.get("default_size")
    if not sizes:
        sizes, default_size = infer_sizes(master_cat, sub_cat, article_type, gender)
    elif not default_size:
        default_size = sizes[0]

    image = str(raw.get("image") or "").strip()
    images = raw.get("images") if isinstance(raw.get("images"), list) and raw.get("images") else ([image] if image else [])

    collection = str(raw.get("collection") or infer_collection(gender, master_cat, sub_cat, article_type)).lower()
    tryon_supported = raw.get("tryon_supported")
    if tryon_supported is None:
        tryon_supported = infer_tryon_supported(master_cat, sub_cat, article_type)

    description = str(raw.get("description") or "").strip()
    if not description:
        desc_parts = [p for p in [color, article_type, f"for {gender}" if gender else ""] if p]
        base_desc = " ".join(desc_parts).strip()
        extra = [p for p in [f"{usage} wear" if usage else "", f"{season} collection" if season else ""] if p]
        description = f"{name}. {base_desc}." + (f" Suitable for {', '.join(extra)}." if extra else "")

    tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []

    catalog_source = str(raw.get("catalog_source") or "storefront_curated")
    is_demo_catalog = bool(raw.get("is_demo_catalog", catalog_source != "kaggle_fashion_dataset"))

    return {
        "id": pid,
        "name": name,
        "productDisplayName": name,
        "brand": brand,
        "gender": gender,
        "collection": collection,
        "masterCategory": master_cat,
        "subCategory": sub_cat,
        "articleType": article_type,
        "baseColour": color,
        "season": season,
        "usage": usage,
        "fit": fit,
        "material": material,
        "price": price,
        "original_price": original_price,
        "discount_percent": discount_percent,
        "sizes": sizes,
        "default_size": default_size,
        "availability": str(raw.get("availability") or "In Stock (Local Demo Catalog)"),
        "in_stock": bool(raw.get("in_stock", True)),
        "is_demo_pricing": bool(raw.get("is_demo_pricing", True)),
        "is_demo_catalog": is_demo_catalog,
        "catalog_source": catalog_source,
        "tryon_supported": bool(tryon_supported),
        "image": image,
        "images": images,
        "description": description,
        "tags": tags,
    }


# ---------------------------------------------------------------------------
# Catalog Loader & Index
# ---------------------------------------------------------------------------

def _load_catalog_unlocked():
    products = []
    by_id = {}
    by_id_lower = {}
    by_image_basename = {}

    # 1. Load Curated Lookify Storefront Catalog (verified local images)
    curated_count = 0
    if os.path.isfile(CURATED_CATALOG_FILE):
        try:
            with open(CURATED_CATALOG_FILE, "r", encoding="utf-8") as f:
                curated_raw = json.load(f)
            for raw in curated_raw:
                item = normalize_product_record(raw)
                if item["id"] and item["id"] not in by_id:
                    products.append(item)
                    by_id[item["id"]] = item
                    by_id_lower[item["id"].lower()] = item
                    if item["image"]:
                        by_image_basename[os.path.basename(item["image"]).lower()] = item
                    curated_count += 1
        except Exception as exc:
            print(f"[Catalog] Failed to load curated catalog: {exc}")

    # 2. Load Kaggle Fashion Product Images Dataset if available on disk
    status = get_dataset_status()
    dataset_count = 0
    if status["styles_csv_available"]:
        images_dir = status["images_dir"]
        available_images = set()
        if images_dir and os.path.isdir(images_dir):
            try:
                available_images = set(os.listdir(images_dir))
            except OSError:
                available_images = set()

        try:
            with open(status["styles_csv_path"], "r", encoding="utf-8", errors="ignore") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    pid = normalize_product_id(row.get("id", ""))
                    if not pid or pid in by_id:
                        continue
                    img_file = f"{pid}.jpg"
                    # If images directory exists, only include records that actually have an image file
                    if available_images and img_file not in available_images:
                        continue

                    raw_item = {
                        "id": pid,
                        "productDisplayName": row.get("productDisplayName") or f"Lookify Item {pid}",
                        "gender": row.get("gender") or "Unisex",
                        "masterCategory": row.get("masterCategory") or "Apparel",
                        "subCategory": row.get("subCategory") or "",
                        "articleType": row.get("articleType") or "",
                        "baseColour": row.get("baseColour") or "",
                        "season": row.get("season") or "",
                        "usage": row.get("usage") or "",
                        "image": f"/fashion-dataset/images/{img_file}",
                        "catalog_source": "kaggle_fashion_dataset",
                        "is_demo_catalog": False,
                        "is_demo_pricing": True,
                        "availability": "In Stock (Dataset Demo Pricing)",
                    }
                    item = normalize_product_record(raw_item)
                    products.append(item)
                    by_id[pid] = item
                    by_id_lower[pid.lower()] = item
                    by_image_basename[img_file.lower()] = item
                    dataset_count += 1
        except Exception as exc:
            print(f"[Catalog] Failed to load styles.csv: {exc}")

    # Build search vocabulary for typo tolerance
    vocab = set()
    for p in products:
        text = " ".join([
            p["name"], p["brand"], p["gender"], p["masterCategory"],
            p["subCategory"], p["articleType"], p["baseColour"],
            p["usage"], p["season"], " ".join(p.get("tags", []))
        ]).lower()
        for tok in re.findall(r"[a-z0-9]+", text):
            if len(tok) >= 3:
                vocab.add(tok)
    # Add common fashion vocabulary so typos resolve to known canonical queries
    vocab.update(CANONICAL_SYNONYMS.keys())
    vocab.update(COLOR_WORDS)
    vocab.update(GENDER_MAP.keys())

    catalog_mode = "kaggle_dataset" if dataset_count > 0 else ("local_demo_fallback" if products else "unavailable")

    return {
        "products": products,
        "by_id": by_id,
        "by_id_lower": by_id_lower,
        "by_image_basename": by_image_basename,
        "vocab": sorted(vocab),
        "curated_count": curated_count,
        "dataset_count": dataset_count,
        "total_count": len(products),
        "catalog_mode": catalog_mode,
        "dataset_status": status,
    }


def get_catalog(force_reload=False):
    global _catalog_cache
    with _catalog_lock:
        if _catalog_cache is None or force_reload:
            _catalog_cache = _load_catalog_unlocked()
        return _catalog_cache


def get_product_by_id(product_id):
    pid = normalize_product_id(product_id)
    if not pid:
        return None
    cat = get_catalog()
    if pid in cat["by_id"]:
        return cat["by_id"][pid]
    pid_low = pid.lower()
    if pid_low in cat["by_id_lower"]:
        return cat["by_id_lower"][pid_low]
    # Also support lookup by image basename (e.g. "15970.jpg" or "hoodie.jpg")
    base = os.path.basename(pid.replace("\\", "/")).lower()
    if base in cat["by_image_basename"]:
        return cat["by_image_basename"][base]
    stem = os.path.splitext(base)[0]
    if stem in cat["by_id_lower"]:
        return cat["by_id_lower"][stem]
    return None


def get_product_by_image_path(img_path):
    if not img_path:
        return None
    cat = get_catalog()
    base = os.path.basename(str(img_path).replace("\\", "/")).lower()
    if base in cat["by_image_basename"]:
        return cat["by_image_basename"][base]
    stem = os.path.splitext(base)[0]
    if stem in cat["by_id"]:
        return cat["by_id"][stem]
    return None


# ---------------------------------------------------------------------------
# Intelligent Search Engine
# ---------------------------------------------------------------------------

STOP_WORDS = {"for", "in", "of", "the", "a", "an", "and", "with", "to", "on", "by", "wear", "style", "look"}

GENDER_MAP = {
    "men": "men",
    "mens": "men",
    "man": "men",
    "male": "men",
    "boy": "men",
    "boys": "men",
    "gent": "men",
    "gents": "men",
    "women": "women",
    "womens": "women",
    "woman": "women",
    "female": "women",
    "lady": "women",
    "ladies": "women",
    "girl": "women",
    "girls": "women",
    "unisex": "unisex",
}

COLOR_WORDS = {
    "black", "white", "blue", "navy", "red", "maroon", "green", "olive",
    "grey", "gray", "beige", "brown", "tan", "pink", "purple", "yellow",
    "orange", "gold", "silver", "cream", "khaki", "burgundy", "teal",
    "peach", "magenta", "mustard", "coral", "charcoal", "multi",
}

COLOR_SYNONYMS = {
    "gray": "grey",
    "dark": "black",
    "crimson": "red",
    "scarlet": "red",
    "indigo": "blue",
    "denim": "blue",
    "ivory": "white",
}

# Maps normalized query terms -> list of expanded matching terms
CANONICAL_SYNONYMS = {
    "shirt": ["shirt", "shirts"],
    "tshirt": ["tshirt", "tshirts", "t-shirt", "tee", "tees"],
    "tee": ["tshirt", "tshirts", "t-shirt", "tee", "tees"],
    "top": ["top", "tops", "blouse", "tunic"],
    "dress": ["dress", "dresses", "gown", "evening"],
    "saree": ["saree", "sarees", "sari", "saris"],
    "sari": ["saree", "sarees", "sari", "saris"],
    "kurti": ["kurti", "kurtis", "kurta", "kurtas", "tunic", "tunics"],
    "kurta": ["kurta", "kurtas", "kurti", "kurtis"],
    "lehenga": ["lehenga", "lehengas", "choli", "ethnic"],
    "hoodie": ["hoodie", "hoodies", "sweatshirt", "sweatshirts", "pullover"],
    "sweatshirt": ["sweatshirt", "sweatshirts", "hoodie", "hoodies"],
    "jacket": ["jacket", "jackets", "denim jacket", "outerwear", "coat", "blazer"],
    "jean": ["jeans", "jean", "denim jeans"],
    "jeans": ["jeans", "jean", "denim jeans"],
    "trouser": ["trouser", "trousers", "pant", "pants", "jogger", "joggers", "track pants", "chinos"],
    "pant": ["pant", "pants", "trouser", "trousers", "jogger", "joggers", "track pants"],
    "jogger": ["jogger", "joggers", "track pants", "pants", "trousers"],
    "short": ["short", "shorts", "bermuda"],
    "sneaker": ["sneaker", "sneakers", "casual shoes", "sports shoes", "shoes", "kicks"],
    "shoe": ["shoe", "shoes", "sneaker", "sneakers", "casual shoes", "formal shoes", "sports shoes", "heels", "flats", "sandals", "footwear"],
    "heel": ["heel", "heels", "sandals", "footwear", "shoes"],
    "sandal": ["sandal", "sandals", "heels", "flats", "footwear"],
    "footwear": ["footwear", "shoes", "sneakers", "heels", "sandals", "flats"],
    "handbag": ["handbag", "handbags", "bag", "bags", "purse", "clutch", "tote", "crossbody"],
    "bag": ["bag", "bags", "handbag", "handbags", "backpack", "purse", "clutch", "crossbody"],
    "watch": ["watch", "watches", "timepiece"],
    "sunglass": ["sunglass", "sunglasses", "glasses", "eyewear", "shades"],
    "glass": ["sunglass", "sunglasses", "glasses", "eyewear", "shades"],
    "accessory": ["accessory", "accessories", "watch", "watches", "bag", "bags", "handbag", "sunglasses", "belt", "wallet", "jewellery"],
    "ethnic": ["saree", "kurti", "kurta", "lehenga", "churidar", "salwar", "dupatta"],
}

# Category hints for smart alternatives when an exact item isn't in the active catalog
ETHNIC_WOMEN_TERMS = {"saree", "sari", "kurti", "lehenga"}
BOTTOMWEAR_TERMS = {"jeans", "trouser", "pant", "jogger", "short"}
TOPWEAR_TERMS = {"shirt", "tshirt", "tee", "top", "hoodie", "sweatshirt", "jacket", "kurta"}
FOOTWEAR_TERMS = {"shoe", "sneaker", "heel", "sandal", "footwear"}
ACCESSORY_TERMS = {"watch", "bag", "handbag", "sunglass", "glass", "accessory"}


def normalize_token(tok):
    """Lowercase, strip possessives/punctuation, handle hyphenated forms and singularization."""
    t = tok.lower().strip()
    t = t.replace("’", "'")
    t = re.sub(r"'s$", "", t)
    t = t.replace("-", "")
    t = re.sub(r"[^a-z0-9]", "", t)
    if not t:
        return ""

    # Common irregular & plural normalizations
    irregulars = {
        "tshirts": "tshirt",
        "tees": "tee",
        "shirts": "shirt",
        "dresses": "dress",
        "watches": "watch",
        "hoodies": "hoodie",
        "jackets": "jacket",
        "sarees": "saree",
        "saris": "sari",
        "kurtis": "kurti",
        "kurtas": "kurta",
        "lehengas": "lehenga",
        "trousers": "trouser",
        "pants": "pant",
        "joggers": "jogger",
        "shorts": "short",
        "sneakers": "sneaker",
        "shoes": "shoe",
        "heels": "heel",
        "sandals": "sandal",
        "handbags": "handbag",
        "bags": "bag",
        "sunglasses": "sunglass",
        "glasses": "glass",
        "accessories": "accessory",
        "tops": "top",
        "mens": "men",
        "womens": "women",
        "boys": "boy",
        "girls": "girl",
    }
    if t in irregulars:
        return irregulars[t]
    if t == "jeans":
        return "jeans"
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith("es") and len(t) > 4 and t[:-2] in CANONICAL_SYNONYMS:
        return t[:-2]
    if t.endswith("s") and len(t) > 3 and t not in ("dress", "glass", "jeans"):
        return t[:-1]
    return t


def correct_typo(token, vocab):
    """Find closest fashion vocabulary match for misspelled tokens."""
    if not token or len(token) < 3:
        return token, False
    if token in vocab or token in GENDER_MAP or token in COLOR_WORDS or token in CANONICAL_SYNONYMS:
        return token, False
    matches = difflib.get_close_matches(token, vocab, n=1, cutoff=0.76)
    if matches:
        return matches[0], True
    return token, False


def _product_search_blob(p):
    """Build normalized text fields for fast, accurate scoring."""
    name_l = p["name"].lower()
    art_l = p["articleType"].lower()
    sub_l = p["subCategory"].lower()
    master_l = p["masterCategory"].lower()
    color_l = p["baseColour"].lower()
    gender_l = p["gender"].lower()
    brand_l = p["brand"].lower()
    tags_l = " ".join(p.get("tags", [])).lower()
    full_l = f"{name_l} {brand_l} {gender_l} {master_l} {sub_l} {art_l} {color_l} {p.get('usage','').lower()} {p.get('season','').lower()} {tags_l}"
    # Also keep hyphen-stripped version so "t-shirt" matches "tshirt"
    compact_l = full_l.replace("-", "")
    return {
        "name": name_l,
        "article": art_l,
        "sub": sub_l,
        "master": master_l,
        "color": color_l,
        "gender": gender_l,
        "brand": brand_l,
        "tags": tags_l,
        "full": full_l,
        "compact": compact_l,
    }


def _match_gender_filter(product_gender, filter_gender):
    if not filter_gender or filter_gender == "all":
        return True
    pg = product_gender.lower()
    fg = filter_gender.lower()
    if fg == "men":
        return pg in ("men", "boys", "unisex")
    if fg == "women":
        return pg in ("women", "girls", "unisex")
    if fg == "unisex":
        return pg == "unisex"
    return pg == fg


def _apply_structured_filters(products, collection=None, gender=None, category=None, color=None, size=None, min_price=None, max_price=None):
    filtered = []
    col_f = (collection or "").strip().lower()
    gen_f = (gender or "").strip().lower()
    cat_f = (category or "").strip().lower()
    color_f = (color or "").strip().lower()
    size_f = (size or "").strip().lower()

    cat_synonyms = CANONICAL_SYNONYMS.get(normalize_token(cat_f), [cat_f]) if cat_f and cat_f != "all" else []

    for p in products:
        if col_f and col_f != "all":
            if col_f == "accessories":
                if p["collection"] != "accessories" and p["masterCategory"].lower() != "accessories":
                    continue
            elif col_f == "men":
                if p["collection"] != "men" and p["gender"].lower() not in ("men", "boys"):
                    continue
                if p["collection"] == "accessories":
                    continue
            elif col_f == "women":
                if p["collection"] != "women" and p["gender"].lower() not in ("women", "girls"):
                    continue
                if p["collection"] == "accessories" and p["articleType"].lower() not in ("handbags", "clutches"):
                    continue

        if gen_f and gen_f != "all":
            if not _match_gender_filter(p["gender"], gen_f):
                continue

        if cat_f and cat_f != "all":
            blob = f"{p['masterCategory']} {p['subCategory']} {p['articleType']} {' '.join(p.get('tags', []))}".lower()
            if not any(s in blob for s in cat_synonyms):
                continue

        if color_f and color_f != "all":
            norm_color = COLOR_SYNONYMS.get(color_f, color_f)
            if norm_color not in p["baseColour"].lower() and color_f not in p["name"].lower():
                continue

        if size_f and size_f != "all":
            if not any(s.lower() == size_f for s in p.get("sizes", [])):
                continue

        if min_price is not None and p["price"] < min_price:
            continue
        if max_price is not None and p["price"] > max_price:
            continue

        filtered.append(p)
    return filtered


def _sort_products(products, sort_by="relevance", scores=None):
    sort_key = (sort_by or "relevance").strip().lower()
    if sort_key == "price_asc":
        return sorted(products, key=lambda x: (x["price"], x["name"]))
    if sort_key == "price_desc":
        return sorted(products, key=lambda x: (-x["price"], x["name"]))
    if sort_key == "discount_desc":
        return sorted(products, key=lambda x: (-x.get("discount_percent", 0), x["price"]))
    if sort_key == "name_asc":
        return sorted(products, key=lambda x: x["name"].lower())
    if scores is not None:
        return sorted(products, key=lambda x: (-scores.get(x["id"], 0), x["price"]))
    return products


def search_catalog(
    query="",
    collection=None,
    gender=None,
    category=None,
    color=None,
    size=None,
    min_price=None,
    max_price=None,
    sort_by="relevance",
    page=1,
    limit=24,
):
    """
    Intelligent product search with normalization, synonyms, typo tolerance,
    multi-keyword ranking, structured filters, and honest alternatives.
    """
    cat = get_catalog()
    all_products = cat["products"]
    vocab = cat["vocab"]

    if cat["total_count"] == 0:
        return {
            "status": "catalog_unavailable",
            "results": [],
            "total": 0,
            "page": page,
            "limit": limit,
            "exact_match": False,
            "alternatives": [],
            "notice": "The Lookify product catalog is currently unavailable.",
            "corrected_query": "",
            "suggestions": POPULAR_SEARCH_SUGGESTIONS[:8],
            "catalog_status": {
                "total_products": 0,
                "curated_count": 0,
                "dataset_count": 0,
                "catalog_mode": "unavailable",
                "styles_csv_available": cat["dataset_status"]["styles_csv_available"],
            },
        }

    base_pool = _apply_structured_filters(
        all_products,
        collection=collection,
        gender=gender,
        category=category,
        color=color,
        size=size,
        min_price=min_price,
        max_price=max_price,
    )

    raw_query = (query or "").strip()
    if not raw_query:
        sorted_items = _sort_products(base_pool, sort_by=sort_by)
        total = len(sorted_items)
        start = max(0, (page - 1) * limit)
        page_items = sorted_items[start : start + limit]
        return {
            "status": "ok" if page_items else "no_results",
            "results": page_items,
            "total": total,
            "page": page,
            "limit": limit,
            "exact_match": True,
            "alternatives": [],
            "notice": "",
            "corrected_query": "",
            "suggestions": POPULAR_SEARCH_SUGGESTIONS[:8],
            "catalog_status": {
                "total_products": cat["total_count"],
                "curated_count": cat["curated_count"],
                "dataset_count": cat["dataset_count"],
                "catalog_mode": cat["catalog_mode"],
                "styles_csv_available": cat["dataset_status"]["styles_csv_available"],
            },
        }

    # Pre-normalize compound phrases like "t shirt" -> "tshirt"
    cleaned_q = re.sub(r"\bt[\s\-]+shirts?\b", "tshirt", raw_query.lower())
    raw_tokens = [t for t in re.split(r"[\s,/]+", cleaned_q) if t]

    parsed_tokens = []
    corrected_parts = []
    any_corrected = False
    detected_gender = None
    detected_colors = []
    content_tokens = []

    for rt in raw_tokens:
        nt = normalize_token(rt)
        if not nt or nt in STOP_WORDS:
            continue
        fixed, was_fixed = correct_typo(nt, vocab)
        if was_fixed:
            any_corrected = True
        corrected_parts.append(fixed)
        parsed_tokens.append(fixed)

        if fixed in GENDER_MAP:
            detected_gender = GENDER_MAP[fixed]
        elif fixed in COLOR_WORDS or fixed in COLOR_SYNONYMS:
            detected_colors.append(COLOR_SYNONYMS.get(fixed, fixed))
        else:
            content_tokens.append(fixed)

    # Also infer gender from ethnic women terms if gender not explicitly given
    inferred_gender = detected_gender
    if not inferred_gender and any(t in ETHNIC_WOMEN_TERMS for t in content_tokens):
        inferred_gender = "women"

    scored_exact = []
    scores_map = {}

    for p in base_pool:
        blob = _product_search_blob(p)
        score = 0
        matched_content = 0
        gender_ok = True
        color_ok = True

        # 1. Gender check
        if detected_gender:
            if p["gender"].lower() == detected_gender:
                score += 25
            elif _match_gender_filter(p["gender"], detected_gender):
                score += 12
            else:
                gender_ok = False

        # 2. Color check
        if detected_colors:
            color_hits = 0
            for c in detected_colors:
                if c == blob["color"] or c in blob["color"]:
                    color_hits += 1
                    score += 30
                elif c in blob["name"] or c in blob["tags"]:
                    color_hits += 1
                    score += 18
            if color_hits == 0:
                color_ok = False

        # 3. Content keyword check (with synonym expansion)
        for tok in content_tokens:
            syns = CANONICAL_SYNONYMS.get(tok, [tok])
            tok_best = 0
            for s in syns:
                s_compact = s.replace("-", "")
                # Word-boundary match in articleType or name gets highest priority
                if re.search(rf"\b{re.escape(s)}\b", blob["article"]):
                    tok_best = max(tok_best, 55)
                elif re.search(rf"\b{re.escape(s)}\b", blob["name"]):
                    tok_best = max(tok_best, 50)
                elif re.search(rf"\b{re.escape(s)}\b", blob["sub"]) or re.search(rf"\b{re.escape(s)}\b", blob["master"]):
                    tok_best = max(tok_best, 38)
                elif re.search(rf"\b{re.escape(s)}\b", blob["tags"]):
                    tok_best = max(tok_best, 32)
                elif len(s_compact) >= 4 and s_compact in blob["compact"]:
                    tok_best = max(tok_best, 22)
            if tok_best > 0:
                matched_content += 1
                score += tok_best

        # Exact match requires: gender matches (if specified), color matches (if specified), and all content tokens match
        all_content_matched = (len(content_tokens) == 0) or (matched_content == len(content_tokens))
        if gender_ok and color_ok and all_content_matched and score > 0:
            # Bonus for exact full-phrase hit in title
            if raw_query.lower() in blob["name"]:
                score += 40
            # Slight preference for curated storefront items when scores tie
            if p["catalog_source"] == "storefront_curated":
                score += 3
            scores_map[p["id"]] = score
            scored_exact.append(p)

    # Sort exact results
    sorted_exact = _sort_products(scored_exact, sort_by=sort_by, scores=scores_map)

    if sorted_exact:
        total = len(sorted_exact)
        start = max(0, (page - 1) * limit)
        page_items = sorted_exact[start : start + limit]
        notice = ""
        if any_corrected:
            notice = f"Showing results for \"{' '.join(corrected_parts)}\" (corrected from \"{raw_query}\")."
        return {
            "status": "ok",
            "results": page_items,
            "total": total,
            "page": page,
            "limit": limit,
            "exact_match": True,
            "alternatives": [],
            "notice": notice,
            "corrected_query": " ".join(corrected_parts) if any_corrected else "",
            "suggestions": get_query_suggestions(raw_query),
            "catalog_status": {
                "total_products": cat["total_count"],
                "curated_count": cat["curated_count"],
                "dataset_count": cat["dataset_count"],
                "catalog_mode": cat["catalog_mode"],
                "styles_csv_available": cat["dataset_status"]["styles_csv_available"],
            },
        }

    # --- HONEST ALTERNATIVES WHEN EXACT ITEM IS UNAVAILABLE ---
    alt_scored = []
    alt_scores = {}
    for p in base_pool:
        blob = _product_search_blob(p)
        ascore = 0

        if inferred_gender and _match_gender_filter(p["gender"], inferred_gender):
            ascore += 35 if p["gender"].lower() == inferred_gender else 15

        for c in detected_colors:
            if c in blob["color"] or c in blob["name"]:
                ascore += 20

        # Broad category affinity for alternatives
        if any(t in ETHNIC_WOMEN_TERMS for t in content_tokens):
            if p["gender"].lower() == "women":
                ascore += 25
            if p["masterCategory"].lower() == "apparel":
                ascore += 15
        elif any(t in BOTTOMWEAR_TERMS for t in content_tokens):
            if p["subCategory"].lower() == "bottomwear":
                ascore += 35
            elif p["masterCategory"].lower() == "apparel":
                ascore += 10
        elif any(t in TOPWEAR_TERMS for t in content_tokens):
            if p["subCategory"].lower() == "topwear":
                ascore += 30
        elif any(t in FOOTWEAR_TERMS for t in content_tokens):
            if p["masterCategory"].lower() == "footwear":
                ascore += 35
        elif any(t in ACCESSORY_TERMS for t in content_tokens):
            if p["masterCategory"].lower() == "accessories":
                ascore += 35

        # Partial token match bonus
        for tok in content_tokens:
            syns = CANONICAL_SYNONYMS.get(tok, [tok])
            if any(s in blob["full"] for s in syns):
                ascore += 25

        if ascore > 0:
            alt_scores[p["id"]] = ascore
            alt_scored.append(p)

    if not alt_scored:
        return {
            "status": "no_results",
            "results": [],
            "total": 0,
            "page": page,
            "limit": limit,
            "exact_match": False,
            "alternatives": [],
            "notice": f'No products found matching "{raw_query}" in the active Lookify catalog.',
            "corrected_query": " ".join(corrected_parts) if any_corrected else "",
            "suggestions": POPULAR_SEARCH_SUGGESTIONS[:8],
            "catalog_status": {
                "total_products": cat["total_count"],
                "curated_count": cat["curated_count"],
                "dataset_count": cat["dataset_count"],
                "catalog_mode": cat["catalog_mode"],
                "styles_csv_available": cat["dataset_status"]["styles_csv_available"],
            },
        }

    alt_scored = _sort_products(alt_scored, sort_by="relevance", scores=alt_scores)[:8]

    dataset_note = (
        ""
        if cat["dataset_status"]["styles_csv_available"]
        else " The extended Kaggle fashion dataset (styles.csv) is not installed yet."
    )
    notice = (
        f"No exact matches for \"{raw_query}\" are currently in the active catalog.{dataset_note} "
        "Showing closest available Lookify alternatives below."
    )

    return {
        "status": "alternatives_only",
        "results": [],
        "total": 0,
        "page": page,
        "limit": limit,
        "exact_match": False,
        "alternatives": alt_scored,
        "notice": notice,
        "corrected_query": " ".join(corrected_parts) if any_corrected else "",
        "suggestions": get_query_suggestions(raw_query),
        "catalog_status": {
            "total_products": cat["total_count"],
            "curated_count": cat["curated_count"],
            "dataset_count": cat["dataset_count"],
            "catalog_mode": cat["catalog_mode"],
            "styles_csv_available": cat["dataset_status"]["styles_csv_available"],
        },
    }


POPULAR_SEARCH_SUGGESTIONS = [
    "Black Shirt",
    "Oversized Hoodie",
    "Minimal White Tee",
    "Denim Jacket",
    "Women Evening Top",
    "Sneakers",
    "Minimal Watch",
    "Leather Handbag",
    "Sunglasses",
    "Jogger Pants",
    "Heels",
    "Women Saree",
    "Men Blue Jeans",
]


def get_query_suggestions(prefix=""):
    q = (prefix or "").strip().lower()
    cat = get_catalog()
    pool = list(POPULAR_SEARCH_SUGGESTIONS)
    # Add catalog product titles for autocomplete
    for p in cat["products"][:200]:
        if p["name"] not in pool:
            pool.append(p["name"])
    if not q:
        return POPULAR_SEARCH_SUGGESTIONS[:8]
    matches = [s for s in pool if q in s.lower()]
    if len(matches) < 6:
        for s in POPULAR_SEARCH_SUGGESTIONS:
            if s not in matches:
                matches.append(s)
    return matches[:8]


# ---------------------------------------------------------------------------
# Similar Products & Complete Your Look Recommendations
# ---------------------------------------------------------------------------

def get_similar_products(product_id, limit=4):
    cat = get_catalog()
    target = get_product_by_id(product_id)
    if not target:
        return cat["products"][:limit]

    scored = []
    for p in cat["products"]:
        if p["id"] == target["id"]:
            continue
        score = 0
        if p["articleType"].lower() == target["articleType"].lower():
            score += 40
        if p["subCategory"].lower() == target["subCategory"].lower():
            score += 25
        if p["masterCategory"].lower() == target["masterCategory"].lower():
            score += 15
        if p["gender"].lower() == target["gender"].lower():
            score += 20
        elif _match_gender_filter(p["gender"], target["gender"]):
            score += 8
        if target["baseColour"] and p["baseColour"].lower() == target["baseColour"].lower():
            score += 10
        scored.append((score, p))

    scored.sort(key=lambda x: (-x[0], x[1]["price"]))
    return [p for _, p in scored[:limit]]


def get_complementary_suggestions(seed="", limit=4):
    """
    Rule-based Complete Your Look engine backed by the centralized catalog.
    Works seamlessly with curated storefront items AND Kaggle dataset when available.
    Deterministic prices, clickable product IDs.
    """
    cat = get_catalog()
    all_products = cat["products"]
    if not all_products:
        return []

    seed_str = str(seed or "").strip()
    seed_item = get_product_by_id(seed_str)

    if not seed_item and seed_str:
        seed_lower = seed_str.lower()
        for p in all_products:
            if seed_lower in p["name"].lower():
                seed_item = p
                break

    if seed_item:
        gender = seed_item["gender"]
        sub_cat = seed_item["subCategory"]
        seed_id = seed_item["id"]
    else:
        seed_lower = seed_str.lower()
        women_kw = ("women", "girl", "dress", "skirt", "saree", "lehenga", "kurti", "gown", "top", "heel", "handbag")
        gender = "Women" if any(k in seed_lower for k in women_kw) else "Men"
        if any(k in seed_lower for k in ("jeans", "trouser", "pant", "jogger", "short", "skirt")):
            sub_cat = "Bottomwear"
        elif any(k in seed_lower for k in ("shoe", "sneaker", "heel", "sandal")):
            sub_cat = "Shoes"
        else:
            sub_cat = "Topwear"
        seed_id = None

    # Group complementary buckets by gender compatibility
    def gender_ok(p):
        pg = p["gender"].lower()
        if gender.lower() in ("women", "girls"):
            return pg in ("women", "girls", "unisex")
        return pg in ("men", "boys", "unisex")

    buckets = {"tops": [], "bottoms": [], "shoes": [], "watches": [], "bags": [], "accessories": []}
    for p in all_products:
        if seed_id and p["id"] == seed_id:
            continue
        if not gender_ok(p):
            continue
        sub = p["subCategory"].lower()
        art = p["articleType"].lower()
        mc = p["masterCategory"].lower()

        if sub == "topwear" or art in ("tshirts", "shirts", "hoodies", "jackets", "tops", "dresses", "kurtas", "kurtis", "sarees", "sweatshirts"):
            buckets["tops"].append(p)
        elif sub == "bottomwear" or art in ("jeans", "trousers", "track pants", "shorts", "skirts", "leggings"):
            buckets["bottoms"].append(p)
        elif mc == "footwear" or sub == "shoes" or art in ("casual shoes", "sports shoes", "formal shoes", "heels", "flats", "sandals"):
            buckets["shoes"].append(p)
        elif art == "watches" or sub == "watches":
            buckets["watches"].append(p)
        elif art in ("handbags", "clutches") or sub == "bags":
            buckets["bags"].append(p)
        elif mc == "accessories":
            buckets["accessories"].append(p)

    # Pick complementary slots based on seed's subCategory
    slot_order = []
    if sub_cat.lower() in ("topwear", "saree", "dress"):
        slot_order = ["bottoms", "shoes", "watches", "bags" if gender.lower() in ("women", "girls") else "accessories"]
    elif sub_cat.lower() == "bottomwear":
        slot_order = ["tops", "shoes", "watches", "bags" if gender.lower() in ("women", "girls") else "accessories"]
    elif sub_cat.lower() == "shoes":
        slot_order = ["tops", "bottoms", "watches", "accessories"]
    else:
        slot_order = ["tops", "bottoms", "shoes", "watches"]

    selected = []
    seen_ids = set()

    for slot in slot_order:
        for cand in buckets.get(slot, []):
            if cand["id"] not in seen_ids:
                selected.append(cand)
                seen_ids.add(cand["id"])
                break

    # Fill up to `limit` with remaining compatible items
    if len(selected) < limit:
        for slot in ("shoes", "watches", "bags", "accessories", "tops", "bottoms"):
            for cand in buckets.get(slot, []):
                if len(selected) >= limit:
                    break
                if cand["id"] not in seen_ids:
                    selected.append(cand)
                    seen_ids.add(cand["id"])

    return selected[:limit]


def get_filter_facets(collection=None):
    """Return available categories, colors, sizes, and price range for a collection."""
    cat = get_catalog()
    pool = _apply_structured_filters(cat["products"], collection=collection)
    categories = sorted({p["articleType"] for p in pool if p.get("articleType")})
    colors = sorted({p["baseColour"] for p in pool if p.get("baseColour")})
    sizes_set = []
    for p in pool:
        for s in p.get("sizes", []):
            if s not in sizes_set:
                sizes_set.append(s)
    prices = [p["price"] for p in pool] if pool else [0, 5000]
    return {
        "categories": categories,
        "colors": colors,
        "sizes": sizes_set,
        "min_price": min(prices),
        "max_price": max(prices),
        "total": len(pool),
    }
