/**
 * Lookify Unified Storefront Client (Vanilla JS)
 * Connects Wishlist, Unified Cart (Flask <-> Streamlit), Navigation Badges,
 * Slide-Over Drawers, and Toast Notifications across all Lookify pages.
 */
(function (window) {
    'use strict';

    function getStudioBase() {
        const cfg = window.LOOKIFY_CONFIG || {};
        if (cfg.studioBase && typeof cfg.studioBase === 'string') {
            return cfg.studioBase.replace(/\/+$/, '');
        }
        if (cfg.unifiedOrigin) {
            return '/studio';
        }
        const port = cfg.streamlitPort || 8501;
        return `${window.location.protocol}//${window.location.hostname}:${port}`;
    }

    const WISHLIST_KEY = 'lookify_wishlist';
    const CART_ID_KEY = 'lookify_cart_id';
    const PINCODE_KEY = 'lookify_delivery_pincode';

    let state = {
        cartId: localStorage.getItem(CART_ID_KEY) || '',
        deliveryPincode: localStorage.getItem(PINCODE_KEY) || '',
        cartItems: [],
        cartCount: 0,
        cartSubtotal: 0,
        cartMrpTotal: 0,
        cartDiscount: 0,
        cartShipping: 0,
        cartTax: 0,
        cartTotal: 0,
        cartFreeThreshold: 1499,
        deliveryInfo: null,
        wishlist: [],
        productRegistry: Object.create(null),
    };

    function normalizeProductId(id) {
        if (id == null) return '';
        let s = String(id).trim();
        if (!s || ['none', 'null', 'nan', 'undefined'].includes(s.toLowerCase())) return '';
        if (/^\d+\.0+$/.test(s)) s = s.split('.')[0];
        return s;
    }

    function registerProduct(product) {
        if (!product || !product.id) return;
        const pid = normalizeProductId(product.id);
        if (pid) {
            state.productRegistry[pid] = product;
            state.productRegistry[pid.toLowerCase()] = product;
        }
    }

    function registerProducts(list) {
        if (!Array.isArray(list)) return;
        list.forEach(registerProduct);
    }

    function getRegisteredProduct(id) {
        const pid = normalizeProductId(id);
        if (!pid) return null;
        return state.productRegistry[pid] || state.productRegistry[pid.toLowerCase()] || null;
    }

    function safeJsonParse(str, fallback) {
        try {
            return JSON.parse(str);
        } catch (_) {
            return fallback;
        }
    }

    function escapeHtml(str) {
        return String(str == null ? '' : str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatPrice(val) {
        const num = Number(val) || 0;
        return '₹' + Math.round(num).toLocaleString('en-IN');
    }

    function productUrl(id) {
        return `product.html?id=${encodeURIComponent(normalizeProductId(id))}`;
    }

    function normalizeImage(img) {
        if (!img) return '/hoodie.jpg';
        if (img.startsWith('http://') || img.startsWith('https://') || img.startsWith('/')) {
            return img;
        }
        return '/' + img.replace(/^\.\//, '');
    }

    // --- TOAST NOTIFICATIONS ---
    function showToast(message, type) {
        let container = document.getElementById('lookify-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'lookify-toast-container';
            container.style.cssText =
                'position:fixed;bottom:28px;left:50%;transform:translateX(-50%);z-index:9999;display:flex;flex-direction:column;gap:8px;align-items:center;pointer-events:none;';
            document.body.appendChild(container);
        }
        const toast = document.createElement('div');
        const borderCol = type === 'error' ? '#E84A27' : '#fff';
        toast.style.cssText =
            `background:#111;color:#fff;border:1px solid ${borderCol};padding:12px 22px;border-radius:30px;font-size:13px;font-weight:600;letter-spacing:0.6px;box-shadow:0 10px 30px rgba(0,0,0,0.65);pointer-events:auto;transition:opacity 0.25s ease;`;
        toast.textContent = message;
        container.appendChild(toast);
        setTimeout(() => {
            toast.style.opacity = '0';
            setTimeout(() => toast.remove(), 260);
        }, 2600);
    }

    function getDeliveryPincode() {
        const stored = (state.deliveryPincode || localStorage.getItem(PINCODE_KEY) || '').trim();
        return /^[1-9][0-9]{5}$/.test(stored) ? stored : '';
    }

    function setDeliveryPincode(pin) {
        const clean = String(pin || '').trim();
        if (/^[1-9][0-9]{5}$/.test(clean)) {
            state.deliveryPincode = clean;
            localStorage.setItem(PINCODE_KEY, clean);
            return clean;
        }
        return '';
    }

    async function checkDeliveryPincode(pin, subtotal) {
        const clean = String(pin || '').trim();
        const sub = Number(subtotal != null ? subtotal : state.cartSubtotal || 0);
        const res = await fetch(`/api/delivery/check?pincode=${encodeURIComponent(clean)}&subtotal=${encodeURIComponent(sub)}`, {
            credentials: 'same-origin',
        });
        const data = await res.json();
        if (data && data.valid && data.serviceable) {
            setDeliveryPincode(data.pincode);
        }
        return { ok: res.ok, status: res.status, data };
    }

    // --- CART API ---
    function cartHeaders() {
        const h = { 'Content-Type': 'application/json' };
        if (state.cartId) h['X-Lookify-Cart-Id'] = state.cartId;
        const pin = getDeliveryPincode();
        if (pin) h['X-Lookify-Pincode'] = pin;
        return h;
    }

    function applyCartResponse(data) {
        if (!data) return;
        if (data.cart_id) {
            state.cartId = data.cart_id;
            localStorage.setItem(CART_ID_KEY, data.cart_id);
        }
        if (data.pincode && !getDeliveryPincode()) {
            setDeliveryPincode(data.pincode);
        }
        state.cartItems = Array.isArray(data.items) ? data.items : [];
        state.cartCount = Number(data.item_count || 0);
        state.cartSubtotal = Number(data.subtotal || 0);
        state.cartMrpTotal = Number(data.mrp_total || state.cartSubtotal);
        state.cartDiscount = Number(data.product_discount || 0);
        state.cartShipping = Number(data.shipping || 0);
        state.cartTax = Number(data.tax || 0);
        state.cartTotal = Number(data.total != null ? data.total : state.cartSubtotal);
        state.cartFreeThreshold = Number(data.free_delivery_threshold || 1499);
        state.deliveryInfo = data.delivery || null;
        updateBadges();
        updateCartLinks();
        renderCartDrawer();
        window.dispatchEvent(new CustomEvent('lookify:cart-updated', { detail: state }));
    }

    async function fetchCart() {
        try {
            const params = new URLSearchParams();
            if (state.cartId) params.set('cart_id', state.cartId);
            const pin = getDeliveryPincode();
            if (pin) params.set('pincode', pin);
            const qs = params.toString();
            const url = qs ? `/api/cart?${qs}` : '/api/cart';
            const res = await fetch(url, { credentials: 'same-origin', headers: cartHeaders() });
            if (res.ok) {
                const data = await res.json();
                applyCartResponse(data);
            }
        } catch (err) {
            console.warn('[LookifyStore] Could not fetch cart:', err);
        }
        return state;
    }

    async function addToCart(product, size, qty) {
        if (!product) return null;
        const pid = normalizeProductId(product.id || product.product_id);
        const payload = {
            cart_id: state.cartId || undefined,
            pincode: getDeliveryPincode() || undefined,
            id: pid,
            name: product.name || product.productDisplayName || 'Lookify Item',
            price: product.price,
            original_price: product.original_price || product.price,
            image: normalizeImage(product.image),
            size: size || product.default_size || (product.sizes && product.sizes[0]) || 'M',
            qty: Math.max(1, Number(qty) || 1),
            category: product.articleType || product.category || product.masterCategory || 'Fashion',
        };
        try {
            const res = await fetch('/api/cart/add', {
                method: 'POST',
                credentials: 'same-origin',
                headers: cartHeaders(),
                body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (res.ok && data.success) {
                applyCartResponse(data);
                showToast(`Added "${payload.name}" (${payload.size}) to Cart`);
                return data;
            }
            showToast(data.error || 'Could not add item to cart', 'error');
        } catch (err) {
            console.error('[LookifyStore] addToCart failed:', err);
            showToast('Unable to reach server. Please ensure Lookify is running.', 'error');
        }
        return null;
    }

    async function addToCartById(id, size, qty) {
        const prod = getRegisteredProduct(id);
        if (prod) {
            return addToCart(prod, size, qty);
        }
        const pid = normalizeProductId(id);
        if (!pid) return null;
        try {
            const res = await fetch(`/api/products/${encodeURIComponent(pid)}`);
            if (res.ok) {
                const data = await res.json();
                if (data && data.product) {
                    registerProduct(data.product);
                    return addToCart(data.product, size, qty);
                }
            }
        } catch (_) {}
        showToast('Could not locate product details', 'error');
        return null;
    }

    async function updateCartQty(id, size, qty) {
        const pid = normalizeProductId(id);
        try {
            const res = await fetch('/api/cart/update', {
                method: 'PUT',
                credentials: 'same-origin',
                headers: cartHeaders(),
                body: JSON.stringify({ cart_id: state.cartId || undefined, pincode: getDeliveryPincode() || undefined, id: pid, size, qty }),
            });
            if (res.ok) {
                applyCartResponse(await res.json());
            }
        } catch (err) {
            console.error('[LookifyStore] updateCartQty failed:', err);
        }
    }

    async function removeFromCart(id, size) {
        const pid = normalizeProductId(id);
        try {
            const res = await fetch('/api/cart/remove', {
                method: 'POST',
                credentials: 'same-origin',
                headers: cartHeaders(),
                body: JSON.stringify({ cart_id: state.cartId || undefined, pincode: getDeliveryPincode() || undefined, id: pid, size }),
            });
            if (res.ok) {
                applyCartResponse(await res.json());
                showToast('Item removed from cart');
            }
        } catch (err) {
            console.error('[LookifyStore] removeFromCart failed:', err);
        }
    }

    async function moveCartItemToWishlist(item) {
        if (!item) return;
        if (!isWishlisted(item.id)) {
            await toggleWishlist({
                id: item.id,
                name: item.name,
                productDisplayName: item.name,
                price: item.price,
                image: item.image,
                articleType: item.category,
                default_size: item.size,
            });
        }
        await removeFromCart(item.id, item.size);
        showToast(`Moved "${item.name}" to Wishlist`);
    }

    async function proceedToCheckout() {
        if (!state.cartItems.length) {
            showToast('Your cart is empty', 'error');
            return;
        }
        try {
            const res = await fetch('/api/init_checkout', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    mode: 'cart',
                    cart_id: state.cartId,
                    cart: state.cartItems,
                    pincode: getDeliveryPincode() || undefined,
                }),
            });
            const data = await res.json();
            if (res.ok && data.token) {
                window.location.href = `/payment.html?token=${encodeURIComponent(data.token)}`;
                return;
            }
            showToast(data.error || 'Checkout handoff failed', 'error');
        } catch (err) {
            console.error('[LookifyStore] checkout init failed:', err);
            showToast('Unable to start checkout', 'error');
        }
    }

    async function buyNow(product, size, qty) {
        if (!product) return;
        const pid = normalizeProductId(product.id || product.product_id);
        const chosenSize = size || product.default_size || (product.sizes && product.sizes[0]) || 'M';
        const chosenQty = Math.max(1, Math.min(20, Number(qty) || 1));
        try {
            const res = await fetch('/api/init_checkout', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    mode: 'buy_now',
                    items: [{ id: pid, size: chosenSize, qty: chosenQty }],
                    pincode: getDeliveryPincode() || undefined,
                }),
            });
            const data = await res.json();
            if (res.ok && data.token) {
                window.location.href = `/payment.html?token=${encodeURIComponent(data.token)}`;
                return;
            }
            showToast(data.error || 'Could not start Buy Now checkout', 'error');
        } catch (err) {
            console.error('[LookifyStore] buyNow failed:', err);
            showToast('Unable to start Buy Now checkout', 'error');
        }
    }

    function getVisualSearchUrl() {
        return `${getStudioBase()}/`;
    }

    function getStreamlitCartUrl() {
        const params = new URLSearchParams();
        if (state.cartId) params.set('cart_id', state.cartId);
        const pin = getDeliveryPincode();
        if (pin) params.set('pincode', pin);
        const qs = params.toString();
        const base = `${getStudioBase()}/cart1`;
        return qs ? `${base}?${qs}` : base;
    }

    function getTryOnUrl(productId) {
        return `${getStudioBase()}/tryon?product_id=${encodeURIComponent(productId)}`;
    }

    // --- WISHLIST ---
    function loadWishlistLocal() {
        const stored = safeJsonParse(localStorage.getItem(WISHLIST_KEY) || '[]', []);
        state.wishlist = Array.isArray(stored) ? stored : [];
        return state.wishlist;
    }

    function isWishlisted(id) {
        const target = normalizeProductId(id).toLowerCase();
        if (!target) return false;
        return state.wishlist.some((it) => normalizeProductId(it.id).toLowerCase() === target);
    }

    async function syncWishlistToBackend() {
        const localUser = safeJsonParse(localStorage.getItem('lookifyUserData') || 'null', null);
        if (!localUser || !localUser.email) return;
        try {
            await fetch('/api/update_user', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    email: localUser.email,
                    wishlist: state.wishlist,
                }),
            });
        } catch (_) {
            // Silent fallback when guest / unauthenticated
        }
    }

    async function toggleWishlist(product) {
        if (!product || !product.id) return false;
        const pid = normalizeProductId(product.id);
        const pidLow = pid.toLowerCase();
        const idx = state.wishlist.findIndex((it) => normalizeProductId(it.id).toLowerCase() === pidLow);
        let added = false;
        if (idx > -1) {
            state.wishlist.splice(idx, 1);
            showToast('Removed from Wishlist');
        } else {
            state.wishlist.push({
                id: pid,
                name: product.name || product.productDisplayName || 'Lookify Item',
                productDisplayName: product.productDisplayName || product.name || 'Lookify Item',
                price: product.price,
                original_price: product.original_price || product.price,
                image: normalizeImage(product.image),
                articleType: product.articleType || product.category || '',
                masterCategory: product.masterCategory || 'Apparel',
                default_size: product.default_size || 'M',
            });
            added = true;
            showToast('Saved to Wishlist');
        }
        localStorage.setItem(WISHLIST_KEY, JSON.stringify(state.wishlist));
        updateBadges();
        renderWishlistDrawer();
        document.querySelectorAll('[data-wishlist-id]').forEach((el) => {
            if (normalizeProductId(el.getAttribute('data-wishlist-id')).toLowerCase() === pidLow) {
                el.classList.toggle('active', added);
                const svg = el.querySelector('svg');
                if (svg) svg.classList.toggle('active', added);
                if (el.classList.contains('col-wish-btn')) {
                    el.textContent = added ? '♥' : '♡';
                }
            }
        });
        window.dispatchEvent(new CustomEvent('lookify:wishlist-updated', { detail: state.wishlist }));
        syncWishlistToBackend();
        return added;
    }

    async function toggleWishlistById(id) {
        const prod = getRegisteredProduct(id);
        if (prod) {
            return toggleWishlist(prod);
        }
        const pid = normalizeProductId(id);
        if (!pid) return false;
        try {
            const res = await fetch(`/api/products/${encodeURIComponent(pid)}`);
            if (res.ok) {
                const data = await res.json();
                if (data && data.product) {
                    registerProduct(data.product);
                    return toggleWishlist(data.product);
                }
            }
        } catch (_) {}
        return false;
    }

    // --- BADGES & NAV LINKS ---
    function updateBadges() {
        const wCount = state.wishlist.length;
        ['wishlist-count', 'wishlist-count-new', 'wishlist-badge'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.textContent = String(wCount);
        });
        document.querySelectorAll('.wishlist-count-badge').forEach((el) => {
            el.textContent = String(wCount);
        });

        const cCount = state.cartCount;
        ['cart-badge', 'cart-count'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.textContent = String(cCount);
        });
        document.querySelectorAll('.cart-count-badge').forEach((el) => {
            el.textContent = String(cCount);
        });
    }

    function updateCartLinks() {
        const cartUrl = getStreamlitCartUrl();
        const visualUrl = getVisualSearchUrl();
        const studioBase = getStudioBase();
        document.querySelectorAll('a[href*="localhost:8501/cart1"], a[data-studio-route="cart"]').forEach((a) => {
            if (!a.dataset.skipCartRewrite) {
                a.href = cartUrl;
            }
        });
        document.querySelectorAll('a[href*="localhost:8501/"], a[data-studio-route="/"]').forEach((a) => {
            if (a.getAttribute('href').includes('/cart1') || a.dataset.studioRoute === 'cart') return;
            a.href = visualUrl;
        });
        document.querySelectorAll('a[data-studio-route="tryon"]').forEach((a) => {
            a.href = `${studioBase}/tryon`;
        });
    }

    // --- DRAWERS (CART + WISHLIST) ---
    function injectDrawerStyles() {
        if (document.getElementById('lookify-store-drawer-styles')) return;
        const style = document.createElement('style');
        style.id = 'lookify-store-drawer-styles';
        style.textContent = `
            .lkf-drawer-overlay {
                position: fixed; inset: 0; background: rgba(0,0,0,0.65);
                backdrop-filter: blur(3px); z-index: 2500; display: none;
            }
            .lkf-drawer-overlay.active { display: block; }
            .lkf-drawer {
                position: fixed; top: 0; right: -430px; width: min(420px, 100vw); height: 100%;
                background: #0d0d0d; border-left: 1px solid #222; z-index: 2501;
                transition: right 0.35s cubic-bezier(0.165, 0.84, 0.44, 1);
                display: flex; flex-direction: column;
                padding: calc(22px + env(safe-area-inset-top)) calc(20px + env(safe-area-inset-right)) calc(22px + env(safe-area-inset-bottom)) calc(20px + env(safe-area-inset-left));
                color: #fff;
            }
            .lkf-drawer.open { right: 0; }
            .lkf-drawer-header {
                display: flex; justify-content: space-between; align-items: center;
                padding-bottom: 14px; border-bottom: 1px solid #242424; margin-bottom: 18px;
            }
            .lkf-drawer-header h3 { font-size: 16px; letter-spacing: 2px; font-weight: 800; }
            .lkf-drawer-close {
                background: none; border: none; color: #fff; font-size: 26px; cursor: pointer; line-height: 1;
            }
            .lkf-drawer-body { flex: 1; overflow-y: auto; }
            .lkf-drawer-item {
                display: flex; gap: 14px; padding: 14px 0; border-bottom: 1px solid #1d1d1d; align-items: center;
            }
            .lkf-drawer-item img {
                width: 68px; height: 86px; object-fit: cover; border-radius: 6px; cursor: pointer; flex-shrink: 0;
            }
            .lkf-drawer-info { flex: 1; min-width: 0; }
            .lkf-drawer-info h4 {
                font-size: 13px; font-weight: 700; margin-bottom: 4px; cursor: pointer;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
            }
            .lkf-drawer-info h4:hover { color: #E84A27; }
            .lkf-drawer-meta { font-size: 11px; color: #999; margin-bottom: 6px; }
            .lkf-drawer-price { font-size: 13px; font-weight: 700; color: #fff; }
            .lkf-qty-row { display: flex; align-items: center; gap: 8px; margin-top: 8px; }
            .lkf-qty-btn {
                width: 24px; height: 24px; border: 1px solid #333; background: #161616; color: #fff;
                border-radius: 4px; cursor: pointer; font-weight: 700;
            }
            .lkf-link-btn {
                background: none; border: none; color: #999; font-size: 11px; cursor: pointer;
                text-decoration: underline; padding: 0; margin-right: 10px;
            }
            .lkf-link-btn:hover { color: #E84A27; }
            .lkf-drawer-footer {
                border-top: 1px solid #242424; padding-top: 16px; margin-top: 12px;
            }
            .lkf-summary-row {
                display: flex; justify-content: space-between; margin-bottom: 8px; font-size: 13px; color: #bbb;
            }
            .lkf-summary-total {
                display: flex; justify-content: space-between; margin: 10px 0 16px; font-size: 16px; font-weight: 800; color: #fff;
            }
            .lkf-btn-primary {
                width: 100%; padding: 13px; background: #fff; color: #000; border: none;
                border-radius: 6px; font-weight: 800; font-size: 12px; letter-spacing: 1.5px;
                text-transform: uppercase; cursor: pointer; margin-bottom: 8px;
            }
            .lkf-btn-primary:hover { background: #E84A27; color: #fff; }
            .lkf-btn-secondary {
                width: 100%; padding: 11px; background: transparent; color: #fff; border: 1px solid #333;
                border-radius: 6px; font-weight: 700; font-size: 11px; letter-spacing: 1.2px;
                text-transform: uppercase; cursor: pointer; display: block; text-align: center;
            }
            .lkf-btn-secondary:hover { border-color: #fff; }
        `;
        document.head.appendChild(style);
    }

    function ensureDrawers() {
        injectDrawerStyles();
        if (!document.getElementById('lkf-cart-drawer')) {
            const overlay = document.createElement('div');
            overlay.id = 'lkf-drawer-overlay';
            overlay.className = 'lkf-drawer-overlay';
            overlay.onclick = closeAllDrawers;

            const cartDrawer = document.createElement('div');
            cartDrawer.id = 'lkf-cart-drawer';
            cartDrawer.className = 'lkf-drawer';
            cartDrawer.innerHTML = `
                <div class="lkf-drawer-header">
                    <h3>SHOPPING CART (<span id="lkf-drawer-cart-count">0</span>)</h3>
                    <button class="lkf-drawer-close" onclick="LookifyStore.closeAllDrawers()">×</button>
                </div>
                <div class="lkf-drawer-body" id="lkf-cart-drawer-items"></div>
                <div class="lkf-drawer-footer" id="lkf-cart-drawer-footer"></div>
            `;

            const wishDrawer = document.createElement('div');
            wishDrawer.id = 'lkf-wishlist-drawer';
            wishDrawer.className = 'lkf-drawer';
            wishDrawer.innerHTML = `
                <div class="lkf-drawer-header">
                    <h3>MY WISHLIST (<span id="lkf-drawer-wish-count">0</span>)</h3>
                    <button class="lkf-drawer-close" onclick="LookifyStore.closeAllDrawers()">×</button>
                </div>
                <div class="lkf-drawer-body" id="lkf-wishlist-drawer-items"></div>
            `;

            document.body.appendChild(overlay);
            document.body.appendChild(cartDrawer);
            document.body.appendChild(wishDrawer);
        }
    }

    function closeAllDrawers() {
        const ov = document.getElementById('lkf-drawer-overlay');
        if (ov) ov.classList.remove('active');
        const cd = document.getElementById('lkf-cart-drawer');
        if (cd) cd.classList.remove('open');
        const wd = document.getElementById('lkf-wishlist-drawer');
        if (wd) wd.classList.remove('open');
        const legacyWd = document.getElementById('wishlist-drawer');
        if (legacyWd) legacyWd.classList.remove('open');
        const legacyOv = document.getElementById('wishlist-overlay');
        if (legacyOv) legacyOv.classList.remove('active');
    }

    function openCartDrawer() {
        ensureDrawers();
        closeAllDrawers();
        renderCartDrawer();
        document.getElementById('lkf-drawer-overlay').classList.add('active');
        document.getElementById('lkf-cart-drawer').classList.add('open');
    }

    function openWishlistDrawer() {
        ensureDrawers();
        closeAllDrawers();
        renderWishlistDrawer();
        document.getElementById('lkf-drawer-overlay').classList.add('active');
        document.getElementById('lkf-wishlist-drawer').classList.add('open');
    }

    function renderCartDrawer() {
        const itemsEl = document.getElementById('lkf-cart-drawer-items');
        const footerEl = document.getElementById('lkf-cart-drawer-footer');
        const countEl = document.getElementById('lkf-drawer-cart-count');
        if (!itemsEl || !footerEl) return;

        if (countEl) countEl.textContent = String(state.cartCount);

        if (!state.cartItems.length) {
            itemsEl.innerHTML = `
                <div style="text-align:center;padding:50px 10px;color:#888;">
                    <p style="margin-bottom:16px;">Your shopping cart is empty.</p>
                    <button class="lkf-btn-secondary" onclick="LookifyStore.closeAllDrawers()">Continue Shopping</button>
                </div>
            `;
            footerEl.innerHTML = `
                <a class="lkf-btn-secondary" href="${getStreamlitCartUrl()}">Open AI Studio Cart</a>
            `;
            return;
        }

        itemsEl.innerHTML = state.cartItems.map((it) => {
            const img = normalizeImage(it.image || it.img);
            const pLink = productUrl(it.id);
            const lineTotal = (Number(it.price) || 0) * (Number(it.qty) || 1);
            return `
                <div class="lkf-drawer-item">
                    <img src="${escapeHtml(img)}" alt="${escapeHtml(it.name)}" onerror="this.src='/hoodie.jpg'" onclick="window.location.href='${pLink}'">
                    <div class="lkf-drawer-info">
                        <h4 onclick="window.location.href='${pLink}'">${escapeHtml(it.name)}</h4>
                        <div class="lkf-drawer-meta">Size: ${escapeHtml(it.size)} · ${escapeHtml(it.category || '')}</div>
                        <div class="lkf-drawer-price">${formatPrice(lineTotal)}</div>
                        <div class="lkf-qty-row">
                            <button class="lkf-qty-btn" onclick="LookifyStore.updateCartQty('${escapeHtml(it.id)}','${escapeHtml(it.size)}',${Number(it.qty) - 1})">−</button>
                            <span style="font-size:12px;min-width:18px;text-align:center;">${Number(it.qty)}</span>
                            <button class="lkf-qty-btn" onclick="LookifyStore.updateCartQty('${escapeHtml(it.id)}','${escapeHtml(it.size)}',${Number(it.qty) + 1})">+</button>
                            <button class="lkf-link-btn" style="margin-left:auto;" onclick='LookifyStore.moveCartItemToWishlist(${JSON.stringify(it).replace(/'/g, "&apos;")})'>Save</button>
                            <button class="lkf-link-btn" onclick="LookifyStore.removeFromCart('${escapeHtml(it.id)}','${escapeHtml(it.size)}')">Remove</button>
                        </div>
                    </div>
                </div>
            `;
        }).join('');

        const pin = getDeliveryPincode();
        const shipHtml = state.cartShipping === 0
            ? '<span style="color:#4ade80;">Free</span>'
            : formatPrice(state.cartShipping);
        const savingsHtml = state.cartDiscount > 0
            ? `<div class="lkf-summary-row"><span>Product Savings</span><span style="color:#4ade80;">−${formatPrice(state.cartDiscount)}</span></div>`
            : '';
        const pinHtml = pin
            ? `<div class="lkf-summary-row"><span>Delivery PIN (Simulated)</span><span style="color:#ddd;">${escapeHtml(pin)}</span></div>`
            : '';

        footerEl.innerHTML = `
            ${pinHtml}
            <div class="lkf-summary-row"><span>Subtotal</span><span>${formatPrice(state.cartSubtotal)}</span></div>
            ${savingsHtml}
            <div class="lkf-summary-row"><span>Shipping</span><span>${shipHtml}</span></div>
            <div class="lkf-summary-row"><span>Estimated GST (5%)</span><span>${formatPrice(state.cartTax)}</span></div>
            <div class="lkf-summary-total"><span>Total</span><span>${formatPrice(state.cartTotal || state.cartSubtotal)}</span></div>
            <button class="lkf-btn-primary" onclick="LookifyStore.proceedToCheckout()">Proceed to Checkout</button>
            <a class="lkf-btn-secondary" href="${getStreamlitCartUrl()}">Open AI Cart &amp; Try-On Studio</a>
        `;
    }

    function renderWishlistDrawer() {
        const itemsEl = document.getElementById('lkf-wishlist-drawer-items');
        const countEl = document.getElementById('lkf-drawer-wish-count');
        if (countEl) countEl.textContent = String(state.wishlist.length);
        if (!itemsEl) return;

        if (!state.wishlist.length) {
            itemsEl.innerHTML = '<p style="text-align:center;color:#888;margin-top:50px;">Your wishlist is empty.</p>';
            return;
        }

        itemsEl.innerHTML = state.wishlist.map((it) => {
            const img = normalizeImage(it.image);
            const pLink = productUrl(it.id);
            const safeObj = JSON.stringify(it).replace(/'/g, '&apos;');
            return `
                <div class="lkf-drawer-item">
                    <img src="${escapeHtml(img)}" alt="${escapeHtml(it.name || it.productDisplayName)}" onerror="this.src='/hoodie.jpg'" onclick="window.location.href='${pLink}'">
                    <div class="lkf-drawer-info">
                        <h4 onclick="window.location.href='${pLink}'">${escapeHtml(it.name || it.productDisplayName)}</h4>
                        <div class="lkf-drawer-price">${formatPrice(it.price)}</div>
                        <div style="margin-top:8px;display:flex;gap:10px;align-items:center;">
                            <button class="lkf-btn-primary" style="width:auto;padding:6px 12px;margin:0;font-size:10px;" onclick='LookifyStore.addToCart(${safeObj}, "${escapeHtml(it.default_size || 'M')}", 1)'>Add to Cart</button>
                            <button class="lkf-link-btn" onclick='LookifyStore.toggleWishlist(${safeObj})'>Remove</button>
                        </div>
                    </div>
                </div>
            `;
        }).join('');
    }

    // --- INIT ---
    function init() {
        loadWishlistLocal();
        ensureDrawers();
        updateBadges();
        updateCartLinks();
        fetchCart();

        if (window.location.hash === '#wishlist') {
            openWishlistDrawer();
        } else if (window.location.hash === '#cart') {
            openCartDrawer();
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    window.LookifyStore = {
        getState: () => state,
        normalizeProductId,
        registerProduct,
        registerProducts,
        getRegisteredProduct,
        fetchCart,
        addToCart,
        addToCartById,
        updateCartQty,
        removeFromCart,
        moveCartItemToWishlist,
        proceedToCheckout,
        buyNow,
        getDeliveryPincode,
        setDeliveryPincode,
        checkDeliveryPincode,
        getStudioBase,
        getVisualSearchUrl,
        getStreamlitCartUrl,
        getTryOnUrl,
        getWishlist: () => state.wishlist,
        isWishlisted,
        toggleWishlist,
        toggleWishlistById,
        openCartDrawer,
        openWishlistDrawer,
        closeAllDrawers,
        formatPrice,
        productUrl,
        normalizeImage,
        escapeHtml,
        showToast,
    };
})(window);
