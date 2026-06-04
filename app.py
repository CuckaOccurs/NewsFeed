#!/usr/bin/env python3
"""
NewsFeed — Investigative Journalism Research Platform
https://github.com/[user]/newsfeed

A self-contained news aggregation + research management tool for journalists.
Fetch feeds, score articles, manage research workflow, export with provenance.

Usage:
  python app.py              # Start server on port 5050
  python app.py --port 5051  # Custom port
  python setup.py            # First-run wizard
"""

import argparse
import sqlite3
import json
import os
import ssl
import sys
import threading
import time
import logging
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import OrderedDict
from urllib.parse import urlparse
import re

import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, jsonify, request, send_from_directory
from xml.etree import ElementTree as ET

# ── Initialize Logging ───────────────────────────────────────────────────────
LOG_DIR = Path(__file__).parent / 'logs'
LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.FileHandler(LOG_DIR / 'app.log'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent
DB_PATH = SCRIPT_DIR / 'db' / 'watchfeed.db'
CONFIG_DIR = SCRIPT_DIR / 'config'
DATA_DIR = SCRIPT_DIR / 'data'
DEFAULT_CONFIG_PATH = CONFIG_DIR / 'default_config.json'
USER_CONFIG_PATH = CONFIG_DIR / 'user_config.json'

# ── Flask App ────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder=str(SCRIPT_DIR / 'static'))

# Global state
config = {}
_geo_cache = OrderedDict()
_polling_thread = None
_polling_active = False

# ═════════════════════════════════════════════════════════════════════════════
# GEOCODING & PIN CLASSIFICATION
# ═════════════════════════════════════════════════════════════════════════════

_GEO_PATTERNS = [
    re.compile(r'\bin ([A-Z][a-zA-Z\s\-\.]+(?:,\s*[A-Z]{2,})?)'),
    re.compile(r'^([A-Z][a-zA-Z\s\-\.]+(?:,\s*[A-Z]{2,})?)\s+(?:man|woman|teen|boy|girl|officer|deputy|pastor|teacher|coach)'),
    re.compile(r'[–—-]\s*([A-Z][a-zA-Z\s\-\.]+)$'),
    re.compile(r'([A-Z][a-zA-Z\s]+,\s+[A-Z]{2})\b'),
]
_GEO_STOPWORDS = {
    'the','this','that','with','from','after','before','when','where',
    'florida','texas','california','ohio','georgia','michigan','virginia',
    'county','parish','district','township','borough','city','town',
    'police','sheriff','court','school','church','hospital','center',
    'national','federal','state','local','new','old','north','south',
    'east','west','upper','lower','inner','outer','greater',
    'monday','tuesday','wednesday','thursday','friday','saturday','sunday',
    'january','february','march','april','may','june','july','august',
    'september','october','november','december',
    'iran','iraq','china','russia','ukraine','israel','syria','yemen','india',
    'pakistan','afghanistan','turkey','egypt','libya','sudan','somalia',
    'canada','korea','japan','taiwan','us','uk','eu','un','nato','uae',
    'msn','cnn','bbc','cbc','ctv','fox','nbc','abc','cbs','nyt','ap','reuters',
    'report','update','breaking','exclusive','analysis','opinion',
}
_GEO_COUNTRY_REJECTS = re.compile(
    r'^(iran|iraq|china|russia|ukraine|israel|syria|yemen|india|pakistan|'
    r'afghanistan|turkey|egypt|libya|sudan|somalia|canada|japan|taiwan|'
    r'korea|north korea|south korea)[,\s]', re.IGNORECASE
)
_TRAIL_STRIP = re.compile(
    r'\s+(?:music|youth|police|news|times|post|herald|area|region|community|'
    r'college|university|school|church|park|center|man|woman|teen|boy|girl|'
    r'official|resident|msn|cnn|bbc|cbc|ctv|fox|nbc|abc|cbs|wsj|ap|reuters)$',
    re.IGNORECASE
)
_geo_cache = OrderedDict()
_geo_lock  = threading.Lock()

_SOURCE_GEO = {
    'AZ': 'Arizona, USA', 'FL': 'Florida, USA', 'TX': 'Texas, USA',
    'CA': 'California, USA', 'NV': 'Nevada, USA', 'OK': 'Oklahoma, USA',
    'AR': 'Arkansas, USA', 'FBI': 'Washington DC, USA',
    'RCMP': 'Canada', 'CanJustice': 'Canada', 'GNews-Canada': 'Canada',
    'GNews-RCMP': 'Canada',
}

def extract_place(title):
    """Extract the most likely place name from a news title."""
    for pat in _GEO_PATTERNS:
        m = pat.search(title)
        if m:
            place = m.group(1).strip().rstrip('.,;-\u2013\u2014 ')
            while True:
                cleaned = _TRAIL_STRIP.sub('', place).strip().rstrip('.,;-\u2013\u2014 ')
                if cleaned == place:
                    break
                place = cleaned
            words = place.lower().split()
            if not place or len(place) < 3 or all(w in _GEO_STOPWORDS for w in words):
                continue
            if _GEO_COUNTRY_REJECTS.match(place):
                continue
            return place
    return None

def geocode(place):
    """Resolve place name to (lat, lon) via Nominatim. LRU cached."""
    with _geo_lock:
        if place in _geo_cache:
            _geo_cache.move_to_end(place)
            return _geo_cache[place]
    try:
        q = urllib.parse.quote(place)
        url = f'https://nominatim.openstreetmap.org/search?q={q}&format=json&limit=1&addressdetails=0'
        req = urllib.request.Request(url, headers={
            'User-Agent': 'NewsFeed/1.0 (research tool)',
            'Accept-Language': 'en',
        })
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, context=ctx, timeout=8) as r:
            data = json.loads(r.read())
        result = (float(data[0]['lat']), float(data[0]['lon'])) if data else None
    except Exception as e:
        logger.debug(f'Geocode failed for "{place}": {e}')
        result = None
    with _geo_lock:
        _geo_cache[place] = result
        if len(_geo_cache) > 500:
            _geo_cache.popitem(last=False)
    return result

def classify_pin(title):
    """Classify article into (pin_type, pin_victim, pin_resolved)."""
    t = title.lower()
    GOVT  = ['officer','deputy','detective','police','sheriff','trooper','judge',
             'senator','congressman','representative','politician','teacher','coach',
             'pastor','priest','minister','principal','superintendent','director',
             'warden','guard','dcs','dcf','cps','social worker','fbi','doj',
             'agent','official','government','mayor','councillor']
    RING  = ['ring','network','operation','gang','cartel','organization','multiple',
             'several','group','team','duo','pair','trio','trafficking ring',
             'widespread','systemic','organized']
    REPEAT= ['serial','repeat','repeated','pattern','history of','multiple victims',
             'dozens of victims','years of abuse','decades','ongoing','years-long',
             'long-running','second time','third time','again','reoffend']
    RESOLVED = ['arrested','charged','indicted','convicted','sentenced','guilty',
                'plea','pleaded','pled','jailed','imprisoned','found guilty']

    pin_type = 'single'
    if any(x in t for x in REPEAT): pin_type = 'repeat'
    if any(x in t for x in RING):   pin_type = 'ring'
    if any(x in t for x in GOVT):   pin_type = 'govt'

    BOY  = [' boy ',' boys ','male victim','male minor',' his son','male child']
    GIRL = [' girl ',' girls ','female victim','female minor','daughter','female child']
    pin_victim = 'unknown'
    if any(x in t for x in BOY) and not any(x in t for x in GIRL):  pin_victim = 'boy'
    elif any(x in t for x in GIRL) and not any(x in t for x in BOY): pin_victim = 'girl'

    pin_resolved = 1 if any(x in t for x in RESOLVED) else 0
    return pin_type, pin_victim, pin_resolved

def classify_worker():
    """Background thread: classify unclassified articles."""
    time.sleep(6)
    while True:
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute('''
                    SELECT a.id, a.title FROM articles a
                    JOIN article_metadata m ON a.id = m.article_id
                    WHERE m.pin_type IS NULL
                    ORDER BY a.fetched_at DESC LIMIT 300
                ''')
                rows = cur.fetchall()
            finally:
                con.close()

            if rows:
                updates = [(pt, pv, pr, rid) for rid, title in rows
                           for pt, pv, pr in [classify_pin(title)]]
                con = get_db()
                try:
                    con.executemany(
                        'UPDATE article_metadata SET pin_type=?, pin_victim=?, pin_resolved=? WHERE article_id=?',
                        updates
                    )
                    con.commit()
                finally:
                    con.close()
        except Exception as e:
            logger.error(f'Classify worker error: {e}')
        time.sleep(20)

def geocode_worker():
    """Background thread: geocode articles that have no lat/lon."""
    time.sleep(10)
    while True:
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute('''
                    SELECT a.id, a.title, f.name as feed_name
                    FROM articles a
                    JOIN article_metadata m ON a.id = m.article_id
                    JOIN feeds f ON a.feed_id = f.id
                    WHERE m.geo_lat IS NULL AND m.geo_place IS NULL
                    ORDER BY a.fetched_at DESC LIMIT 50
                ''')
                rows = cur.fetchall()
            finally:
                con.close()

            for article_id, title, feed_name in rows:
                place = extract_place(title)
                if not place:
                    place = next((v for k, v in _SOURCE_GEO.items() if k in feed_name), None)

                if not place:
                    con = get_db()
                    try:
                        con.execute("UPDATE article_metadata SET geo_place='' WHERE article_id=?", (article_id,))
                        con.commit()
                    finally:
                        con.close()
                    continue

                coords = geocode(place)
                con = get_db()
                try:
                    if coords:
                        con.execute(
                            'UPDATE article_metadata SET geo_lat=?, geo_lon=?, geo_place=? WHERE article_id=?',
                            (coords[0], coords[1], place, article_id)
                        )
                    else:
                        con.execute('UPDATE article_metadata SET geo_place=? WHERE article_id=?', (place, article_id))
                    con.commit()
                finally:
                    con.close()
                time.sleep(1.1)  # Nominatim rate limit

        except Exception as e:
            logger.error(f'Geocode worker error: {e}')
        time.sleep(30)

# ═════════════════════════════════════════════════════════════════════════════
# CONFIG MANAGEMENT
# ═════════════════════════════════════════════════════════════════════════════

def load_config():
    """Load configuration from user config or defaults."""
    global config
    
    if USER_CONFIG_PATH.exists():
        try:
            with open(USER_CONFIG_PATH, 'r') as f:
                config = json.load(f)
            logger.info('Loaded user config')
            return
        except Exception as e:
            logger.warning(f'Failed to load user config: {e}, falling back to defaults')
    
    # Load defaults
    if DEFAULT_CONFIG_PATH.exists():
        with open(DEFAULT_CONFIG_PATH, 'r') as f:
            config = json.load(f)
        logger.info('Loaded default config')
    else:
        # Fallback minimal config
        config = {
            'app': {'name': 'NewsFeed', 'port': 5050, 'host': '127.0.0.1', 'debug': False, 'theme': 'dark'},
            'feeds': {'poll_interval_seconds': 300, 'timeout_seconds': 15, 'max_workers': 10},
            'articles': {'retention_days': 3, 'min_score_inbox': 1, 'min_score_feed': 2},
            'geocoding': {'enabled': True, 'cache_size': 500},
            'database': {'path': './db/watchfeed.db'}
        }
        logger.warning('No config found, using minimal defaults')

def save_config():
    """Save current config to user_config.json."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(USER_CONFIG_PATH, 'w') as f:
        json.dump(config, f, indent=2)
    logger.info('Config saved')

# ═════════════════════════════════════════════════════════════════════════════
# DATABASE
# ═════════════════════════════════════════════════════════════════════════════

def get_db():
    """Get database connection."""
    db_path = config.get('database', {}).get('path', './db/watchfeed.db')
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(str(db_path))

def init_db():
    """Initialize database schema."""
    con = get_db()
    cur = con.cursor()

    try:
        cur.execute('PRAGMA journal_mode=WAL')

        # Feeds table
        cur.execute('''
            CREATE TABLE IF NOT EXISTS feeds (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                enabled INTEGER DEFAULT 1,
                last_fetch DATETIME,
                error_count INTEGER DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Articles table
        cur.execute('''
            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY,
                feed_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                link TEXT UNIQUE,
                description TEXT,
                content TEXT,
                published_at DATETIME,
                fetched_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                guid TEXT,
                FOREIGN KEY (feed_id) REFERENCES feeds(id)
            )
        ''')
        
        # Article metadata
        cur.execute('''
            CREATE TABLE IF NOT EXISTS article_metadata (
                article_id INTEGER PRIMARY KEY,
                status TEXT DEFAULT 'inbox',
                confidence_score INTEGER DEFAULT 0,
                internal_notes TEXT,
                tagged_threads TEXT DEFAULT '[]',
                external_tags TEXT,
                verified_at DATETIME,
                published_at DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                geo_lat REAL DEFAULT NULL,
                geo_lon REAL DEFAULT NULL,
                geo_place TEXT DEFAULT NULL,
                pin_type TEXT DEFAULT NULL,
                pin_victim TEXT DEFAULT NULL,
                pin_resolved INTEGER DEFAULT NULL,
                FOREIGN KEY (article_id) REFERENCES articles(id)
            )
        ''')

        # Add geo/pin columns to existing DBs that predate this schema
        for col, typ in [('geo_lat','REAL'),('geo_lon','REAL'),('geo_place','TEXT'),
                         ('pin_type','TEXT'),('pin_victim','TEXT'),('pin_resolved','INTEGER')]:
            try:
                cur.execute(f'ALTER TABLE article_metadata ADD COLUMN {col} {typ} DEFAULT NULL')
            except sqlite3.OperationalError:
                pass  # column already exists
        
        # Keywords
        cur.execute('''
            CREATE TABLE IF NOT EXISTS keywords (
                id INTEGER PRIMARY KEY,
                term TEXT NOT NULL UNIQUE,
                score INTEGER DEFAULT 5,
                thread TEXT NOT NULL,
                enabled INTEGER DEFAULT 1
            )
        ''')
        
        # Blocked terms
        cur.execute('''
            CREATE TABLE IF NOT EXISTS blocked_terms (
                id INTEGER PRIMARY KEY,
                term TEXT NOT NULL UNIQUE,
                reason TEXT
            )
        ''')
        
        # Notes
        cur.execute('''
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY,
                article_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (article_id) REFERENCES articles(id)
            )
        ''')
        
        # Article links
        cur.execute('''
            CREATE TABLE IF NOT EXISTS article_links (
                source_article_id INTEGER NOT NULL,
                target_article_id INTEGER NOT NULL,
                reason TEXT,
                PRIMARY KEY (source_article_id, target_article_id),
                FOREIGN KEY (source_article_id) REFERENCES articles(id),
                FOREIGN KEY (target_article_id) REFERENCES articles(id)
            )
        ''')
        
        # Settings
        cur.execute('''
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        
        # Indexes for common query patterns
        cur.execute('CREATE INDEX IF NOT EXISTS idx_articles_feed_id ON articles(feed_id)')
        cur.execute('CREATE INDEX IF NOT EXISTS idx_articles_published_at ON articles(published_at DESC)')
        cur.execute('CREATE INDEX IF NOT EXISTS idx_metadata_status ON article_metadata(status)')
        cur.execute('CREATE INDEX IF NOT EXISTS idx_metadata_article_id ON article_metadata(article_id)')
        cur.execute('CREATE INDEX IF NOT EXISTS idx_keywords_thread ON keywords(thread)')

        con.commit()
        logger.info('Database initialized')

        # Load default keywords if none exist
        cur.execute('SELECT COUNT(*) FROM keywords')
        if cur.fetchone()[0] == 0:
            for thread, keywords in config.get('threads', {}).items():
                for keyword in keywords.get('keywords', []):
                    cur.execute(
                        'INSERT OR IGNORE INTO keywords (term, score, thread, enabled) VALUES (?, ?, ?, 1)',
                        (keyword, 5, thread)
                    )
            con.commit()
            logger.info('Loaded default keywords')
        
    except sqlite3.OperationalError as e:
        logger.error(f'Database initialization error: {e}')
        raise
    finally:
        con.close()

# ═════════════════════════════════════════════════════════════════════════════
# FEED FETCHING & PARSING
# ═════════════════════════════════════════════════════════════════════════════

def fetch_url(url):
    """Fetch URL with timeout and user agent."""
    timeout = config.get('feeds', {}).get('timeout_seconds', 15)
    user_agent = config.get('feeds', {}).get('user_agent', 'NewsFeed/1.0')
    headers = {'User-Agent': user_agent}
    
    try:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        return resp.content
    except requests.RequestException as e:
        logger.warning(f'Failed to fetch {url[:70]}: {type(e).__name__}: {e}')
        return None

def parse_feed(xml_bytes, source):
    """Parse RSS/Atom feed."""
    try:
        root = ET.fromstring(xml_bytes)
        items = []
        
        # Detect RSS vs Atom
        if 'rss' in root.tag.lower():
            # RSS
            for item in root.findall('.//item'):
                title = item.findtext('title', '')
                link = item.findtext('link', '')
                description = item.findtext('description', '')
                pub_date = item.findtext('pubDate', '')
                guid = item.findtext('guid', link)
                
                items.append({
                    'title': title,
                    'link': link,
                    'description': description,
                    'published_at': pub_date or datetime.now(timezone.utc).isoformat(),
                    'guid': guid,
                    'source': source
                })
        else:
            # Atom
            for entry in root.findall('.//{http://www.w3.org/2005/Atom}entry'):
                title = entry.findtext('{http://www.w3.org/2005/Atom}title', '')
                link = ''
                for l in entry.findall('{http://www.w3.org/2005/Atom}link'):
                    if l.get('rel') in ('alternate', None):
                        link = l.get('href', '')
                        break
                summary = entry.findtext('{http://www.w3.org/2005/Atom}summary', '')
                published = entry.findtext('{http://www.w3.org/2005/Atom}published', '')
                guid = entry.findtext('{http://www.w3.org/2005/Atom}id', link)
                
                items.append({
                    'title': title,
                    'link': link,
                    'description': summary,
                    'published_at': published or datetime.now(timezone.utc).isoformat(),
                    'guid': guid,
                    'source': source
                })
        
        return items
    except ET.ParseError as e:
        logger.warning(f'Failed to parse feed from {source}: {e}')
        return []

def score_item(text, keywords_dict):
    """Score item text against keywords. Returns (total_score, matched_threads)."""
    text_lower = text.lower()
    total_score = 0
    matched_threads = set()
    
    for keyword, (score, thread) in keywords_dict.items():
        if keyword in text_lower:
            total_score += score
            matched_threads.add(thread)
    
    return min(total_score, 10), list(matched_threads)

def get_keywords():
    """Get enabled keywords grouped by thread."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute('SELECT term, score, thread FROM keywords WHERE enabled = 1')
        keywords = {}
        for term, score, thread in cur.fetchall():
            keywords[term] = (score, thread)
        return keywords
    finally:
        con.close()

def _fetch_one_feed(feed_id, feed_name, feed_url, keywords):
    """Fetch, parse, and store a single feed. Runs in a worker thread."""
    xml_bytes = fetch_url(feed_url)
    if not xml_bytes:
        con = get_db()
        cur = con.cursor()
        try:
            cur.execute('UPDATE feeds SET error_count = error_count + 1 WHERE id = ?', (feed_id,))
            con.commit()
        finally:
            con.close()
        return 0

    items = parse_feed(xml_bytes, feed_name)
    max_score = 10

    con = get_db()
    cur = con.cursor()
    try:
        for item in items:
            score, threads = score_item(
                f"{item['title']} {item['description']}",
                keywords
            )
            score = min(score, max_score)  # no artificial floor — 0 means no keyword match

            try:
                cur.execute(
                    '''INSERT OR IGNORE INTO articles (feed_id, title, link, description, published_at, guid)
                       VALUES (?, ?, ?, ?, ?, ?)''',
                    (feed_id, item['title'], item['link'], item['description'], item['published_at'], item['guid'])
                )

                # lastrowid is 0 when INSERT OR IGNORE skips a duplicate — fetch real id
                article_id = cur.lastrowid
                if not article_id:
                    cur.execute('SELECT id FROM articles WHERE link = ?', (item['link'],))
                    row = cur.fetchone()
                    article_id = row[0] if row else None

                if article_id:
                    cur.execute(
                        '''INSERT OR IGNORE INTO article_metadata
                           (article_id, status, confidence_score, tagged_threads)
                           VALUES (?, 'inbox', ?, ?)''',
                        (article_id, score, json.dumps(threads))
                    )
            except sqlite3.IntegrityError:
                pass

        cur.execute('UPDATE feeds SET last_fetch = CURRENT_TIMESTAMP, error_count = 0 WHERE id = ?', (feed_id,))
        con.commit()
    finally:
        con.close()

    logger.info(f'Processed {len(items)} items from {feed_name}')
    return len(items)


def refresh_feeds():
    """Fetch and process all active feeds concurrently."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute('SELECT id, name, url FROM feeds WHERE enabled = 1')
        feeds = cur.fetchall()
    finally:
        con.close()

    if not feeds:
        return

    keywords = get_keywords()
    max_workers = config.get('feeds', {}).get('max_workers', 10)

    with ThreadPoolExecutor(max_workers=min(max_workers, len(feeds))) as executor:
        futures = {
            executor.submit(_fetch_one_feed, fid, fname, furl, keywords): fname
            for fid, fname, furl in feeds
        }
        for future in as_completed(futures):
            fname = futures[future]
            try:
                future.result()
            except Exception as e:
                logger.error(f'Feed worker failed for {fname}: {type(e).__name__}: {e}')

# ═════════════════════════════════════════════════════════════════════════════
# POLLING THREAD
# ═════════════════════════════════════════════════════════════════════════════

def polling_loop():
    """Background thread that polls feeds at intervals."""
    global _polling_active
    _polling_active = True
    
    while _polling_active:
        try:
            poll_interval = config.get('feeds', {}).get('poll_interval_seconds', 300)
            refresh_feeds()
            logger.info(f'Feed refresh complete. Next refresh in {poll_interval}s')
            # Sleep in small chunks to allow clean shutdown
            for _ in range(poll_interval):
                if not _polling_active:
                    break
                time.sleep(1)
        except Exception as e:
            logger.error(f'Polling error: {type(e).__name__}: {e}')
            time.sleep(60)

def start_polling():
    """Start background threads: feed polling, pin classification, geocoding."""
    global _polling_thread, _polling_active
    if _polling_thread and _polling_thread.is_alive():
        return
    _polling_active = True
    _polling_thread = threading.Thread(target=polling_loop, daemon=True)
    _polling_thread.start()
    threading.Thread(target=classify_worker, daemon=True).start()
    threading.Thread(target=geocode_worker, daemon=True).start()
    logger.info('Polling, classify, and geocode threads started')

def stop_polling():
    """Stop the background polling thread."""
    global _polling_active
    _polling_active = False

# ═════════════════════════════════════════════════════════════════════════════
# API ENDPOINTS — ARTICLES
# ═════════════════════════════════════════════════════════════════════════════

@app.route('/api/articles', methods=['GET'])
def api_articles():
    """Fetch articles with filtering."""
    status = request.args.get('status', 'inbox')
    thread = request.args.get('thread', None)
    search = request.args.get('search', '')
    limit = int(request.args.get('limit', 100))
    offset = int(request.args.get('offset', 0))
    
    con = get_db()
    cur = con.cursor()
    
    try:
        query = '''
            SELECT a.id, a.title, a.link, a.published_at, m.status, m.confidence_score, m.tagged_threads
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE 1=1
        '''
        params = []
        
        if status != 'all':
            query += ' AND m.status = ?'
            params.append(status)
        
        if thread and thread != 'all':
            query += ' AND m.tagged_threads LIKE ?'
            params.append(f'%{thread}%')

        if search:
            query += ' AND (a.title LIKE ? OR a.description LIKE ?)'
            search_term = f'%{search}%'
            params.extend([search_term, search_term])
        
        query += ' ORDER BY a.published_at DESC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        
        cur.execute(query, params)
        articles = []
        for row in cur.fetchall():
            articles.append({
                'id': row[0],
                'title': row[1],
                'link': row[2],
                'published_at': row[3],
                'status': row[4],
                'score': row[5],
                'threads': json.loads(row[6] or '[]')
            })
        
        return jsonify({'articles': articles})
    finally:
        con.close()

@app.route('/api/articles/<int:article_id>', methods=['GET'])
def api_article_detail(article_id):
    """Get full article details."""
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('''
            SELECT a.id, a.title, a.link, a.description, a.content, a.published_at, 
                   m.status, m.confidence_score, m.tagged_threads, m.internal_notes
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE a.id = ?
        ''', (article_id,))
        
        row = cur.fetchone()
        if not row:
            return jsonify({'error': 'Article not found'}), 404
        
        # Get notes
        cur.execute('SELECT id, text, created_at FROM notes WHERE article_id = ?', (article_id,))
        notes = [{'id': n[0], 'text': n[1], 'created_at': n[2]} for n in cur.fetchall()]
        
        return jsonify({
            'id': row[0],
            'title': row[1],
            'link': row[2],
            'description': row[3],
            'content': row[4],
            'published_at': row[5],
            'status': row[6],
            'score': row[7],
            'threads': json.loads(row[8] or '[]'),
            'internal_notes': row[9],
            'notes': notes
        })
    finally:
        con.close()

@app.route('/api/articles/<int:article_id>/status', methods=['POST'])
def api_article_status(article_id):
    """Update article status."""
    data = request.json
    new_status = data.get('status')
    
    con = get_db()
    cur = con.cursor()
    
    try:
        timestamp = datetime.now(timezone.utc).isoformat()
        cur.execute(
            'UPDATE article_metadata SET status = ?, updated_at = ? WHERE article_id = ?',
            (new_status, timestamp, article_id)
        )
        con.commit()
        return jsonify({'success': True})
    finally:
        con.close()

@app.route('/api/articles/<int:article_id>/note', methods=['POST'])
def api_article_add_note(article_id):
    """Add note to article."""
    data = request.json
    text = data.get('text', '')
    
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute(
            'INSERT INTO notes (article_id, text) VALUES (?, ?)',
            (article_id, text)
        )
        note_id = cur.lastrowid
        con.commit()
        return jsonify({'id': note_id, 'text': text})
    finally:
        con.close()

@app.route('/api/articles/<int:article_id>/note/<int:note_id>', methods=['DELETE'])
def api_article_delete_note(article_id, note_id):
    """Delete note."""
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('DELETE FROM notes WHERE id = ? AND article_id = ?', (note_id, article_id))
        con.commit()
        return jsonify({'success': True})
    finally:
        con.close()

# ═════════════════════════════════════════════════════════════════════════════
# API ENDPOINTS — FEEDS
# ═════════════════════════════════════════════════════════════════════════════

@app.route('/api/feeds', methods=['GET'])
def api_feeds():
    """List all feeds."""
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('''
            SELECT id, name, url, enabled, last_fetch, error_count
            FROM feeds
            ORDER BY created_at DESC
        ''')
        
        feeds = []
        for row in cur.fetchall():
            feeds.append({
                'id': row[0],
                'name': row[1],
                'url': row[2],
                'enabled': bool(row[3]),
                'last_fetch': row[4],
                'error_count': row[5]
            })
        
        return jsonify({'feeds': feeds})
    finally:
        con.close()

@app.route('/api/feeds', methods=['POST'])
def api_add_feed():
    """Add new feed."""
    data = request.json
    name = data.get('name', '')
    url = data.get('url', '')
    
    if not name or not url:
        return jsonify({'error': 'Name and URL required'}), 400
    
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('INSERT INTO feeds (name, url, enabled) VALUES (?, ?, 1)', (name, url))
        feed_id = cur.lastrowid
        con.commit()
        return jsonify({'id': feed_id, 'name': name, 'url': url})
    except sqlite3.IntegrityError:
        return jsonify({'error': 'Feed URL already exists'}), 400
    finally:
        con.close()

@app.route('/api/feeds/<int:feed_id>/toggle', methods=['POST'])
def api_toggle_feed(feed_id):
    """Toggle feed enabled/disabled."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute('UPDATE feeds SET enabled = NOT enabled WHERE id = ?', (feed_id,))
        con.commit()
        cur.execute('SELECT enabled FROM feeds WHERE id = ?', (feed_id,))
        row = cur.fetchone()
        return jsonify({'enabled': bool(row[0])})
    finally:
        con.close()

@app.route('/api/feeds/refresh', methods=['POST'])
def api_feeds_refresh():
    """Trigger an immediate feed refresh without waiting for the poll interval."""
    t = threading.Thread(target=refresh_feeds, daemon=True)
    t.start()
    return jsonify({'success': True})

@app.route('/api/feeds/<int:feed_id>', methods=['DELETE'])
def api_delete_feed(feed_id):
    """Delete feed."""
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('DELETE FROM feeds WHERE id = ?', (feed_id,))
        con.commit()
        return jsonify({'success': True})
    finally:
        con.close()

# ═════════════════════════════════════════════════════════════════════════════
# API ENDPOINTS — KEYWORDS & THREADS
# ═════════════════════════════════════════════════════════════════════════════

@app.route('/api/keywords', methods=['GET'])
def api_keywords():
    """List all keywords."""
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('SELECT id, term, score, thread, enabled FROM keywords ORDER BY thread, term')
        
        keywords = []
        for row in cur.fetchall():
            keywords.append({
                'id': row[0],
                'term': row[1],
                'score': row[2],
                'thread': row[3],
                'enabled': bool(row[4])
            })
        
        return jsonify({'keywords': keywords})
    finally:
        con.close()

@app.route('/api/keywords', methods=['POST'])
def api_add_keyword():
    """Add keyword."""
    data = request.json
    term = data.get('term', '').lower()
    score = int(data.get('score', 5))
    thread = data.get('thread', 'other')
    
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute(
            'INSERT INTO keywords (term, score, thread, enabled) VALUES (?, ?, ?, 1)',
            (term, score, thread)
        )
        keyword_id = cur.lastrowid
        con.commit()
        return jsonify({'id': keyword_id, 'term': term, 'score': score, 'thread': thread})
    except sqlite3.IntegrityError:
        return jsonify({'error': 'Keyword already exists'}), 400
    finally:
        con.close()

@app.route('/api/keywords/<int:keyword_id>', methods=['DELETE'])
def api_delete_keyword(keyword_id):
    """Delete keyword."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute('DELETE FROM keywords WHERE id = ?', (keyword_id,))
        con.commit()
        return jsonify({'success': True})
    finally:
        con.close()

# ═════════════════════════════════════════════════════════════════════════════
# API ENDPOINTS — CONFIG
# ═════════════════════════════════════════════════════════════════════════════

@app.route('/api/config', methods=['GET'])
def api_get_config():
    """Get current config (no secrets)."""
    safe_config = {k: v for k, v in config.items() if k != 'database'}
    return jsonify(safe_config)

@app.route('/api/config', methods=['POST'])
def api_set_config():
    """Update config."""
    global config
    data = request.json
    
    # Deep merge for nested dicts
    for key, value in data.items():
        if key not in ['database']:
            if isinstance(value, dict) and key in config and isinstance(config[key], dict):
                config[key].update(value)
            else:
                config[key] = value
    
    save_config()
    return jsonify({'success': True})

@app.route('/api/config/reset', methods=['POST'])
def api_reset_config():
    """Reset config to defaults."""
    global config
    CONFIG_DIR.mkdir(exist_ok=True)
    default_path = CONFIG_DIR / 'default_config.json'
    
    with open(default_path, 'r') as f:
        config = json.load(f)
    
    save_config()
    return jsonify({'success': True, 'config': config})

@app.route('/api/settings/theme', methods=['POST'])
def api_set_theme():
    """Update theme preference."""
    global config
    data = request.json
    theme = data.get('theme', 'dark')
    
    if theme not in ['light', 'dark']:
        return jsonify({'error': 'Invalid theme'}), 400
    
    if 'app' not in config:
        config['app'] = {}
    config['app']['theme'] = theme
    save_config()
    return jsonify({'success': True, 'theme': theme})

# ═════════════════════════════════════════════════════════════════════════════
# API ENDPOINTS — STATS
# ═════════════════════════════════════════════════════════════════════════════

@app.route('/api/stats', methods=['GET'])
def api_stats():
    """Get platform statistics."""
    con = get_db()
    cur = con.cursor()
    
    try:
        cur.execute('SELECT COUNT(*) FROM articles')
        total = cur.fetchone()[0]
        
        cur.execute('SELECT status, COUNT(*) FROM article_metadata GROUP BY status')
        by_status = {row[0]: row[1] for row in cur.fetchall()}
        
        cur.execute('SELECT COUNT(*) FROM feeds')
        feeds_total = cur.fetchone()[0]
        
        cur.execute('SELECT COUNT(*) FROM feeds WHERE enabled = 1')
        feeds_active = cur.fetchone()[0]
        
        return jsonify({
            'total_articles': total,
            'by_status': by_status,
            'total_feeds': feeds_total,
            'active_feeds': feeds_active
        })
    finally:
        con.close()

# ═════════════════════════════════════════════════════════════════════════════
# UI ROUTES
# ═════════════════════════════════════════════════════════════════════════════

@app.route('/')
def index():
    """Serve main app."""
    return send_from_directory(app.static_folder, 'index.html')

@app.route('/api/pins')
def api_pins():
    """Return geocoded articles for the map."""
    thread_filter = request.args.get('thread', '')
    con = get_db()
    cur = con.cursor()
    try:
        query = '''
            SELECT a.id, a.title, a.link, a.published_at,
                   m.confidence_score as score, m.tagged_threads,
                   m.status, m.geo_lat, m.geo_lon, m.geo_place,
                   m.pin_type, m.pin_victim, m.pin_resolved
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE m.geo_lat IS NOT NULL AND m.geo_lat != 0
        '''
        params = []
        if thread_filter:
            query += ' AND m.tagged_threads LIKE ?'
            params.append(f'%{thread_filter}%')
        query += ' ORDER BY m.confidence_score DESC, a.published_at DESC LIMIT 1000'
        cur.execute(query, params)
        pins = []
        for row in cur.fetchall():
            pins.append({
                'id': row[0], 'title': row[1], 'link': row[2],
                'published_at': row[3], 'score': row[4],
                'threads': json.loads(row[5] or '[]'),
                'status': row[6], 'geo_lat': row[7], 'geo_lon': row[8],
                'geo_place': row[9], 'pin_type': row[10],
                'pin_victim': row[11], 'pin_resolved': row[12],
            })
        return jsonify({'pins': pins})
    finally:
        con.close()

@app.route('/api/version')
def version():
    """Get app version."""
    return jsonify({'version': '1.0.0', 'name': 'NewsFeed'})

# ═════════════════════════════════════════════════════════════════════════════
# STARTUP
# ═════════════════════════════════════════════════════════════════════════════

def main():
    """Initialize and run app."""
    parser = argparse.ArgumentParser(description='NewsFeed — Investigative Journalism Research Platform')
    parser.add_argument('--port', type=int, default=None, help='Override port (default: 5050 or config)')
    parser.add_argument('--host', type=str, default=None, help='Override host (default: 127.0.0.1 or config)')
    args = parser.parse_args()

    logger.info('='*70)
    logger.info('NewsFeed — Investigative Journalism Research Platform')
    logger.info('='*70)

    # Load config
    load_config()

    # Initialize database
    init_db()

    # Start polling
    start_polling()

    # Run server — CLI args override config
    port = args.port or config.get('app', {}).get('port', 5050)
    host = args.host or config.get('app', {}).get('host', '127.0.0.1')
    debug = config.get('app', {}).get('debug', False)
    
    logger.info(f'Starting server on http://{host}:{port}')
    
    try:
        app.run(host=host, port=port, debug=debug, use_reloader=False)
    except KeyboardInterrupt:
        logger.info('Shutting down...')
        stop_polling()
        sys.exit(0)
# ═════════════════════════════════════════════════════════════════════════════
# STARTUP
# ═════════════════════════════════════════════════════════════════════════════

def main():
    """Initialize and run app."""
    parser = argparse.ArgumentParser(description='NewsFeed — Investigative Journalism Research Platform')
    parser.add_argument('--port', type=int, default=None, help='Override port (default: 5050 or config)')
    parser.add_argument('--host', type=str, default=None, help='Override host (default: 127.0.0.1 or config)')
    args = parser.parse_args()

    logger.info('='*70)
    logger.info('NewsFeed — Investigative Journalism Research Platform')
    logger.info('='*70)

    # Load config
    load_config()

    # Initialize database
    init_db()

    # Start polling
    start_polling()

    # Run server — CLI args override config
    port = args.port or config.get('app', {}).get('port', 5050)
    host = args.host or config.get('app', {}).get('host', '127.0.0.1')
    debug = config.get('app', {}).get('debug', False)

    logger.info(f'Starting server on http://{host}:{port}')

    try:
        app.run(host=host, port=port, debug=debug, use_reloader=False)
    except KeyboardInterrupt:
        logger.info('Shutting down...')
        stop_polling()
        sys.exit(0)
if __name__ == '__main__':
    main()
