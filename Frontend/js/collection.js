/**
 * Lookify Dynamic Collection Controller (Vanilla JS)
 * Powers men.html, women.html, and accessories.html from the centralized /api/products catalog.
 */
(function (window) {
    'use strict';

    let config = {
        collection: 'men',
        gridId: 'collection-products',
        categoryBarId: 'category-filters',
        colorSelectId: 'filter-color',
        sizeSelectId: 'filter-size',
        priceSelectId: 'filter-price',
        sortSelectId: 'filter-sort',
        countId: 'collection-count',
        loadMoreBtnId: 'btn-load-more',
        completeGridId: 'complete-look-products',
    };

    let state = {
        category: 'all',
        color: '',
        size: '',
        maxPrice: '',
        sort: 'relevance',
        page: 1,
        limit: 12,
        total: 0,
        items: [],
        facetsLoaded: false,
    };

    function renderCard(p) {
        const img = LookifyStore.normalizeImage(p.image);
        const url = LookifyStore.productUrl(p.id);
        const wishActive = LookifyStore.isWishlisted(p.id);
        const hasDisc = p.original_price && p.original_price > p.price && p.discount_percent > 0;
        const escId = LookifyStore.escapeHtml(p.id);
        const escSize = LookifyStore.escapeHtml(p.default_size || 'M');
        const prodName = p.name || p.productDisplayName || `Lookify Style ${p.id}`;

        const infoLines = [];
        if (p.fit) infoLines.push(`<p>Fit: ${LookifyStore.escapeHtml(p.fit)}</p>`);
        if (p.material) infoLines.push(`<p>Material: ${LookifyStore.escapeHtml(p.material)}</p>`);
        if (p.season) infoLines.push(`<p>Season: ${LookifyStore.escapeHtml(p.season)}</p>`);
        if (p.usage) infoLines.push(`<p>Occasion: ${LookifyStore.escapeHtml(p.usage)}</p>`);

        return `
            <div class="card" style="cursor:pointer;" onclick="window.location.href='${url}'">
                <button class="col-wish-btn ${wishActive ? 'active' : ''}" data-wishlist-id="${escId}"
                    onclick="event.stopPropagation(); LookifyStore.toggleWishlistById('${escId}')" title="Save to Wishlist">
                    ${wishActive ? '♥' : '♡'}
                </button>
                <img src="${LookifyStore.escapeHtml(img)}" alt="${LookifyStore.escapeHtml(prodName)}" loading="lazy" onerror="this.src='./hoodie.jpg'">
                <h3>${LookifyStore.escapeHtml(prodName)}</h3>
                <p class="price">
                    ${LookifyStore.formatPrice(p.price)}
                    ${hasDisc ? `<span style="text-decoration:line-through;opacity:0.5;margin-left:6px;font-size:11px;">${LookifyStore.formatPrice(p.original_price)}</span>` : ''}
                    ${hasDisc ? `<span style="color:#E84A27;margin-left:6px;font-weight:700;font-size:11px;">${p.discount_percent}% OFF</span>` : ''}
                </p>
                <div class="info">
                    ${infoLines.join('')}
                    <div style="display:flex;gap:8px;margin-top:10px;">
                        <button class="col-quick-btn" onclick="event.stopPropagation(); LookifyStore.addToCartById('${escId}', '${escSize}', 1)">Add to Cart</button>
                        <a class="col-view-btn" href="${url}" onclick="event.stopPropagation()">Details</a>
                    </div>
                </div>
            </div>
        `;
    }

    function populateFacets(facets) {
        if (!facets || state.facetsLoaded) return;
        state.facetsLoaded = true;

        const catBar = document.getElementById(config.categoryBarId);
        if (catBar && Array.isArray(facets.categories)) {
            const buttons = [`<button class="active" data-cat="all" onclick="LookifyCollection.setCategory('all', this)">All</button>`];
            facets.categories.forEach((c) => {
                buttons.push(
                    `<button data-cat="${LookifyStore.escapeHtml(c)}" onclick="LookifyCollection.setCategory('${LookifyStore.escapeHtml(c)}', this)">${LookifyStore.escapeHtml(c)}</button>`
                );
            });
            catBar.innerHTML = buttons.join('');
        }

        const colorSel = document.getElementById(config.colorSelectId);
        if (colorSel && Array.isArray(facets.colors)) {
            colorSel.innerHTML = `<option value="">All Colors</option>` +
                facets.colors.map((c) => `<option value="${LookifyStore.escapeHtml(c.toLowerCase())}">${LookifyStore.escapeHtml(c)}</option>`).join('');
        }

        const sizeSel = document.getElementById(config.sizeSelectId);
        if (sizeSel && Array.isArray(facets.sizes)) {
            if (facets.sizes.length <= 1 && facets.sizes[0] === 'One Size') {
                sizeSel.style.display = 'none';
            } else {
                sizeSel.innerHTML = `<option value="">All Sizes</option>` +
                    facets.sizes.map((s) => `<option value="${LookifyStore.escapeHtml(s)}">${LookifyStore.escapeHtml(s)}</option>`).join('');
            }
        }
    }

    async function loadProducts(append) {
        const grid = document.getElementById(config.gridId);
        if (!grid) return;

        if (!append) {
            state.page = 1;
            state.items = [];
            grid.innerHTML = '<p style="grid-column:1/-1;text-align:center;color:#777;padding:40px 0;">Loading collection...</p>';
        }

        const params = new URLSearchParams();
        params.append('collection', config.collection);
        if (state.category && state.category !== 'all') params.append('category', state.category);
        if (state.color) params.append('color', state.color);
        if (state.size) params.append('size', state.size);
        if (state.maxPrice) params.append('max_price', state.maxPrice);
        if (state.sort) params.append('sort', state.sort);
        params.append('page', String(state.page));
        params.append('limit', String(state.limit));

        try {
            const res = await fetch(`/api/products?${params.toString()}`);
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}`);
            }
            const data = await res.json();
            populateFacets(data.facets);

            const batch = Array.isArray(data.results) ? data.results : [];
            LookifyStore.registerProducts(batch);
            state.total = Number(data.total || batch.length);
            state.items = append ? state.items.concat(batch) : batch;

            const countEl = document.getElementById(config.countId);
            if (countEl) {
                countEl.textContent = `Showing ${state.items.length} of ${state.total} styles`;
            }

            if (!state.items.length) {
                grid.innerHTML = `
                    <div style="grid-column:1/-1;text-align:center;padding:50px 20px;color:#888;">
                        <p style="margin-bottom:14px;">No products match the selected filters.</p>
                        <button onclick="LookifyCollection.resetFilters()" style="padding:10px 22px;background:#fff;color:#000;border:none;border-radius:6px;font-weight:700;cursor:pointer;">Reset Filters</button>
                    </div>
                `;
            } else {
                grid.innerHTML = state.items.map(renderCard).join('');
            }

            const loadMoreBtn = document.getElementById(config.loadMoreBtnId);
            if (loadMoreBtn) {
                loadMoreBtn.style.display = state.items.length < state.total ? 'inline-block' : 'none';
            }
        } catch (err) {
            console.error('[LookifyCollection] load failed:', err);
            grid.innerHTML = '<p style="grid-column:1/-1;text-align:center;color:#E84A27;">Unable to load products. Please ensure the Lookify server is running.</p>';
        }
    }

    async function loadCompleteLook(seed) {
        const container = document.getElementById(config.completeGridId);
        if (!container) return;
        try {
            const res = await fetch(`/api/suggestions?seed=${encodeURIComponent(seed)}&limit=3`);
            const items = await res.json();
            if (Array.isArray(items) && items.length) {
                container.innerHTML = items.map((item) => {
                    const img = LookifyStore.normalizeImage(item.image);
                    const url = LookifyStore.productUrl(item.id);
                    return `
                        <a class="card" href="${url}" style="display:block;cursor:pointer;">
                            <img src="${LookifyStore.escapeHtml(img)}" alt="${LookifyStore.escapeHtml(item.name)}" onerror="this.src='./hoodie.jpg'">
                            <h3>${LookifyStore.escapeHtml(item.name)}</h3>
                            <p class="price">${LookifyStore.formatPrice(item.price)}</p>
                        </a>
                    `;
                }).join('');
            }
        } catch (_) {
            // Keep existing fallback cards if request fails
        }
    }

    function init(userConfig) {
        config = Object.assign({}, config, userConfig || {});
        loadProducts(false);
        if (config.completeSeed) {
            loadCompleteLook(config.completeSeed);
        }
    }

    function setCategory(cat, btn) {
        state.category = cat;
        const bar = document.getElementById(config.categoryBarId);
        if (bar) {
            bar.querySelectorAll('button').forEach((b) => b.classList.remove('active'));
        }
        if (btn) btn.classList.add('active');
        loadProducts(false);
    }

    function onFilterChange() {
        const c = document.getElementById(config.colorSelectId);
        const s = document.getElementById(config.sizeSelectId);
        const p = document.getElementById(config.priceSelectId);
        const so = document.getElementById(config.sortSelectId);
        state.color = c ? c.value : '';
        state.size = s ? s.value : '';
        state.maxPrice = p ? p.value : '';
        state.sort = so ? so.value : 'relevance';
        loadProducts(false);
    }

    function resetFilters() {
        state.category = 'all';
        state.color = '';
        state.size = '';
        state.maxPrice = '';
        state.sort = 'relevance';
        ['colorSelectId', 'sizeSelectId', 'priceSelectId'].forEach((k) => {
            const el = document.getElementById(config[k]);
            if (el) el.value = '';
        });
        const so = document.getElementById(config.sortSelectId);
        if (so) so.value = 'relevance';
        const bar = document.getElementById(config.categoryBarId);
        if (bar) {
            bar.querySelectorAll('button').forEach((b, i) => b.classList.toggle('active', i === 0));
        }
        loadProducts(false);
    }

    function loadMore() {
        state.page += 1;
        loadProducts(true);
    }

    window.LookifyCollection = {
        init,
        setCategory,
        onFilterChange,
        resetFilters,
        loadMore,
    };
})(window);
