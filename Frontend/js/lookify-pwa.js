/**
 * Lookify Progressive Web App & Responsive Mobile Navigation Controller
 * Registers /sw.js, handles native/manual PWA install prompts, and injects
 * the mobile navigation drawer without altering desktop layouts.
 */
(function (window, document) {
    'use strict';

    let deferredInstallPrompt = null;

    function isStandaloneMode() {
        return Boolean(
            (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
            window.navigator.standalone === true
        );
    }

    function isSecureForSW() {
        const h = window.location.hostname;
        return window.location.protocol === 'https:' || h === 'localhost' || h === '127.0.0.1';
    }

    function registerServiceWorker() {
        if (!('serviceWorker' in navigator) || !isSecureForSW()) return;
        window.addEventListener('load', () => {
            navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch((err) => {
                console.warn('[LookifyPWA] Service worker registration skipped/failed:', err);
            });
        });
    }

    function getStudioUrls() {
        if (window.LookifyStore && typeof window.LookifyStore.getVisualSearchUrl === 'function') {
            return {
                visualSearch: window.LookifyStore.getVisualSearchUrl(),
                cart: window.LookifyStore.getStreamlitCartUrl(),
                tryOn: `${window.LookifyStore.getStudioBase()}/tryon`,
            };
        }
        const cfg = window.LOOKIFY_CONFIG || {};
        const base = cfg.studioBase || (cfg.unifiedOrigin ? '/studio' : `${window.location.protocol}//${window.location.hostname}:${cfg.streamlitPort || 8501}`);
        return {
            visualSearch: `${base}/`,
            cart: `${base}/cart1`,
            tryOn: `${base}/tryon`,
        };
    }

    function detectPlatformGuide() {
        const ua = navigator.userAgent || '';
        const isIOS = /iPad|iPhone|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
        const isAndroid = /Android/i.test(ua);

        if (isIOS) {
            return {
                subtitle: 'iPhone / iPad Safari Installation',
                steps: [
                    'Tap the Share button at the bottom (or top) of Safari.',
                    'Scroll down and tap "Add to Home Screen".',
                    'Confirm the name "Lookify" with the LOOKIFY logo and tap "Add".',
                ],
            };
        }
        if (isAndroid) {
            return {
                subtitle: 'Android Chrome / Edge Installation',
                steps: [
                    'Tap the browser menu (three dots) in the top-right corner.',
                    'Tap "Install app" or "Add to Home screen".',
                    'Note: Chrome only shows native one-tap install over HTTPS (or localhost).',
                ],
            };
        }
        return {
            subtitle: 'Desktop Browser Installation',
            steps: [
                'Click the Install icon in the browser address bar (Chrome or Edge), or open the browser menu.',
                'Select "Install Lookify — AI Fashion Studio".',
                'When testing over LAN HTTP, deploy behind HTTPS for one-click install prompts.',
            ],
        };
    }

    function openInstallModal() {
        let overlay = document.getElementById('lkf-install-modal-overlay');
        const guide = detectPlatformGuide();
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = 'lkf-install-modal-overlay';
            overlay.className = 'lkf-install-modal-overlay';
            overlay.addEventListener('click', (e) => {
                if (e.target === overlay) closeInstallModal();
            });
            document.body.appendChild(overlay);
        }

        overlay.innerHTML = `
            <div class="lkf-install-modal" role="dialog" aria-modal="true" aria-labelledby="lkf-install-title">
                <div class="lkf-install-modal-head">
                    <img src="/assets/icons/icon-192x192.png" alt="Lookify App Icon">
                    <div>
                        <h3 id="lkf-install-title">Install Lookify</h3>
                        <p>${guide.subtitle}</p>
                    </div>
                </div>
                <ol class="lkf-install-steps">
                    ${guide.steps.map((s) => `<li>${s}</li>`).join('')}
                </ol>
                <button type="button" class="lkf-install-close-btn" onclick="LookifyPWA.closeInstallModal()">Got It</button>
            </div>
        `;
        overlay.classList.add('open');
    }

    function closeInstallModal() {
        const overlay = document.getElementById('lkf-install-modal-overlay');
        if (overlay) overlay.classList.remove('open');
    }

    async function triggerInstall() {
        if (isStandaloneMode()) return;
        if (deferredInstallPrompt) {
            try {
                deferredInstallPrompt.prompt();
                const choice = await deferredInstallPrompt.userChoice;
                if (choice && choice.outcome === 'accepted') {
                    deferredInstallPrompt = null;
                    updateInstallButtons();
                }
                return;
            } catch (_) {
                // Fall back to instructions modal if browser declines prompt()
            }
        }
        openInstallModal();
    }

    function updateInstallButtons() {
        const hidden = isStandaloneMode();
        document.querySelectorAll('[data-lkf-install-btn]').forEach((btn) => {
            btn.style.display = hidden ? 'none' : 'inline-flex';
        });
        document.querySelectorAll('.lkf-install-drawer-btn, .lkf-install-footer-wrap').forEach((wrap) => {
            wrap.style.display = hidden ? 'none' : '';
        });
    }

    function createInstallButton(extraClass) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `lkf-install-btn ${extraClass || ''}`.trim();
        btn.setAttribute('data-lkf-install-btn', 'true');
        btn.innerHTML = '<img src="/assets/icons/icon-192x192.png" alt="" aria-hidden="true"><span>Install Lookify App</span>';
        btn.addEventListener('click', triggerInstall);
        return btn;
    }

    function syncDrawerCounts() {
        const state = window.LookifyStore ? window.LookifyStore.getState() : null;
        const wEl = document.getElementById('lkf-mobile-wish-count');
        const cEl = document.getElementById('lkf-mobile-cart-count');
        if (state) {
            if (wEl) wEl.textContent = String((state.wishlist || []).length);
            if (cEl) cEl.textContent = String(state.cartCount || 0);
        }
    }

    function openMobileDrawer() {
        const overlay = document.getElementById('lkf-mobile-drawer-overlay');
        const drawer = document.getElementById('lkf-mobile-drawer');
        if (!overlay || !drawer) return;
        syncDrawerCounts();
        const studio = getStudioUrls();
        const vsLink = drawer.querySelector('[data-lkf-drawer-studio="visual"]');
        const cartLink = drawer.querySelector('[data-lkf-drawer-studio="cart"]');
        const tryonLink = drawer.querySelector('[data-lkf-drawer-studio="tryon"]');
        if (vsLink) vsLink.href = studio.visualSearch;
        if (cartLink) cartLink.href = studio.cart;
        if (tryonLink) tryonLink.href = studio.tryOn;
        overlay.classList.add('active');
        drawer.classList.add('open');
        document.body.style.overflow = 'hidden';
    }

    function closeMobileDrawer() {
        const overlay = document.getElementById('lkf-mobile-drawer-overlay');
        const drawer = document.getElementById('lkf-mobile-drawer');
        if (overlay) overlay.classList.remove('active');
        if (drawer) drawer.classList.remove('open');
        document.body.style.overflow = '';
    }

    function injectMobileNavigation() {
        const nav = document.getElementById('navbar');
        if (!nav || document.getElementById('lkf-mobile-menu-btn')) return;

        const menuBtn = document.createElement('button');
        menuBtn.type = 'button';
        menuBtn.id = 'lkf-mobile-menu-btn';
        menuBtn.className = 'lkf-mobile-menu-btn';
        menuBtn.setAttribute('aria-label', 'Open navigation menu');
        menuBtn.innerHTML = `
            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <line x1="3" y1="6" x2="21" y2="6"></line>
                <line x1="3" y1="12" x2="21" y2="12"></line>
                <line x1="3" y1="18" x2="21" y2="18"></line>
            </svg>
        `;
        menuBtn.addEventListener('click', openMobileDrawer);
        nav.insertBefore(menuBtn, nav.firstChild);

        const studio = getStudioUrls();

        const overlay = document.createElement('div');
        overlay.id = 'lkf-mobile-drawer-overlay';
        overlay.className = 'lkf-mobile-drawer-overlay';
        overlay.addEventListener('click', closeMobileDrawer);

        const drawer = document.createElement('aside');
        drawer.id = 'lkf-mobile-drawer';
        drawer.className = 'lkf-mobile-drawer';
        drawer.setAttribute('aria-label', 'Lookify Mobile Menu');
        drawer.innerHTML = `
            <div class="lkf-mobile-drawer-head">
                <img class="lkf-mobile-drawer-logo" src="/assets/icons/lookify-logo-original.png" alt="LOOKIFY">
                <button type="button" class="lkf-mobile-drawer-close" aria-label="Close navigation menu">&times;</button>
            </div>

            <div class="lkf-mobile-nav-section-label">Shop Collections</div>
            <div class="lkf-mobile-nav-list">
                <a class="lkf-mobile-nav-link" href="/index.html"><span>Home Storefront</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" href="/women.html"><span>Women</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" href="/men.html"><span>Men</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" href="/accessories.html"><span>Accessories</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" href="/index.html#search-section"><span>Search Catalog</span><span>→</span></a>
            </div>

            <div class="lkf-mobile-nav-section-label">AI Fashion Studio</div>
            <div class="lkf-mobile-nav-list">
                <a class="lkf-mobile-nav-link" data-lkf-drawer-studio="visual" href="${studio.visualSearch}"><span>Visual Search (Camera)</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" data-lkf-drawer-studio="tryon" href="${studio.tryOn}"><span>Virtual Try-On</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" href="/chatbot.html"><span>AI Stylist</span><span>→</span></a>
            </div>

            <div class="lkf-mobile-nav-section-label">Bag &amp; Account</div>
            <div class="lkf-mobile-nav-list">
                <button type="button" class="lkf-mobile-nav-link" id="lkf-drawer-open-cart">
                    <span>Shopping Cart</span>
                    <span class="lkf-mobile-nav-pill" id="lkf-mobile-cart-count">0</span>
                </button>
                <a class="lkf-mobile-nav-link" data-lkf-drawer-studio="cart" href="${studio.cart}"><span>AI Studio Cart</span><span>→</span></a>
                <button type="button" class="lkf-mobile-nav-link" id="lkf-drawer-open-wish">
                    <span>Wishlist</span>
                    <span class="lkf-mobile-nav-pill" id="lkf-mobile-wish-count">0</span>
                </button>
                <a class="lkf-mobile-nav-link" href="/profile.html"><span>Profile &amp; Orders</span><span>→</span></a>
                <a class="lkf-mobile-nav-link" href="/signin.html"><span>Sign In / Member Access</span><span>→</span></a>
            </div>

            <div class="lkf-install-drawer-btn"></div>
        `;

        drawer.querySelector('.lkf-mobile-drawer-close').addEventListener('click', closeMobileDrawer);
        drawer.querySelector('#lkf-drawer-open-cart').addEventListener('click', () => {
            closeMobileDrawer();
            if (window.LookifyStore) window.LookifyStore.openCartDrawer();
        });
        drawer.querySelector('#lkf-drawer-open-wish').addEventListener('click', () => {
            closeMobileDrawer();
            if (window.LookifyStore) window.LookifyStore.openWishlistDrawer();
        });
        drawer.querySelectorAll('a.lkf-mobile-nav-link').forEach((a) => {
            a.addEventListener('click', closeMobileDrawer);
        });

        drawer.querySelector('.lkf-install-drawer-btn').appendChild(createInstallButton());
        document.body.appendChild(overlay);
        document.body.appendChild(drawer);
        syncDrawerCounts();
    }

    function injectFooterInstallButton() {
        const footer = document.querySelector('footer');
        if (!footer || footer.querySelector('.lkf-install-footer-wrap')) return;
        const wrap = document.createElement('div');
        wrap.className = 'lkf-install-footer-wrap';
        wrap.appendChild(createInstallButton());
        footer.appendChild(wrap);
    }

    window.addEventListener('beforeinstallprompt', (e) => {
        e.preventDefault();
        deferredInstallPrompt = e;
        updateInstallButtons();
    });

    window.addEventListener('appinstalled', () => {
        deferredInstallPrompt = null;
        closeInstallModal();
        updateInstallButtons();
    });

    window.addEventListener('lookify:cart-updated', syncDrawerCounts);
    window.addEventListener('lookify:wishlist-updated', syncDrawerCounts);
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeMobileDrawer();
            closeInstallModal();
        }
    });

    function init() {
        injectMobileNavigation();
        injectFooterInstallButton();
        updateInstallButtons();
        if (window.LookifyStore && typeof window.LookifyStore.updateCartLinks === 'function') {
            window.LookifyStore.updateCartLinks();
        }
    }

    registerServiceWorker();

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    window.LookifyPWA = {
        isStandaloneMode,
        triggerInstall,
        openInstallModal,
        closeInstallModal,
        openMobileDrawer,
        closeMobileDrawer,
    };
})(window, document);
