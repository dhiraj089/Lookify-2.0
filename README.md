# 🖤 LOOKIFY: AI Fashion Studio

**Experience the future of fashion e-commerce with AI-driven visual recommendations, virtual try-on, and an AI fashion stylist — across desktop, tablet, mobile browsers, and as an installable Progressive Web App (PWA).**

---

## 🚀 Overview
Lookify is an end-to-end AI fashion ecosystem bridging product discovery, virtual visualization, and simulated checkout. It pairs a **Flask Storefront & Business API** (`Frontend/server.py`, internal Port `8001`) and a **Streamlit AI Studio** (`app.py`, `pages/cart1.py`, `pages/tryon.py`, internal Port `8501` mounted at `/studio`) behind a **Unified-Origin Reverse Proxy Gateway** (`gateway.py`, Port `8000`) so laptops, tablets, Android phones, and iPhones all access the entire platform on a single origin with WebSocket support.

---

## ✨ Key Features
* **👔 Visual Fashion Recommendations (`/studio/`):** Upload a garment photo (or capture with your mobile camera) to find visually similar fashion items using pretrained **ResNet50 (ImageNet) + GlobalMaxPool2D** 2048-D L2-normalized embeddings and **Scikit-learn Brute-Force KNN**.
* **🪄 AI Virtual Try-On (`/studio/tryon`):** Upload your photo from mobile or desktop and preview garments via **IDM-VTON** (`yisol/IDM-VTON` on Hugging Face using `gradio_client`).
* **🛒 Cross-App Shopping Cart (`/studio/cart1` & Slide-Over Drawer):** Add items from the storefront, search, wishlist, visual recommender, or outfit suggestions, and hand off securely via UUID checkout tokens to the Flask checkout flow.
* **✨ AI Fashion Stylist (`/chatbot.html`):** Chat with Lookify's styling assistant backed by a secure Flask Gemini proxy (`/api/chat`).
* **🛍️ Dark Streetwear Storefront (`/index.html`):** Responsive Men, Women, Accessories, Search, Wishlist, Product Details, Profile, Order History, Order Tracking (`/track.html`), and simulated Checkout (`/payment.html`).
* **📱 Installable PWA:** Official centered square black LOOKIFY app icon, web manifest (`/manifest.webmanifest`), iOS Safari standalone metadata, safe-area support, and minimal safe-caching service worker (`/sw.js`).

---

## 🛠️ Tech Stack
* **Frontend:** Vanilla HTML5/CSS3/JS (`Frontend/css/lookify-responsive.css`, `Frontend/js/lookify-store.js`, `Frontend/js/lookify-pwa.js`) + Streamlit Multi-Page App
* **Backend & Gateway:** Python 3.11, Flask, Flask-CORS, Starlette, Uvicorn, HTTPX, WebSockets, ReportLab, python-dotenv
* **AI / ML:** TensorFlow / Keras (ResNet50), Scikit-learn (NearestNeighbors), Gradio Client (IDM-VTON), Google Gemini API (via backend proxy)
* **Storage:** JSON data store (`Frontend/database/users.json`, `Frontend/database/orders.json`, blocked from direct HTTP access) with automatic password hashing migration.

---

## 📦 Installation & Setup (Windows)

### 1. Navigate to the Project Root
Ensure your terminal is inside the `Lookify-main` directory (where `run_lookify.bat` and `app.py` live):
```powershell
cd "C:\Users\chara\Downloads\Lookify-main (1)\Lookify-main"
```

### 2. Create the Python 3.11 Virtual Environment & Install Dependencies
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Configure Environment Variables
Copy `.env.example` to `.env` and add your own keys if you want to enable optional external integrations:
- `GEMINI_API_KEY`: Enables the AI Fashion Stylist (`chatbot.html` via `/api/chat`).
- `HF_TOKEN` (optional): Higher rate limits for Hugging Face `yisol/IDM-VTON` Virtual Try-On.
- `ENABLE_EMAIL_SENDING=true` + SMTP credentials (optional): Enables PDF invoice emails on checkout (disabled by default for local testing).

### 4. Dataset & Model Artifacts (Required for Visual Search, Catalog Search & Outfit Suggestions)
The Kaggle **Fashion Product Images Dataset** (`styles.csv` + `fashion-dataset/images/`) and precomputed embeddings (`features.pkl`, `filenames.pkl`) are not bundled in the Git repository.
1. Download the dataset from [Kaggle: Fashion Product Images Dataset](https://www.kaggle.com/datasets/paramaggarwal/fashion-product-images-dataset).
2. Place `styles.csv` in the project root (`Lookify-main/styles.csv`) and the images folder at `Lookify-main/fashion-dataset/images/`.
3. Rebuild the ResNet50 embeddings:
   ```powershell
   .\.venv\Scripts\python.exe scripts\extract_features.py
   ```
> Note: The storefront, authentication, cart, checkout, profile, and chatbot all run even before the dataset is downloaded.

### 5. Run Lookify
From the `Lookify-main` project root (PowerShell or Command Prompt):
```powershell
.\run_lookify.bat
```
To restart running services cleanly after pulling updates:
```powershell
.\run_lookify.bat --restart
```

---

## 🌐 Application URLs (Unified Origin)
| Feature | Local URL |
|---|---|
| Main Website / Storefront | `http://localhost:8000` / `http://localhost:8000/index.html` |
| Login / Sign Up | `http://localhost:8000/signin.html` |
| AI Fashion Stylist | `http://localhost:8000/chatbot.html` |
| AI Fashion Recommender | `http://localhost:8000/studio/` |
| Shopping Cart | `http://localhost:8000/studio/cart1` |
| Virtual Try-On | `http://localhost:8000/studio/tryon` |

---

## 📱 Mobile Access & PWA Installation

### Same-Network Mobile Testing (Wi-Fi LAN)
1. Ensure your laptop and phone are on the **same Wi-Fi network** and Windows Firewall allows inbound TCP on port `8000`.
2. Run `.\run_lookify.bat` — the launcher automatically prints your laptop's LAN URL (e.g., `http://192.168.0.106:8000`).
3. Open `http://<YOUR-LAPTOP-LAN-IP>:8000` in Safari (iPhone) or Chrome (Android). Because `gateway.py` proxies both Flask and `/studio` over port `8000`, mobile devices never depend on `localhost` or cross-port URLs.

> **HTTPS Requirement for Full PWA Features:** Browsers restrict Service Worker registration and Android's native `beforeinstallprompt` install banner to `https://` origins (or `localhost` on the same machine). For production or full Android one-tap install + offline fallback on mobile, deploy Lookify behind an HTTPS reverse proxy (e.g., Nginx, Caddy, Cloudflare Tunnel, or Render/Railway TLS).

### Install on iPhone (iOS Safari)
1. Open your Lookify URL (`http://<LAN-IP>:8000` or `https://your-domain`) in **Safari**.
2. Tap the **Share** button (square with upward arrow).
3. Scroll down and tap **Add to Home Screen**.
4. Confirm the app name **Lookify** and the centered black **LOOKIFY** icon, then tap **Add**.

### Install on Android (Chrome / Edge)
1. Open your HTTPS Lookify URL in **Chrome** (or tap **Install Lookify App** in the Lookify footer or mobile drawer).
2. Confirm the native **Install** prompt (or open the browser `⋮` menu → **Install app** / **Add to Home screen**).
3. Launch **Lookify** from your Android Home Screen in standalone mode.

---

## 📁 Directory Structure
* `run_lookify.bat` — One-command launcher for Internal Flask (`8001`), Internal Streamlit (`8501`), and Unified Gateway (`8000`).
* `gateway.py` — Unified-origin HTTP & WebSocket reverse proxy gateway (`0.0.0.0:8000`).
* `studio_config.py` — Shared dynamic URL, image resolution, and mobile CSS helper for Streamlit AI Studio.
* `app.py` — Streamlit AI Fashion Recommender entry point (`/studio/`).
* `pages/cart1.py` — Streamlit Shopping Cart & Checkout Token handoff (`/studio/cart1`).
* `pages/tryon.py` — Streamlit Virtual Try-On (`/studio/tryon`, Hugging Face IDM-VTON).
* `Frontend/server.py` — Active Flask storefront, auth, search, suggestions, checkout, PWA routes, and Gemini proxy server.
* `Frontend/manifest.webmanifest`, `Frontend/sw.js`, `Frontend/offline.html` — PWA manifest, safe-caching service worker, and offline fallback.
* `Frontend/assets/icons/` — Official LOOKIFY favicon and PWA icon set (`16x16` to `512x512`, Apple Touch Icon, and maskable icons).
* `Frontend/css/lookify-responsive.css`, `Frontend/js/lookify-pwa.js` — Shared responsive breakpoints, safe-area rules, mobile nav drawer, and PWA registration.
* `Frontend/*.html` — Storefront, auth, profile, checkout, tracking, suggestions, and chatbot UI pages.
* `scripts/generate_pwa_icons.py` — Generates all official square LOOKIFY icons from `Frontend/assets/icons/lookify-logo-original.png`.
* `scripts/extract_features.py` — Standalone ResNet50 feature extraction script to regenerate `features.pkl` and `filenames.pkl`.
* `backend.py`, `Frontend/search_server.py`, `schema.sql` — Preserved legacy files (not required by active services).

---

## 👨‍💻 Developer
* **Name:** [Dhiraj Jadhav](https://dhirajjadhavportfolio.vercel.app/)
* **Role:** Developer — Lookify AI Fashion Studio
* **Portfolio:** https://dhirajjadhavportfolio.vercel.app/

---

*Developed by [Dhiraj Jadhav](https://dhirajjadhavportfolio.vercel.app/) · Lookify — AI Fashion Studio*