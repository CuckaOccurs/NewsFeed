// ═════════════════════════════════════════════════════════════════════════════
// NewsFeed V5 — Map-first, glass panel overlay
// ═════════════════════════════════════════════════════════════════════════════

const state = {
    articles: [],
    feeds: [],
    keywords: [],
    config: {},
    selectedArticle: null,
    openPanels: new Set(),
    filters: { status: 'inbox', thread: 'all', search: '' }
};

// ─────────────────────────────────────────────────────────────────────────────
// INIT
// ─────────────────────────────────────────────────────────────────────────────

async function init() {
    try {
        await loadConfig();
        await Promise.all([loadArticles(), loadFeeds(), loadKeywords(), loadStats()]);

        document.getElementById('splash').style.display = 'none';
        document.getElementById('top-bar').style.display = 'flex';
        document.getElementById('map-controls').style.display = 'flex';
        document.getElementById('ticker').style.display = 'flex';

        setupEventListeners();
        populateSettings();
        initMap();
        updateTicker();
        setInterval(updateTicker, 60000);

        // Open inbox by default
        openPanel('inbox');
    } catch (err) {
        console.error('Init failed:', err);
        showError('Failed to initialize: ' + err.message);
    }
}

function showError(msg) {
    document.getElementById('splash').innerHTML =
        `<div class="splash-content" style="color:#e01b24"><h1>Error</h1><p>${msg}</p></div>`;
}

// ─────────────────────────────────────────────────────────────────────────────
// API
// ─────────────────────────────────────────────────────────────────────────────

async function api(endpoint, options = {}) {
    const resp = await fetch(`/api${endpoint}`, {
        method: options.method || 'GET',
        headers: { 'Content-Type': 'application/json', ...options.headers },
        body: options.body ? JSON.stringify(options.body) : undefined
    });
    if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.error || `HTTP ${resp.status}`);
    }
    return resp.json();
}

async function loadConfig() {
    state.config = await api('/config');
    applyTheme(state.config?.app?.theme || 'dark');
}

function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme === 'light' ? 'light' : 'dark');
    const sel = document.getElementById('theme-select');
    if (sel) sel.value = theme;
}

async function loadArticles() {
    let url = `/articles?status=${state.filters.status}&limit=1000`;
    if (state.filters.search) url += `&search=${encodeURIComponent(state.filters.search)}`;
    const resp = await api(url);
    state.articles = resp.articles || [];
}

async function loadFeeds() {
    const resp = await api('/feeds');
    state.feeds = resp.feeds || [];
}

async function loadKeywords() {
    const resp = await api('/keywords');
    state.keywords = resp.keywords || [];
}

async function loadStats() {
    try {
        const resp = await api('/stats');
        document.getElementById('stat-articles').textContent = `${resp.total_articles} articles`;
        document.getElementById('stat-inbox').textContent = `${resp.by_status?.inbox || 0} inbox`;
    } catch {}
}

// ─────────────────────────────────────────────────────────────────────────────
// PANEL MANAGEMENT
// ─────────────────────────────────────────────────────────────────────────────

function openPanel(name) {
    const panel = document.getElementById(`panel-${name}`);
    if (!panel) return;

    // Close panels that conflict positionally
    const pos = panelPosition(name);
    state.openPanels.forEach(open => {
        if (panelPosition(open) === pos) closePanel(open);
    });

    panel.style.display = 'flex';
    state.openPanels.add(name);

    document.querySelectorAll('.panel-btn').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.panel === name ||
            [...state.openPanels].includes(btn.dataset.panel));
    });

    // Render content
    if (name === 'inbox')    renderArticles();
    if (name === 'board')    renderBoard();
    if (name === 'threads')  renderThreads();
    if (name === 'feeds')    renderFeeds();
}

function closePanel(name) {
    const panel = document.getElementById(`panel-${name}`);
    if (panel) panel.style.display = 'none';
    state.openPanels.delete(name);
}

function togglePanel(name) {
    if (state.openPanels.has(name)) {
        closePanel(name);
        // Update button state
        document.querySelectorAll('.panel-btn').forEach(btn => {
            if (btn.dataset.panel === name) btn.classList.remove('active');
        });
    } else {
        openPanel(name);
    }
}

function panelPosition(name) {
    if (['inbox', 'threads', 'feeds'].includes(name)) return 'left';
    if (['settings'].includes(name)) return 'right';
    if (['board'].includes(name)) return 'wide';
    return 'left';
}

// ─────────────────────────────────────────────────────────────────────────────
// RENDERING
// ─────────────────────────────────────────────────────────────────────────────

function renderArticles() {
    const container = document.getElementById('articles-list');
    if (!state.articles.length) {
        container.innerHTML = '<div style="padding:1.5rem;text-align:center;color:#606070;font-size:0.8rem">No articles found</div>';
        return;
    }
    container.innerHTML = state.articles.map(a => `
        <div class="article-card ${state.selectedArticle?.id === a.id ? 'selected' : ''}"
             onclick="selectArticle(${a.id})">
            <div class="article-header">
                <div class="article-title">${escapeHtml(a.title)}</div>
                <div class="article-score">${a.score}/10</div>
                ${pedodictStatusBadge(a.threads)}
            </div>
            <div class="article-threads">
                ${(a.threads||[]).map(t => `<span class="thread-tag">${t}</span>`).join('')}
            </div>
            <div class="article-meta">
                <span>${new Date(a.published_at).toLocaleDateString()}</span>
                <a href="${a.link}" target="_blank" class="article-source" onclick="event.stopPropagation()">
                    ${safeHostname(a.link)}
                </a>
            </div>
        </div>
    `).join('');
}

function renderFeeds() {
    const container = document.getElementById('feeds-list');
    if (!state.feeds.length) {
        container.innerHTML = '<div style="padding:1rem;font-size:0.8rem;color:#606070">No feeds. Click + Add to get started.</div>';
        return;
    }
    container.innerHTML = state.feeds.map(f => `
        <div class="feed-card">
            <div class="feed-name">${escapeHtml(f.name)}</div>
            <div class="feed-url">${escapeHtml(f.url)}</div>
            <div class="feed-status">
                <span style="color:${f.enabled ? '#26a269' : '#606070'}">${f.enabled ? 'Active' : 'Disabled'}</span>
                <span>Last: ${f.last_fetch ? new Date(f.last_fetch).toLocaleTimeString() : 'Never'}</span>
            </div>
            <div class="feed-actions">
                <button class="btn btn-secondary btn-sm" onclick="toggleFeed(${f.id})">${f.enabled ? 'Disable' : 'Enable'}</button>
                <button class="btn btn-danger btn-sm" onclick="deleteFeed(${f.id})">Delete</button>
            </div>
        </div>
    `).join('');
}

function renderThreads() {
    const container = document.getElementById('threads-container');
    const threads = {};
    state.keywords.forEach(kw => {
        if (!threads[kw.thread]) threads[kw.thread] = [];
        threads[kw.thread].push(kw);
    });
    container.innerHTML = Object.entries(threads).map(([thread, kws]) => `
        <div class="thread-card">
            <h3>${thread.charAt(0).toUpperCase() + thread.slice(1)}</h3>
            <div class="keywords-list">
                ${kws.map(kw => `
                    <span class="keyword-chip ${kw.enabled ? '' : 'disabled'}">
                        ${escapeHtml(kw.term)} (${kw.score})
                        <button onclick="deleteKeyword(${kw.id})" title="Remove">&times;</button>
                    </span>
                `).join('')}
            </div>
        </div>
    `).join('');
}

async function renderBoard() {
    const statusMap = { 'inbox':'board-inbox', 'in-review':'board-review', 'verified':'board-verified', 'published':'board-published' };
    let allArticles = [];
    try {
        const resp = await api('/articles?status=all&limit=1000');
        allArticles = resp.articles || [];
    } catch {}

    Object.entries(statusMap).forEach(([status, id]) => {
        const container = document.getElementById(id);
        if (!container) return;
        const arts = allArticles.filter(a => a.status === status);
        container.innerHTML = arts.length
            ? arts.map(a => `
                <div class="board-card" onclick="selectArticle(${a.id})">
                    <div style="font-weight:600">${escapeHtml(a.title.substring(0, 55))}</div>
                    <div style="font-size:0.7rem;color:#a8a8b0;margin-top:0.3rem">${a.score}/10</div>
                </div>`).join('')
            : '<div style="font-size:0.72rem;color:#606070;padding:0.4rem">Empty</div>';
    });
}

// ─────────────────────────────────────────────────────────────────────────────
// ARTICLE DETAIL
// ─────────────────────────────────────────────────────────────────────────────

async function selectArticle(articleId) {
    try {
        const resp = await api(`/articles/${articleId}`);
        state.selectedArticle = resp;

        document.getElementById('detail-content').innerHTML = `
            <div class="detail-title">${escapeHtml(resp.title)}</div>
            <div class="detail-meta">
                <div class="detail-meta-item"><strong>Status:</strong>
                    <select onchange="updateArticleStatus(${articleId}, this.value)" class="glass-select" style="margin-left:0.4rem">
                        ${['inbox','in-review','verified','published','archived'].map(s =>
                            `<option value="${s}" ${resp.status===s?'selected':''}>${s}</option>`
                        ).join('')}
                    </select>
                </div>
                <div class="detail-meta-item"><strong>Score:</strong> ${resp.score}/10</div>
                <div class="detail-meta-item"><strong>Threads:</strong> ${(resp.threads||[]).join(', ') || 'none'}</div>
                <div class="detail-meta-item"><strong>Published:</strong> ${new Date(resp.published_at).toLocaleString()}</div>
                <div class="detail-meta-item"><strong>Source:</strong>
                    <a href="${resp.link}" target="_blank" class="detail-meta-link">${safeHostname(resp.link)}</a>
                </div>
            </div>
            <div class="detail-section">
                <h4>Summary</h4>
                <div class="detail-description">${escapeHtml(resp.description || '(No description)')}</div>
            </div>
            <div class="detail-section">
                <h4>Notes</h4>
                <div class="detail-notes">
                    <textarea id="note-text" placeholder="Add research notes..."></textarea>
                    <button onclick="addNote(${articleId})" class="btn btn-primary btn-sm">Add Note</button>
                </div>
                ${(resp.notes||[]).map(n => `
                    <div style="background:rgba(255,255,255,0.05);padding:0.5rem;margin-top:0.4rem;border-radius:0.25rem;font-size:0.75rem">
                        <div style="color:#606070;font-size:0.65rem">${new Date(n.created_at).toLocaleString()}</div>
                        <div style="margin:0.2rem 0">${escapeHtml(n.text)}</div>
                        <button onclick="deleteNote(${articleId},${n.id})" class="btn btn-danger btn-sm">Delete</button>
                    </div>`).join('')}
            </div>
            <div class="detail-actions">
                <button onclick="window.open('${resp.link}','_blank')" class="btn btn-primary">Open Article</button>
                <button onclick="exportArticle(${articleId})" class="btn btn-secondary">Export</button>
                <button onclick="scanAndShowPedodict(${articleId})" class="btn btn-secondary" id="pedoscan-btn-${articleId}">Scan Coded Terms</button>
                <button onclick="openPublishModal(${articleId})" class="btn btn-accent">Publish</button>
            </div>
            <div id="pedodict-scan-result-${articleId}" class="pedodict-scan-result" style="display:none"></div>
        `;

        // Show detail panel (right side)
        document.getElementById('panel-detail').style.display = 'flex';

        // Highlight selected card
        document.querySelectorAll('.article-card').forEach(c => c.classList.remove('selected'));
        const clickedCard = event?.target?.closest?.('.article-card');
        if (clickedCard) clickedCard.classList.add('selected');

    } catch (err) {
        showNotification('Failed to load article: ' + err.message, 'error');
    }
}

async function updateArticleStatus(articleId, status) {
    try {
        await api(`/articles/${articleId}/status`, { method: 'POST', body: { status } });
        const a = state.articles.find(a => a.id === articleId);
        if (a) a.status = status;
        if (state.filters.status !== 'all' && status !== state.filters.status) {
            await loadArticles();
            renderArticles();
        }
    } catch (err) {
        showNotification('Failed to update status: ' + err.message, 'error');
    }
}

async function addNote(articleId) {
    const text = document.getElementById('note-text').value.trim();
    if (!text) return;
    try {
        await api(`/articles/${articleId}/note`, { method: 'POST', body: { text } });
        document.getElementById('note-text').value = '';
        await selectArticle(articleId);
        showNotification('Note added');
    } catch (err) {
        showNotification('Failed to add note: ' + err.message, 'error');
    }
}

async function deleteNote(articleId, noteId) {
    if (!confirm('Delete this note?')) return;
    try {
        await api(`/articles/${articleId}/note/${noteId}`, { method: 'DELETE' });
        await selectArticle(articleId);
    } catch (err) {
        showNotification('Failed to delete note: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// FEED MANAGEMENT
// ─────────────────────────────────────────────────────────────────────────────

async function addFeed() {
    const name = prompt('Feed name:');
    if (!name) return;
    const url = prompt('Feed URL:');
    if (!url) return;
    try {
        await api('/feeds', { method: 'POST', body: { name, url } });
        showNotification('Feed added — fetching...');
        api('/feeds/refresh', { method: 'POST' }).catch(() => {});
        await loadFeeds();
        renderFeeds();
    } catch (err) {
        showNotification('Failed to add feed: ' + err.message, 'error');
    }
}

async function toggleFeed(feedId) {
    try {
        await api(`/feeds/${feedId}/toggle`, { method: 'POST' });
        await loadFeeds();
        renderFeeds();
    } catch (err) {
        showNotification('Failed to toggle feed: ' + err.message, 'error');
    }
}

async function deleteFeed(feedId) {
    if (!confirm('Delete this feed?')) return;
    try {
        await api(`/feeds/${feedId}`, { method: 'DELETE' });
        await loadFeeds();
        renderFeeds();
        showNotification('Feed deleted');
    } catch (err) {
        showNotification('Failed to delete feed: ' + err.message, 'error');
    }
}

async function refreshFeeds() {
    try {
        showNotification('Fetching feeds...');
        await api('/feeds/refresh', { method: 'POST' });
        setTimeout(async () => {
            await loadArticles();
            await loadStats();
            renderArticles();
            showNotification('Feeds refreshed');
        }, 3000);
    } catch (err) {
        showNotification('Failed to refresh: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// KEYWORDS
// ─────────────────────────────────────────────────────────────────────────────

async function deleteKeyword(keywordId) {
    if (!confirm('Remove this keyword?')) return;
    try {
        await api(`/keywords/${keywordId}`, { method: 'DELETE' });
        await loadKeywords();
        renderThreads();
        showNotification('Keyword removed');
    } catch (err) {
        showNotification('Failed to remove keyword: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// SETTINGS
// ─────────────────────────────────────────────────────────────────────────────

function populateSettings() {
    if (!state.config) return;
    const poll = document.getElementById('poll-interval');
    if (poll && state.config.feeds) poll.value = state.config.feeds.poll_interval_seconds;
    const ret = document.getElementById('retention-days');
    if (ret && state.config.articles) ret.value = state.config.articles.retention_days;
    const theme = document.getElementById('theme-select');
    if (theme && state.config.app) theme.value = state.config.app.theme;
}

async function saveSettings() {
    try {
        const updates = {
            feeds: { poll_interval_seconds: parseInt(document.getElementById('poll-interval').value) || 300 },
            articles: { retention_days: parseInt(document.getElementById('retention-days').value) || 3 }
        };
        await api('/config', { method: 'POST', body: updates });
        showNotification('Settings saved');
    } catch (err) {
        showNotification('Failed to save settings: ' + err.message, 'error');
    }
}

async function resetSettings() {
    if (!confirm('Reset all settings to defaults?')) return;
    try {
        const resp = await api('/config/reset', { method: 'POST', body: {} });
        document.getElementById('poll-interval').value = resp.config.feeds.poll_interval_seconds;
        document.getElementById('retention-days').value = resp.config.articles.retention_days;
        document.getElementById('theme-select').value = resp.config.app.theme;
        applyTheme(resp.config.app.theme);
        showNotification('Settings reset');
    } catch (err) {
        showNotification('Failed to reset settings: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// EXPORT
// ─────────────────────────────────────────────────────────────────────────────

async function exportArticle(articleId) {
    const a = state.selectedArticle;
    if (!a) return;
    const content = `# ${a.title}\n\n**Source:** ${a.link}\n**Status:** ${a.status}\n**Score:** ${a.score}/10\n**Threads:** ${(a.threads||[]).join(', ')}\n**Published:** ${new Date(a.published_at).toLocaleString()}\n\n## Summary\n${a.description||''}\n${a.notes?.length?'\n## Notes\n'+a.notes.map(n=>`- ${n.text}`).join('\n'):''}`;
    const blob = new Blob([content], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const el = document.createElement('a');
    el.href = url; el.download = `article-${articleId}.md`;
    document.body.appendChild(el); el.click();
    document.body.removeChild(el);
    URL.revokeObjectURL(url);
    showNotification('Exported');
}

// ─────────────────────────────────────────────────────────────────────────────
// PEDODICT — Coded Language Detection & Safe Publishing
// ─────────────────────────────────────────────────────────────────────────────

async function scanAndShowPedodict(articleId) {
    const btn = document.getElementById(`pedoscan-btn-${articleId}`);
    const resultDiv = document.getElementById(`pedodict-scan-result-${articleId}`);
    if (!btn || !resultDiv) return;

    btn.disabled = true;
    btn.textContent = 'Scanning...';
    resultDiv.style.display = 'none';

    try {
        // Get full article text for scanning
        const article = state.selectedArticle;
        const textToScan = [article.title, article.description, (article.full_text || '')].filter(Boolean).join(' ');
        if (!textToScan.trim()) {
            resultDiv.innerHTML = '<div class="pedo-scan-empty">No text to scan</div>';
            resultDiv.style.display = 'block';
            btn.textContent = 'Rescan';
            btn.disabled = false;
            return;
        }

        const resp = await api('/pedodict/scan', { method: 'POST', body: { text: textToScan } });
        const matches = resp.matches || [];
        const boost = resp.boost || 0;

        if (!matches.length) {
            resultDiv.innerHTML = '<div class="pedo-scan-empty">No coded trafficking language detected</div>';
        } else {
            resultDiv.innerHTML = `
                <div class="pedo-scan-header">
                    <span class="pedo-scan-badge">${matches.length} coded term${matches.length > 1 ? 's' : ''} detected (boost +${boost})</span>
                </div>
                <div class="pedo-scan-list">
                    ${matches.map(m => `
                        <div class="pedo-scan-item">
                            <span class="pedo-scan-term">${escapeHtml(m.term_found)}</span>
                            <span class="pedo-scan-arrow">&rarr;</span>
                            <span class="pedo-scan-meaning">${escapeHtml(m.meaning)}</span>
                            <span class="pedo-scan-weight">+${m.boost}</span>
                        </div>
                    `).join('')}
                </div>
                <div class="pedo-scan-hint">${matches.length >= 3 ? '⚠ High density of coded language — this article likely discusses trafficking activity' : ''}</div>
            `;
        }
        resultDiv.style.display = 'block';
    } catch (err) {
        resultDiv.innerHTML = `<div class="pedo-scan-error">Scan failed: ${escapeHtml(err.message)}</div>`;
        resultDiv.style.display = 'block';
    }
    btn.textContent = 'Rescan';
    btn.disabled = false;
}

async function openPublishModal(articleId) {
    const modal = document.getElementById('publish-modal');
    const article = state.selectedArticle;
    if (!modal || !article) return;

    document.getElementById('publish-modal-article-id').value = articleId;
    document.getElementById('publish-modal-title').textContent = article.title;

    // Build body text from description + notes
    const notes = (article.notes || []).map(n => n.text).join('\n');
    const bodyText = [article.description || '', article.full_text || '', notes].filter(Boolean).join('\n\n');
    document.getElementById('publish-modal-text').value = bodyText;

    // Set up platform
    const platform = document.getElementById('publish-platform').value;

    // Do initial swap
    await updatePublishPreview(bodyText, platform);

    modal.style.display = 'flex';
}

async function updatePublishPreview(text, platform) {
    try {
        const resp = await api('/pedodict/swap', { method: 'POST', body: { text, platform } });
        document.getElementById('publish-preview').innerHTML = escapeHtml(resp.swapped).replace(/\n/g, '<br>');
        document.getElementById('publish-swap-info').innerHTML = resp.changed
            ? `<span class="pedo-swap-info">Swapped ${resp.flags.length} term${resp.flags.length > 1 ? 's' : ''}: ${resp.flags.join(', ')}</span>`
            : '<span class="pedo-swap-none">No terms needed swapping</span>';
    } catch (err) {
        document.getElementById('publish-preview').innerHTML = `<span class="pedo-scan-error">Failed to generate preview: ${escapeHtml(err.message)}</span>`;
    }
}

async function publishNow() {
    const modal = document.getElementById('publish-modal');
    const articleId = document.getElementById('publish-modal-article-id').value;
    const platform = document.getElementById('publish-platform').value;
    const useSwap = document.getElementById('publish-use-swap').checked;

    let text = document.getElementById('publish-modal-text').value;
    if (useSwap) {
        try {
            const resp = await api('/pedodict/swap', { method: 'POST', body: { text, platform } });
            text = resp.swapped;
        } catch (err) {
            showNotification('Swap failed, publishing original: ' + err.message, 'error');
        }
    }

    // Check for Ollama draft option
    const useDraft = document.getElementById('publish-use-draft').checked;
    if (useDraft) {
        try {
            const article = state.selectedArticle;
            const draftResp = await api('/ai/draft', {
                method: 'POST',
                body: { title: article.title, text, platform }
            });
            text = draftResp.draft;
            document.getElementById('publish-preview').innerHTML = escapeHtml(text).replace(/\n/g, '<br>');
            document.getElementById('publish-swap-info').innerHTML = '<span class="pedo-swap-info" style="color:#57e389">Draft generated by AI — review before posting</span>';
            showNotification('AI draft generated — review & publish', 'info');
            return; // Don't auto-publish drafts — let user review
        } catch (err) {
            showNotification('AI draft unavailable, posting directly: ' + err.message, 'info');
        }
    }

    // TODO: actual platform posting via API — currently logs + returns preview
    // Future: route to X/Substack/Patreon API endpoints
    const blob = new Blob([text], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const el = document.createElement('a');
    el.href = url;
    el.download = `publish-${articleId}-${platform}.txt`;
    document.body.appendChild(el); el.click();
    document.body.removeChild(el);
    URL.revokeObjectURL(url);

    showNotification(`Preview saved for ${platform.toUpperCase()} — post manually`, 'info');
    closePublishModal();
}

function closePublishModal() {
    document.getElementById('publish-modal').style.display = 'none';
}

function pedodictStatusBadge(threads) {
    if (!threads || !threads.includes('coded-argot')) return '';
    return '<span class="pedo-card-badge" title="Contains coded trafficking language">C</span>';
}

// ─────────────────────────────────────────────────────────────────────────────
// MAP
// ─────────────────────────────────────────────────────────────────────────────

let _map = null;
let _pinLayer = null;

const PIN_COLORS = {
    govt:   '#57e389',
    ring:   '#ffbe6f',
    repeat: '#ff7b7b',
    single: '#e0e0e0',
};

function pinSvg(type, resolved) {
    const color = PIN_COLORS[type] || PIN_COLORS.single;
    const r = type === 'govt' || type === 'repeat' ? 7 : type === 'ring' ? 6 : 5;
    const anim = !resolved
        ? `<animate attributeName="opacity" values="1;0.2;1" dur="1.2s" repeatCount="indefinite"/>`
        : '';
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${r*2}" height="${r*2}" viewBox="0 0 ${r*2} ${r*2}">
        <circle cx="${r}" cy="${r}" r="${r-1}" fill="${color}" stroke="rgba(0,0,0,0.5)" stroke-width="1">${anim}</circle></svg>`;
}

function pinIcon(type, resolved) {
    const r = type === 'govt' || type === 'repeat' ? 7 : type === 'ring' ? 6 : 5;
    return L.divIcon({ html: pinSvg(type, resolved), className: '', iconAnchor: [r, r] });
}

function initMap() {
    _map = L.map('map', { center: [30, -20], zoom: 3, zoomControl: true, attributionControl: false });
    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
        maxZoom: 18, subdomains: 'abcd'
    }).addTo(_map);
    _pinLayer = L.layerGroup().addTo(_map);

    document.getElementById('map-thread-filter').addEventListener('change', refreshPins);
    refreshPins();
    setInterval(refreshPins, 60000);
}

async function refreshPins() {
    const thread = document.getElementById('map-thread-filter')?.value || '';
    try {
        const resp = await api(`/pins${thread ? '?thread=' + encodeURIComponent(thread) : ''}`);
        renderPins(resp.pins || []);
    } catch {}
}

function renderPins(pins) {
    if (!_pinLayer) return;
    _pinLayer.clearLayers();
    const TYPE_LABEL = {
        govt: 'Govt/Authority', ring: 'Trafficking ring',
        repeat: 'Repeat offender', single: 'Single case'
    };
    let count = 0;
    pins.forEach(p => {
        if (!p.geo_lat || !p.geo_lon) return;
        count++;
        const type = p.pin_type || 'single';
        const resolved = p.pin_resolved != null ? p.pin_resolved : 1;
        const marker = L.marker([p.geo_lat, p.geo_lon], { icon: pinIcon(type, resolved) });
        const date = p.published_at ? new Date(p.published_at).toLocaleDateString() : '';
        marker.bindTooltip(`<div class="map-tooltip">
            <div class="map-tooltip-title">${escapeHtml(p.title.length>80?p.title.slice(0,80)+'…':p.title)}</div>
            <div class="map-tooltip-place">${escapeHtml(p.geo_place||'')} &middot; ${date}</div>
            <div class="map-tooltip-meta">${TYPE_LABEL[type]||''} &middot; ${resolved?'Resolved':'Active — no arrest'}</div>
        </div>`, { className: '', sticky: false, opacity: 1 });
        marker.on('click', () => selectArticle(p.id));
        _pinLayer.addLayer(marker);
    });
    const el = document.getElementById('map-pin-count');
    if (el) el.textContent = `${count} pin${count !== 1 ? 's' : ''}`;
}

// ─────────────────────────────────────────────────────────────────────────────
// TICKER
// ─────────────────────────────────────────────────────────────────────────────

async function updateTicker() {
    try {
        const resp = await api('/articles?status=inbox&limit=30');
        const arts = (resp.articles || []).filter(a => a.score > 0).slice(0, 20);
        if (!arts.length) return;
        const content = arts.map(a => escapeHtml(a.title)).join('   \u2014   ');
        const el = document.getElementById('ticker-content');
        if (el) {
            el.textContent = content;
            // Reset animation
            el.style.animation = 'none';
            el.offsetHeight; // reflow
            const duration = Math.max(30, content.length * 0.18);
            el.style.animation = `ticker-scroll ${duration}s linear infinite`;
        }
    } catch {}
}

// ─────────────────────────────────────────────────────────────────────────────
// UTILITIES
// ─────────────────────────────────────────────────────────────────────────────

function safeHostname(url) {
    try { return new URL(url).hostname; } catch { return url || 'unknown'; }
}

function escapeHtml(text) {
    if (!text) return '';
    return text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
               .replace(/"/g,'&quot;').replace(/'/g,'&#039;');
}

function showNotification(msg, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.textContent = msg;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 3000);
}

// ─────────────────────────────────────────────────────────────────────────────
// EVENT LISTENERS
// ─────────────────────────────────────────────────────────────────────────────

function setupEventListeners() {
    // Panel toggles
    document.querySelectorAll('.panel-btn').forEach(btn => {
        btn.addEventListener('click', () => togglePanel(btn.dataset.panel));
    });

    // Filters
    document.getElementById('status-filter').addEventListener('change', e => {
        state.filters.status = e.target.value;
        loadArticles().then(renderArticles);
    });
    document.getElementById('search-box').addEventListener('input', e => {
        state.filters.search = e.target.value;
        loadArticles().then(renderArticles);
    });

    // Feeds
    document.getElementById('add-feed-btn').addEventListener('click', addFeed);
    document.getElementById('refresh-feeds-btn').addEventListener('click', refreshFeeds);

    // Settings
    document.getElementById('theme-select').addEventListener('change', e => {
        applyTheme(e.target.value);
        api('/settings/theme', { method: 'POST', body: { theme: e.target.value } }).catch(() => {});
    });
    document.getElementById('save-settings-btn').addEventListener('click', saveSettings);
    document.getElementById('reset-settings-btn').addEventListener('click', resetSettings);

    document.getElementById('telegram-enabled').addEventListener('change', e => {
        document.getElementById('telegram-settings').style.display = e.target.checked ? 'flex' : 'none';
    });
    document.getElementById('slack-enabled').addEventListener('change', e => {
        document.getElementById('slack-settings').style.display = e.target.checked ? 'flex' : 'none';
    });
}

// ─────────────────────────────────────────────────────────────────────────────
// START
// ─────────────────────────────────────────────────────────────────────────────

window.addEventListener('DOMContentLoaded', init);
