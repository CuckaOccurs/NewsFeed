// ═════════════════════════════════════════════════════════════════════════════
// NewsFeed — Frontend Application
// ═════════════════════════════════════════════════════════════════════════════

// Global state
const state = {
    articles: [],
    feeds: [],
    keywords: [],
    config: {},
    selectedArticle: null,
    currentView: 'inbox',
    filters: {
        status: 'inbox',
        thread: 'all',
        search: ''
    }
};

// ─────────────────────────────────────────────────────────────────────────────
// INITIALIZATION
// ─────────────────────────────────────────────────────────────────────────────

async function init() {
    try {
        // Load config
        await loadConfig();
        
        // Initialize database
        await loadArticles();
        await loadFeeds();
        await loadKeywords();
        await loadStats();
        
        // Hide splash, show app
        document.getElementById('splash').style.display = 'none';
        document.getElementById('main').style.display = 'flex';
        
        // Setup UI
        setupEventListeners();
        populateSettings();
        renderArticles();
        
        logger('App initialized');
    } catch (err) {
        console.error('Init failed:', err);
        showError('Failed to initialize app: ' + err.message);
    }
}

function logger(msg, level = 'info') {
    const timestamp = new Date().toLocaleTimeString();
    console.log(`[${timestamp}] [${level}] ${msg}`);
}

function showError(msg) {
    const splash = document.getElementById('splash');
    splash.innerHTML = `<div class="splash-content" style="color: #ef4444"><h1>Error</h1><p>${msg}</p></div>`;
}

// ─────────────────────────────────────────────────────────────────────────────
// API CALLS
// ─────────────────────────────────────────────────────────────────────────────

async function api(endpoint, options = {}) {
    const url = `/api${endpoint}`;
    try {
        const resp = await fetch(url, {
            method: options.method || 'GET',
            headers: { 'Content-Type': 'application/json', ...options.headers },
            body: options.body ? JSON.stringify(options.body) : undefined
        });
        
        if (!resp.ok) {
            const err = await resp.json();
            throw new Error(err.error || `HTTP ${resp.status}`);
        }
        
        return await resp.json();
    } catch (err) {
        logger(`API error: ${endpoint}: ${err.message}`, 'error');
        throw err;
    }
}

async function loadConfig() {
    state.config = await api('/config');
    applyTheme(state.config.app.theme);
}

function applyTheme(theme) {
    const html = document.documentElement;
    if (theme === 'light') {
        html.setAttribute('data-theme', 'light');
    } else {
        html.setAttribute('data-theme', 'dark');
    }
    const select = document.getElementById('theme-select');
    if (select) select.value = theme;
}

async function loadArticles() {
    try {
        const resp = await api(`/articles?status=${state.filters.status}&limit=1000`);
        state.articles = resp.articles || [];
    } catch (err) {
        logger('Failed to load articles: ' + err.message, 'error');
    }
}

async function loadFeeds() {
    try {
        const resp = await api('/feeds');
        state.feeds = resp.feeds || [];
    } catch (err) {
        logger('Failed to load feeds: ' + err.message, 'error');
    }
}

async function loadKeywords() {
    try {
        const resp = await api('/keywords');
        state.keywords = resp.keywords || [];
    } catch (err) {
        logger('Failed to load keywords: ' + err.message, 'error');
    }
}

async function loadStats() {
    try {
        const resp = await api('/stats');
        document.getElementById('stat-articles').textContent = `${resp.total_articles} articles`;
        document.getElementById('stat-inbox').textContent = `${resp.by_status?.inbox || 0} inbox`;
    } catch (err) {
        logger('Failed to load stats: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// UI RENDERING
// ─────────────────────────────────────────────────────────────────────────────

function renderArticles() {
    const container = document.getElementById('articles-list');
    
    if (!state.articles || state.articles.length === 0) {
        container.innerHTML = '<div style="padding: 2rem; text-align: center; color: #6b7590">No articles found</div>';
        return;
    }
    
    container.innerHTML = state.articles.map(article => `
        <div class="article-card ${state.selectedArticle?.id === article.id ? 'selected' : ''}" 
             onclick="selectArticle(${article.id})">
            <div class="article-header">
                <div class="article-title">${escapeHtml(article.title)}</div>
                <div class="article-score">${article.score}/10</div>
            </div>
            <div class="article-threads">
                ${(article.threads || []).map(t => `<span class="thread-tag">${t}</span>`).join('')}
            </div>
            <div class="article-meta">
                <span>${new Date(article.published_at).toLocaleDateString()}</span>
                <a href="${article.link}" target="_blank" class="article-source">${new URL(article.link).hostname}</a>
            </div>
        </div>
    `).join('');
}

function renderFeeds() {
    const container = document.getElementById('feeds-list');
    
    if (!state.feeds || state.feeds.length === 0) {
        container.innerHTML = '<div style="padding: 2rem; text-align: center">No feeds. Click "Add Feed" to get started.</div>';
        return;
    }
    
    container.innerHTML = state.feeds.map(feed => `
        <div class="feed-card">
            <div class="feed-name">${escapeHtml(feed.name)}</div>
            <div class="feed-url">${escapeHtml(feed.url)}</div>
            <div class="feed-status">
                <span>${feed.enabled ? '✓ Active' : '✗ Inactive'}</span>
                <span>Last: ${feed.last_fetch ? new Date(feed.last_fetch).toLocaleTimeString() : 'Never'}</span>
            </div>
            <div class="feed-actions">
                <button class="btn btn-secondary btn-sm" onclick="toggleFeed(${feed.id})">
                    ${feed.enabled ? 'Disable' : 'Enable'}
                </button>
                <button class="btn btn-danger btn-sm" onclick="deleteFeed(${feed.id})">Delete</button>
            </div>
        </div>
    `).join('');
}

function renderThreads() {
    const container = document.getElementById('threads-container');
    const threads = {};
    
    // Group keywords by thread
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
                    </span>
                `).join('')}
            </div>
        </div>
    `).join('');
}

async function selectArticle(articleId) {
    try {
        const resp = await api(`/articles/${articleId}`);
        state.selectedArticle = resp;
        
        const panel = document.getElementById('detail-content');
        panel.innerHTML = `
            <div class="article-detail">
                <div class="detail-title">${escapeHtml(resp.title)}</div>
                
                <div class="detail-meta">
                    <div class="detail-meta-item">
                        <strong>Status:</strong>
                        <select onchange="updateArticleStatus(${articleId}, this.value)" class="select">
                            <option value="inbox" ${resp.status === 'inbox' ? 'selected' : ''}>Inbox</option>
                            <option value="in-review" ${resp.status === 'in-review' ? 'selected' : ''}>In Review</option>
                            <option value="verified" ${resp.status === 'verified' ? 'selected' : ''}>Verified</option>
                            <option value="published" ${resp.status === 'published' ? 'selected' : ''}>Published</option>
                            <option value="archived" ${resp.status === 'archived' ? 'selected' : ''}>Archived</option>
                        </select>
                    </div>
                    <div class="detail-meta-item"><strong>Score:</strong> ${resp.score}/10</div>
                    <div class="detail-meta-item"><strong>Threads:</strong> ${(resp.threads || []).join(', ')}</div>
                    <div class="detail-meta-item"><strong>Published:</strong> ${new Date(resp.published_at).toLocaleString()}</div>
                    <div class="detail-meta-item">
                        <strong>Source:</strong> <a href="${resp.link}" target="_blank" class="detail-meta-link">${new URL(resp.link).hostname}</a>
                    </div>
                </div>
                
                <div class="detail-section">
                    <h4>Description</h4>
                    <div class="detail-description">${resp.description || '(No description)'}</div>
                </div>
                
                <div class="detail-section">
                    <h4>Internal Notes</h4>
                    <div class="detail-notes">
                        <textarea id="note-text" placeholder="Add internal research notes..."></textarea>
                        <button onclick="addNote(${articleId})" class="btn btn-primary">Add Note</button>
                    </div>
                    ${(resp.notes || []).map(note => `
                        <div style="background: #1a2140; padding: 0.5rem; margin-top: 0.5rem; border-radius: 0.25rem">
                            <div style="font-size: 0.75rem; color: #6b7590">${new Date(note.created_at).toLocaleString()}</div>
                            <div>${escapeHtml(note.text)}</div>
                            <button onclick="deleteNote(${articleId}, ${note.id})" class="btn btn-danger" style="margin-top: 0.5rem">Delete</button>
                        </div>
                    `).join('')}
                </div>
                
                <div class="detail-actions">
                    <button onclick="window.open('${resp.link}', '_blank')" class="btn btn-primary">Open Article</button>
                    <button onclick="exportArticle(${articleId})" class="btn btn-secondary">Export</button>
                </div>
            </div>
        `;
        
        // Mark card as selected
        document.querySelectorAll('.article-card').forEach(card => card.classList.remove('selected'));
        event.target.closest('.article-card').classList.add('selected');
        
    } catch (err) {
        logger('Failed to load article: ' + err.message, 'error');
    }
}

async function updateArticleStatus(articleId, status) {
    try {
        await api(`/articles/${articleId}/status`, {
            method: 'POST',
            body: { status }
        });
        
        const article = state.articles.find(a => a.id === articleId);
        if (article) article.status = status;
        
        // Reload if filters changed
        if (state.filters.status !== 'all' && status !== state.filters.status) {
            await loadArticles();
            renderArticles();
        }
        
        logger(`Article ${articleId} status updated to ${status}`);
    } catch (err) {
        showNotification('Failed to update status: ' + err.message, 'error');
    }
}

async function addNote(articleId) {
    const text = document.getElementById('note-text').value.trim();
    if (!text) return;
    
    try {
        await api(`/articles/${articleId}/note`, {
            method: 'POST',
            body: { text }
        });
        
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
        await api(`/articles/${articleId}/note/${noteId}`, {
            method: 'DELETE'
        });
        
        await selectArticle(articleId);
        showNotification('Note deleted');
    } catch (err) {
        showNotification('Failed to delete note: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// VIEW SWITCHING
// ─────────────────────────────────────────────────────────────────────────────

function switchView(viewName) {
    state.currentView = viewName;
    
    // Hide all views
    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    
    // Show selected view
    const view = document.getElementById(`view-${viewName}`);
    if (view) view.classList.add('active');
    
    // Update button state - find the button with matching data-view
    document.querySelectorAll('.view-btn').forEach(btn => btn.classList.remove('active'));
    const activeBtn = document.querySelector(`.view-btn[data-view="${viewName}"]`);
    if (activeBtn) activeBtn.classList.add('active');
    
    // Render content
    if (viewName === 'feeds') renderFeeds();
    if (viewName === 'threads') renderThreads();
    if (viewName === 'board') renderBoard();
}

function renderBoard() {
    const statusMap = {
        'inbox': 'board-inbox',
        'in-review': 'board-review',
        'verified': 'board-verified',
        'published': 'board-published'
    };
    
    Object.entries(statusMap).forEach(([status, containerId]) => {
        const articles = state.articles.filter(a => a.status === status);
        const container = document.getElementById(containerId);
        
        if (!container) {
            logger(`Board container not found: ${containerId}`, 'error');
            return;
        }
        
        container.innerHTML = articles.map(a => `
            <div class="board-card" onclick="selectArticle(${a.id})">
                <div style="font-weight: 600; font-size: 0.9rem">${escapeHtml(a.title.substring(0, 50))}...</div>
                <div style="font-size: 0.8rem; color: #a8b2d1; margin-top: 0.5rem">${a.score}/10</div>
            </div>
        `).join('');
    });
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
        await api('/feeds', {
            method: 'POST',
            body: { name, url }
        });
        
        await loadFeeds();
        renderFeeds();
        showNotification('Feed added. Fetching first time...');
    } catch (err) {
        showNotification('Failed to add feed: ' + err.message, 'error');
    }
}

async function deleteFeed(feedId) {
    if (!confirm('Delete this feed?')) return;
    
    try {
        await api(`/feeds/${feedId}`, {
            method: 'DELETE'
        });
        
        await loadFeeds();
        renderFeeds();
        showNotification('Feed deleted');
    } catch (err) {
        showNotification('Failed to delete feed: ' + err.message, 'error');
    }
}

async function refreshFeeds() {
    try {
        await loadArticles();
        await loadStats();
        renderArticles();
        showNotification('Feeds refreshed');
    } catch (err) {
        showNotification('Failed to refresh: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// EXPORT
// ─────────────────────────────────────────────────────────────────────────────

async function exportArticle(articleId) {
    try {
        const article = state.selectedArticle;
        const content = `# ${article.title}

**Source:** ${article.link}  
**Status:** ${article.status}  
**Score:** ${article.score}/10  
**Threads:** ${(article.threads || []).join(', ')}  
**Published:** ${new Date(article.published_at).toLocaleString()}

## Summary
${article.description || '(No description)'}

${article.notes?.length ? `## Notes
${article.notes.map(n => `- ${n.text}`).join('\n')}` : ''}
`;
        
        downloadFile(content, `article-${articleId}.md`, 'text/markdown');
        showNotification('Article exported');
    } catch (err) {
        showNotification('Failed to export: ' + err.message, 'error');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// UTILITIES
// ─────────────────────────────────────────────────────────────────────────────

function escapeHtml(text) {
    if (!text) return '';
    return text
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

function downloadFile(content, filename, type) {
    const blob = new Blob([content], { type });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

function showNotification(msg, type = 'info') {
    // Simple notification (could be enhanced with toast library)
    console.log(`[${type}] ${msg}`);
    // TODO: Add visual toast notification
}

async function saveSettings() {
    try {
        const pollInterval = parseInt(document.getElementById('poll-interval').value) || 300;
        const retentionDays = parseInt(document.getElementById('retention-days').value) || 3;
        
        const updates = {
            feeds: { poll_interval_seconds: pollInterval },
            articles: { retention_days: retentionDays }
        };
        
        await api('/config', {
            method: 'POST',
            body: updates
        });
        
        showNotification('Settings saved successfully');
        logger('Settings saved');
    } catch (err) {
        logger('Failed to save settings: ' + err.message, 'error');
        showNotification('Failed to save settings: ' + err.message);
    }
}

async function resetSettings() {
    if (confirm('Reset all settings to defaults? This cannot be undone.')) {
        try {
            // Call reset endpoint on server
            const resp = await api('/config/reset', {
                method: 'POST',
                body: {}
            });
            
            // Update UI with defaults
            document.getElementById('poll-interval').value = resp.config.feeds.poll_interval_seconds;
            document.getElementById('retention-days').value = resp.config.articles.retention_days;
            document.getElementById('theme-select').value = resp.config.app.theme;
            applyTheme(resp.config.app.theme);
            
            showNotification('Settings reset to defaults');
            logger('Settings reset to defaults');
        } catch (err) {
            logger('Failed to reset settings: ' + err.message, 'error');
            showNotification('Failed to reset settings: ' + err.message);
        }
    }
}

function populateSettings() {
    if (!state.config) return;
    
    // Populate settings inputs from config
    const poll = document.getElementById('poll-interval');
    if (poll && state.config.feeds) poll.value = state.config.feeds.poll_interval_seconds;
    
    const retention = document.getElementById('retention-days');
    if (retention && state.config.articles) retention.value = state.config.articles.retention_days;
    
    const dbPath = document.getElementById('db-path');
    if (dbPath && state.config.database) dbPath.value = state.config.database.path;
    
    const theme = document.getElementById('theme-select');
    if (theme && state.config.app) theme.value = state.config.app.theme;
}

// ─────────────────────────────────────────────────────────────────────────────
// EVENT LISTENERS
// ─────────────────────────────────────────────────────────────────────────────

function setupEventListeners() {
    // View switching
    document.querySelectorAll('.view-btn').forEach(btn => {
        btn.addEventListener('click', (e) => switchView(e.target.dataset.view));
    });
    
    // Filters
    document.getElementById('status-filter').addEventListener('change', (e) => {
        state.filters.status = e.target.value;
        loadArticles().then(() => renderArticles());
    });
    
    document.getElementById('search-box').addEventListener('input', (e) => {
        state.filters.search = e.target.value;
        loadArticles().then(() => renderArticles());
    });
    
    // Feed management
    document.getElementById('add-feed-btn').addEventListener('click', addFeed);
    document.getElementById('refresh-feeds-btn').addEventListener('click', refreshFeeds);
    
    // Settings
    document.getElementById('theme-select').addEventListener('change', (e) => {
        const theme = e.target.value;
        applyTheme(theme);
        api('/settings/theme', {
            method: 'POST',
            body: { theme }
        }).catch(err => {
            logger('Failed to save theme setting: ' + err.message, 'error');
            showNotification('Failed to save theme');
        });
    });
    
    document.getElementById('save-settings-btn').addEventListener('click', saveSettings);
    document.getElementById('reset-settings-btn').addEventListener('click', resetSettings);
    
    // Keyboard shortcuts
    document.addEventListener('keydown', handleKeyboardShortcuts);
}

function handleKeyboardShortcuts(e) {
    // TODO: Add keyboard shortcuts
    // j/k - navigate, s - star, n - note, etc.
}

// ─────────────────────────────────────────────────────────────────────────────
// START
// ─────────────────────────────────────────────────────────────────────────────

window.addEventListener('DOMContentLoaded', init);
