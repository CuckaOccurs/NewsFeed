#!/usr/bin/env python3
"""
NewsFeed — Investigative Journalism Research Platform

A self-contained news aggregation + research management tool for journalists.
Fetch feeds, score articles, extract full text, identify entities,
auto-cluster stories, manage research workflow, export with provenance.

Usage:
  cd NewsFeed && python app.py
  python app.py --port 5051  # Custom port
"""
import argparse
import html
import json
import logging
import os
import re
import sqlite3
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
import yaml
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
import feedparser
import trafilatura
from bs4 import BeautifulSoup
from flask import Flask, jsonify, request, send_from_directory

# Silence trafilatura's noisy warnings
logging.getLogger("trafilatura").setLevel(logging.ERROR)

# ── Logging ───────────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent
LOG_DIR = SCRIPT_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "app.log"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────
POLL_INTERVAL_DEFAULT = 300
RETENTION_DAYS_DEFAULT = 3
NOMINATIM_TIMEOUT = 8
FEED_FETCH_TIMEOUT = 15
MAX_WORKERS_DEFAULT = 10
FULLTEXT_WORKERS_DEFAULT = 4
MAX_GEO_CACHE_SIZE = 500
GEOCODE_RATE_LIMIT_DELAY = 1.1
MIN_PLACE_NAME_LENGTH = 3
MIN_TEXT_LENGTH = 50
ENTITY_SEARCH_LIMIT = 2000
ENTITY_FREQ_THRESHOLD = 0.05
CLUSTER_MIN_SHARED_ENTITIES = 2
CLASSIFY_LIMIT = 300
CLASSIFY_LOOP_SLEEP = 20
CLASSIFY_INITIAL_DELAY = 6
GEOCODE_INITIAL_DELAY = 10
GEOCODE_LOOP_SLEEP = 30
FULLTEXT_INITIAL_DELAY = 15
FULLTEXT_LOOP_SLEEP = 10
FULLTEXT_RETRY_ATTEMPTS = 3
FULLTEXT_FETCH_DELAY = 2
FULLTEXT_ERROR_SLEEP = 30
CLUSTER_INITIAL_DELAY = 120
CLUSTER_LOOP_SLEEP = 300
CLUSTER_QUERY_LIMIT = 1000
PIN_RESULT_LIMIT = 1000
ARTICLE_LIST_LIMIT = 100
ENTITY_LIST_LIMIT = 200
CLUSTER_MATE_LIMIT = 10
MAX_SCORE = 10
USER_AGENT = "NewsFeed/4.0 (Investigative Journalism Tool)"

# ── Shared Resources ─────────────────────────────────────────────────────────
_ssl_context = ssl.create_default_context()
_CLEAN_HTML_RE = re.compile("<.*?>")


def safe_json_request():
    """Return request.json or raise 400 if not valid JSON."""
    data = request.json
    if data is None:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    return data


def safe_int_param(value, default, max_value=10000):
    """Safely parse an integer parameter with bounds checking."""
    try:
        return max(1, min(int(value), max_value))
    except (TypeError, ValueError):
        return default

# ═════════════════════════════════════════════════════════════════════════════
# AI PROVIDER (pluggable — Ollama is the reference implementation)
# ═════════════════════════════════════════════════════════════════════════════


class AIProvider:
    """Base interface for AI providers. Swap implementations as needed."""

    def summarize(self, text: str, max_tokens: int = 300) -> str:
        raise NotImplementedError

    def suggest_tags(self, text: str) -> list:
        raise NotImplementedError

    def draft_article(self, title: str, body_text: str, platform: str = "x") -> str:
        raise NotImplementedError


class OllamaProvider(AIProvider):
    """Ollama reference implementation — points at a local Ollama instance."""

    def __init__(self, base_url="http://localhost:11434", model="llama3.2"):
        self.base_url = base_url.rstrip("/")
        self.model = model

    def _chat(self, system_prompt, user_prompt, max_tokens=1024):
        """Send a chat completion request to Ollama."""
        timeout = config.get("ai", {}).get("timeout", 60)
        try:
            resp = requests.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "options": {"num_predict": max_tokens},
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("message", {}).get("content", "").strip()
        except requests.RequestException as e:
            logger.warning(f"Ollama request failed: {type(e).__name__}: {e}")
            return ""

    def summarize(self, text: str, max_tokens: int = 300) -> str:
        system = "You are a concise news summarizer. Write 2-3 sentence summaries that capture the key facts: who, what, where, when. No opinions, no commentary."
        return self._chat(system, f"Summarize this article:\n\n{text[:3000]}", max_tokens)

    def suggest_tags(self, text: str) -> list:
        system = "You are a tag generator. Return only a comma-separated list of 5-8 relevant tags/keywords. No explanation, no markdown."
        result = self._chat(system, f"Suggest tags for this article:\n\n{text[:2000]}", 128)
        if result:
            return [t.strip() for t in result.split(",") if t.strip()]
        return []

    def draft_article(self, title: str, body_text: str, platform: str = "x") -> str:
        """Generate a draft optimized for a specific platform."""
        platform_prompts = {
            "x": "Write a concise X/Twitter post (max 280 chars) about this article. Include relevant @mentions, 2-3 #hashtags, and the source link. Make it engaging but factual.",
            "substack": "Write a Substack-style draft (300-500 words) about this article. Include a compelling headline, 2-3 paragraph analysis, key context, and a call-to-action. Maintain journalistic tone.",
            "patreon": "Write a Patreon-style post (200-300 words) about this article. Frame it as exclusive research your supporters get early access to. Include context and why it matters.",
            "truthsocial": "Write a Truth Social post about this article. Keep it under 500 characters. Include relevant hashtags and the source link.",
        }
        prompt = platform_prompts.get(platform, platform_prompts["x"])
        return self._chat(
            "You are an experienced journalist and social media writer. You write clear, factual, platform-optimized posts.",
            f"{prompt}\n\nArticle title: {title}\n\nArticle text:\n{body_text[:2000]}",
            max_tokens=600,
        )


# AI provider instance — configured at startup
ai_provider = OllamaProvider()


# ── Paths ─────────────────────────────────────────────────────────────────────
CONFIG_DIR = SCRIPT_DIR / "config"
DATA_DIR = SCRIPT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_CONFIG_PATH = CONFIG_DIR / "default_config.json"
USER_CONFIG_PATH = CONFIG_DIR / "user_config.json"

# ── Flask App ─────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder=str(SCRIPT_DIR / "static"))

# Global state
config = {}
_geo_cache = OrderedDict()
_geo_lock = threading.Lock()
_polling_thread = None
_polling_active = False
_shutdown_event = threading.Event()

# ═════════════════════════════════════════════════════════════════════════════
# CONFIG
# ═════════════════════════════════════════════════════════════════════════════


def load_config():
    global config
    if USER_CONFIG_PATH.exists():
        try:
            with open(USER_CONFIG_PATH) as f:
                config = json.load(f)
            logger.info("Loaded user config")
            return
        except Exception as e:
            logger.warning(f"Failed to load user config: {e}, using defaults")

    if DEFAULT_CONFIG_PATH.exists():
        with open(DEFAULT_CONFIG_PATH) as f:
            config = json.load(f)
        logger.info("Loaded default config")
    else:
        config = {
            "app": {"name": "NewsFeed", "port": 5050, "host": "127.0.0.1", "debug": False, "theme": "dark"},
            "feeds": {"poll_interval_seconds": 300, "timeout_seconds": 15, "max_workers": 10},
            "articles": {"retention_days": 3, "min_score_inbox": 1, "min_score_feed": 2, "fetch_full_text_min_score": 4},
            "geocoding": {"enabled": True, "cache_size": 500},
            "database": {"path": "./db/watchfeed.db"},
        }
        logger.warning("No config found, using minimal defaults")


def save_config():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(USER_CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)
    logger.info("Config saved")


# ═════════════════════════════════════════════════════════════════════════════
# PEDODICT — Trafficker Argot Dictionary
# ═════════════════════════════════════════════════════════════════════════════

PEDODICT_PATH = SCRIPT_DIR / "config" / "pedodict.yaml"
_pedodict_cache = {}
_pedodict_mtime = 0


def load_pedodict(force=False):
    """Load the pedodict.yaml argot dictionary.

    Returns a dict with:
      - inbound: list of {coded, real, variants[], weight}
      - outbound: list of {real, coded}
      - scoring: config dict
    Caches by mtime so it's fast on every article.
    """
    global _pedodict_cache, _pedodict_mtime
    try:
        mtime = os.path.getmtime(PEDODICT_PATH)
        if not force and _pedodict_cache and mtime <= _pedodict_mtime:
            return _pedodict_cache
        with open(PEDODICT_PATH) as f:
            raw = yaml.safe_load(f)
        # Flatten categories into inbound list
        inbound = []
        for cat in ("food", "travel", "media", "fashion", "roles", "signals", "evasion", "descriptors"):
            for entry in raw.get(cat, []):
                coded = entry.get("coded", "").lower()
                real = entry.get("real", "")
                variants = [v.lower() for v in entry.get("variants", [])]
                weight = entry.get("weight", "medium")
                weight_map = {"low": 3, "medium": 5, "high": 8}
                inbound.append({
                    "coded": coded,
                    "real": real,
                    "variants": variants,
                    "weight": weight_map.get(weight, 5),
                    "all_terms": [coded] + variants,
                })
        outbound = raw.get("outbound", [])
        scoring = raw.get("scoring", {})
        _pedodict_cache = {"inbound": inbound, "outbound": outbound, "scoring": scoring}
        _pedodict_mtime = mtime
        logger.info(f"Loaded pedodict: {len(inbound)} inbound, {len(outbound)} outbound entries")
        return _pedodict_cache
    except FileNotFoundError:
        _pedodict_cache = {"inbound": [], "outbound": [], "scoring": {}}
        return _pedodict_cache
    except Exception as e:
        logger.warning(f"Failed to load pedodict: {e}")
        _pedodict_cache = {"inbound": [], "outbound": [], "scoring": {}}
        return _pedodict_cache


def score_coded_terms(text):
    """Scan text for coded trafficking argot. Returns (boost_score, matches).

    Matches is a list of dicts with the coded term found and what it means.
    Used to boost article scoring when coded language is detected.
    """
    pd = load_pedodict()
    if not pd["inbound"]:
        return 0, []
    text_lower = text.lower()
    matches = []
    total_boost = 0
    seen_real = set()
    for entry in pd["inbound"]:
        for term in entry["all_terms"]:
            if term in text_lower:
                if entry["real"] not in seen_real:
                    seen_real.add(entry["real"])
                    total_boost += entry["weight"]
                    matches.append({
                        "term_found": term,
                        "meaning": entry["real"],
                        "boost": entry["weight"],
                    })
                break  # Don't double-count same entry via variant
    return min(total_boost, 50), matches


def swap_for_publishing(text, platform="x"):
    """Swap real investigative terms for coded equivalents before publishing.

    Two-pass approach to prevent cascading:
      1. Replace all matches with sentinel markers (\x00_N_)
      2. Replace sentinels with final coded text

    Returns (swapped_text, flags) where flags lists the terms that were
    swapped so user can review.
    """
    pd = load_pedodict()
    if not pd["outbound"]:
        return text, []

    entries = [e for e in pd["outbound"] if e.get("real", "").strip() and e.get("coded", "").strip()]
    if not entries:
        return text, []

    # Build lookup dicts
    patterns = []  # list of (pattern_regex, replacement_text)
    for e in entries:
        real = e["real"].strip()
        coded = e["coded"].strip()
        patterns.append((re.compile(rf"\b{re.escape(real)}s?\b", re.IGNORECASE), coded))

    # PASS 1: replace matches with sentinel markers
    sentinel_map = {}  # sentinel_id -> (replacement_text, real_term)
    sentinel_idx = 0
    result = text

    for pattern, replacement in patterns:
        def make_replacer(idx):
            def replacer(m):
                nonlocal sentinel_idx
                sid = sentinel_idx
                sentinel_idx += 1
                marker_text = m.group(0)
                sentinel_map[sid] = (replacement, m.group(1).lower() if m.lastindex else marker_text.lower())
                return f"\x00_{sid}_"
            return replacer
        result = pattern.sub(make_replacer(None), result)

    # PASS 2: replace sentinel markers with final coded text
    def resolve_sentinel(m):
        sid = int(m.group(1))
        replacement, real_term = sentinel_map.get(sid, ("", ""))
        # Preserve case
        if replacement and m.group() and m.group()[0].isupper():
            replacement = replacement[0].upper() + replacement[1:] if len(replacement) > 1 else replacement.upper()
        return replacement

    # Track unique flags (real terms that were actually swapped)
    flags = sorted(set(real_term for _, real_term in sentinel_map.values() if real_term))
    swapped = re.sub(r"\x00_(\d+)_", resolve_sentinel, result)

    return swapped, flags


# ═════════════════════════════════════════════════════════════════════════════
# DATABASE
# ═════════════════════════════════════════════════════════════════════════════


def get_db():
    db_path = config.get("database", {}).get("path", "./db/watchfeed.db")
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")

        # Feeds
        cur.execute("""CREATE TABLE IF NOT EXISTS feeds (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
            enabled INTEGER DEFAULT 1, last_fetch DATETIME, error_count INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")

        # Articles
        cur.execute("""CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY, feed_id INTEGER NOT NULL, title TEXT NOT NULL,
            link TEXT UNIQUE, description TEXT, content TEXT, full_text TEXT,
            full_text_fetched INTEGER DEFAULT 0,
            published_at DATETIME, fetched_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            guid TEXT, FOREIGN KEY (feed_id) REFERENCES feeds(id))""")

        # Article metadata
        cur.execute("""CREATE TABLE IF NOT EXISTS article_metadata (
            article_id INTEGER PRIMARY KEY, status TEXT DEFAULT 'inbox',
            confidence_score INTEGER DEFAULT 0, internal_notes TEXT,
            tagged_threads TEXT DEFAULT '[]', external_tags TEXT,
            verified_at DATETIME, published_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            geo_lat REAL DEFAULT NULL, geo_lon REAL DEFAULT NULL,
            geo_place TEXT DEFAULT NULL,
            pin_type TEXT DEFAULT NULL, pin_victim TEXT DEFAULT NULL,
            pin_resolved INTEGER DEFAULT NULL,
            cluster_id INTEGER DEFAULT NULL,
            summary TEXT DEFAULT NULL,
            FOREIGN KEY (article_id) REFERENCES articles(id))""")

        # Named entities extracted from full text
        cur.execute("""CREATE TABLE IF NOT EXISTS article_entities (
            id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL,
            entity_type TEXT NOT NULL,   -- person, org, location, amount, date
            entity_value TEXT NOT NULL,
            entity_normalized TEXT,      -- normalized form for cross-article matching
            occurrence_count INTEGER DEFAULT 1,
            UNIQUE(article_id, entity_type, entity_normalized),
            FOREIGN KEY (article_id) REFERENCES articles(id))""")

        # Auto-generated clusters (groups of articles about the same story)
        cur.execute("""CREATE TABLE IF NOT EXISTS clusters (
            id INTEGER PRIMARY KEY,
            label TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            entity_signature TEXT)""")

        # Keywords
        cur.execute("""CREATE TABLE IF NOT EXISTS keywords (
            id INTEGER PRIMARY KEY, term TEXT NOT NULL UNIQUE,
            score INTEGER DEFAULT 5, thread TEXT NOT NULL, enabled INTEGER DEFAULT 1)""")

        # Blocked terms
        cur.execute("""CREATE TABLE IF NOT EXISTS blocked_terms (
            id INTEGER PRIMARY KEY, term TEXT NOT NULL UNIQUE, reason TEXT)""")

        # Notes
        cur.execute("""CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL,
            text TEXT NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (article_id) REFERENCES articles(id))""")

        # Article links (manual)
        cur.execute("""CREATE TABLE IF NOT EXISTS article_links (
            source_article_id INTEGER NOT NULL, target_article_id INTEGER NOT NULL,
            reason TEXT,
            PRIMARY KEY (source_article_id, target_article_id),
            FOREIGN KEY (source_article_id) REFERENCES articles(id),
            FOREIGN KEY (target_article_id) REFERENCES articles(id))""")

        # Settings
        cur.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT)""")

        # Full-text fetch queue
        cur.execute("""CREATE TABLE IF NOT EXISTS fulltext_queue (
            article_id INTEGER PRIMARY KEY, url TEXT NOT NULL,
            status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0,
            queued_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")

        # Indexes
        cur.execute("CREATE INDEX IF NOT EXISTS idx_articles_feed_id ON articles(feed_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_articles_published_at ON articles(published_at DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_status ON article_metadata(status)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_article_id ON article_metadata(article_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_keywords_thread ON keywords(thread)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_entities_article ON article_entities(article_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_entities_normalized ON article_entities(entity_normalized)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_entities_type ON article_entities(entity_type)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_cluster ON article_metadata(cluster_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_fulltext_queue_status ON fulltext_queue(status)")

        # Composite indexes for common query patterns
        cur.execute("CREATE INDEX IF NOT EXISTS idx_fulltext_queue_work ON fulltext_queue(status, attempts, queued_at)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_geo ON article_metadata(geo_lat) WHERE geo_lat IS NOT NULL AND geo_lat != 0")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_score ON article_metadata(confidence_score DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_articles_feed ON articles(feed_id, published_at DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_pin_type ON article_metadata(pin_type) WHERE pin_type IS NULL")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_metadata_geocode ON article_metadata(geo_place) WHERE geo_lat IS NULL AND geo_place IS NOT NULL AND geo_place != ''")

        con.commit()
        logger.info("Database initialized")

        # Load default keywords if empty
        cur.execute("SELECT COUNT(*) FROM keywords")
        if cur.fetchone()[0] == 0:
            for thread, kw_config in config.get("threads", {}).items():
                if kw_config.get("enabled", True):
                    for keyword in kw_config.get("keywords", []):
                        cur.execute(
                            "INSERT OR IGNORE INTO keywords (term, score, thread, enabled) VALUES (?, ?, ?, 1)",
                            (keyword, 5, thread),
                        )
            con.commit()
            logger.info("Loaded default keywords")

    except sqlite3.OperationalError as e:
        logger.error(f"Database initialization error: {e}")
        raise
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# GEOCODING & PIN CLASSIFICATION (same as V3, cleaned up)
# ═════════════════────────────────────────────────────────────────────────────

_GEO_PATTERNS = [
    re.compile(r"\bin ([A-Z][a-zA-Z\s\-\.]+(?:,\s*[A-Z]{2,})?)"),
    re.compile(
        r"^([A-Z][a-zA-Z\s\-\.]+(?:,\s*[A-Z]{2,})?)\s+(?:man|woman|teen|boy|girl|officer|deputy|pastor|teacher|coach)"
    ),
    re.compile(r"[–—-]\s*([A-Z][a-zA-Z\s\-\.]+)$"),
    re.compile(r"([A-Z][a-zA-Z\s]+,\s+[A-Z]{2})\b"),
]
_GEO_STOPWORDS = {
    "the",
    "this",
    "that",
    "with",
    "from",
    "after",
    "before",
    "when",
    "where",
    "florida",
    "texas",
    "california",
    "ohio",
    "georgia",
    "michigan",
    "virginia",
    "county",
    "parish",
    "district",
    "township",
    "borough",
    "city",
    "town",
    "police",
    "sheriff",
    "court",
    "school",
    "church",
    "hospital",
    "center",
    "national",
    "federal",
    "state",
    "local",
    "new",
    "old",
    "north",
    "south",
    "east",
    "west",
    "upper",
    "lower",
    "inner",
    "outer",
    "greater",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "iran",
    "iraq",
    "china",
    "russia",
    "ukraine",
    "israel",
    "syria",
    "yemen",
    "india",
    "pakistan",
    "afghanistan",
    "turkey",
    "egypt",
    "libya",
    "sudan",
    "somalia",
    "canada",
    "korea",
    "japan",
    "taiwan",
    "us",
    "uk",
    "eu",
    "un",
    "nato",
    "uae",
    "msn",
    "cnn",
    "bbc",
    "cbc",
    "ctv",
    "fox",
    "nbc",
    "abc",
    "cbs",
    "nyt",
    "ap",
    "reuters",
    "report",
    "update",
    "breaking",
    "exclusive",
    "analysis",
    "opinion",
}
_GEO_COUNTRY_REJECTS = re.compile(
    r"^(iran|iraq|china|russia|ukraine|israel|syria|yemen|india|pakistan|"
    r"afghanistan|turkey|egypt|libya|sudan|somalia|canada|japan|taiwan|"
    r"korea|north korea|south korea)[,\s]",
    re.IGNORECASE,
)
_TRAIL_STRIP = re.compile(
    r"\s+(?:music|youth|police|news|times|post|herald|area|region|community|"
    r"college|university|school|church|park|center|man|woman|teen|boy|girl|"
    r"official|resident|msn|cnn|bbc|cbc|ctv|fox|nbc|abc|cbs|wsj|ap|reuters)$",
    re.IGNORECASE,
)

_SOURCE_GEO = {
    "AZ": "Arizona, USA",
    "FL": "Florida, USA",
    "TX": "Texas, USA",
    "CA": "California, USA",
    "NV": "Nevada, USA",
    "OK": "Oklahoma, USA",
    "AR": "Arkansas, USA",
    "FBI": "Washington DC, USA",
    "RCMP": "Canada",
    "CanJustice": "Canada",
    "GNews-Canada": "Canada",
    "GNews-RCMP": "Canada",
}


def extract_place(title):
    for pat in _GEO_PATTERNS:
        m = pat.search(title)
        if m:
            place = m.group(1).strip().rstrip(".,;-\u2013\u2014 ")
            while True:
                cleaned = _TRAIL_STRIP.sub("", place).strip().rstrip(".,;-\u2013\u2014 ")
                if cleaned == place:
                    break
                place = cleaned
            if not place or len(place) < MIN_PLACE_NAME_LENGTH or all(w in _GEO_STOPWORDS for w in place.lower().split()):
                continue
            if _GEO_COUNTRY_REJECTS.match(place):
                continue
            return place
    return None


def geocode(place):
    with _geo_lock:
        if place in _geo_cache:
            _geo_cache.move_to_end(place)
            return _geo_cache[place]
    try:
        q = urllib.parse.quote(place)
        url = f"https://nominatim.openstreetmap.org/search?q={q}&format=json&limit=1&addressdetails=0"
        req = urllib.request.Request(url, headers={
            "User-Agent": "NewsFeed/4.0 (research tool)",
            "Accept-Language": "en",
        })
        # Reuse a module-level SSL context — no certificate bypass
        with urllib.request.urlopen(req, context=_ssl_context, timeout=NOMINATIM_TIMEOUT) as r:
            data = json.loads(r.read())
        result = (float(data[0]["lat"]), float(data[0]["lon"])) if data else None
    except Exception as e:
        logger.debug(f'Geocode failed for "{place}": {e}')
        result = None
    with _geo_lock:
        _geo_cache[place] = result
        if len(_geo_cache) > MAX_GEO_CACHE_SIZE:
            _geo_cache.popitem(last=False)
    return result


def classify_pin(title):
    t = title.lower()
    GOVT = [
        "officer", "deputy", "detective", "police", "sheriff", "trooper",
        "judge", "senator", "congressman", "representative", "politician",
        "teacher", "coach", "pastor", "priest", "minister", "principal",
        "superintendent", "director", "warden", "guard", "dcs", "dcf",
        "cps", "social worker", "fbi", "doj", "agent", "official",
        "government", "mayor", "councillor",
    ]
    RING = [
        "ring", "network", "operation", "gang", "cartel", "organization",
        "multiple", "several", "group", "team", "duo", "pair", "trio",
        "trafficking ring", "widespread", "systemic", "organized",
    ]
    REPEAT = [
        "serial", "repeat", "repeated", "pattern", "history of",
        "multiple victims", "dozens of victims", "years of abuse",
        "decades", "ongoing", "years-long", "long-running", "second time",
        "third time", "again", "reoffend",
    ]
    RESOLVED = [
        "arrested", "charged", "indicted", "convicted", "sentenced",
        "guilty", "plea", "pleaded", "pled", "jailed", "imprisoned",
        "found guilty",
    ]

    pin_type = "single"
    if any(x in t for x in REPEAT):
        pin_type = "repeat"
    if any(x in t for x in RING):
        pin_type = "ring"
    if any(x in t for x in GOVT):
        pin_type = "govt"

    BOY = [" boy ", " boys ", "male victim", "male minor", " his son", "male child"]
    GIRL = [" girl ", " girls ", "female victim", "female minor", "daughter", "female child"]
    pin_victim = "unknown"
    if any(x in t for x in BOY) and not any(x in t for x in GIRL):
        pin_victim = "boy"
    elif any(x in t for x in GIRL) and not any(x in t for x in BOY):
        pin_victim = "girl"

    pin_resolved = 1 if any(x in t for x in RESOLVED) else 0
    return pin_type, pin_victim, pin_resolved


# ═════════════════════════════════════════════════════════════════════════════
# FULL-TEXT EXTRACTION
# ═════════════════════════════════════════════════════════════════════════════

def fetch_full_text(url):
    """Fetch the full article body from a URL using trafilatura.

    Returns the cleaned text, or None on failure.
    """
    try:
        timeout = config.get("feeds", {}).get("timeout_seconds", FEED_FETCH_TIMEOUT)
        headers = {"User-Agent": config.get("feeds", {}).get("user_agent", USER_AGENT)}
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()

        # trafilatura does the heavy lifting: readability-like extraction
        text = trafilatura.extract(
            resp.content,
            include_comments=False,
            include_tables=True,
            include_links=False,
            favor_precision=True,
        )

        if text and len(text.strip()) > MIN_TEXT_LENGTH:
            return text.strip()

        # Fallback: try BeautifulSoup readability-style
        return _fallback_extract(resp.text)

    except Exception as e:
        logger.debug(f"Full-text fetch failed for {url[:80]}: {e}")
        return None


def _fallback_extract(html):
    """Fallback: strip tags with BeautifulSoup, return body text."""
    try:
        soup = BeautifulSoup(html, "lxml")
        # Remove script/style
        for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        text = soup.get_text(separator="\n")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return "\n".join(lines) if len("\n".join(lines)) > MIN_TEXT_LENGTH else None
    except Exception as e:
        logger.debug(f"Fallback extraction failed: {type(e).__name__}: {e}")
        return None


# ═════════════════════════════════════════════════════════════════════════════
# ENTITY EXTRACTION
# ═════════════════════════════════════════════════════════════════════════════

# Person patterns — title prefix + proper name
_PERSON_PREFIXES = r"(?:man|woman|teen|boy|girl|officer|deputy|detective|sheriff|trooper|judge|senator|pastor|priest|minister|teacher|coach|suspect|defendant|victim|alleged|former|mr|mrs|ms|dr|rev|prof|capt|sgt|lt|rep|gov)"
_PERSON_RE = re.compile(
    rf"(?:^|(?<=\s))({_PERSON_PREFIXES})\s+([A-Z][a-z'-]+(?:\s+[A-Z][a-z'-]+)*)",
    re.MULTILINE,
)

# Words that should never be matched as person names
_NOT_PERSON = {
    "the maricopa", "the department", "the fbi", "the federal", "the united",
    "the supreme", "the superior", "the national", "the state", "the city",
    "the county", "the district", "the attorney", "the general", "the white",
    "new york", "los angeles", "san francisco", "washington dc",
    "group home", "white house", "district attorney", "attorney general",
    "supreme court", "federal court", "county superior",
}
_SIMPLE_PERSON_RE = re.compile(
    r"\b([A-Z][a-z]{2,}\s+[A-Z][a-z]{2,})\b"
)

# Org patterns
_ORG_RE = re.compile(
    r"\b([A-Z][A-Za-z\s]*(?:Department|Agency|Bureau|Office|Division|Commission|Authority|Board|Institute|Foundation|Academy|School|University|Hospital|Clinic|Center|Church|Ministry|Department|Sheriff|Police|FBI|CIA|DOJ|DHS|ICE|CPS|DCS|DCF|RCMP|CAS)\b)"
)

# Amount patterns — dollar figures
_AMOUNT_RE = re.compile(
    r"[$€£]\s?[\d,]+(?:\.\d+)?(?:\s*(?:million|billion|thousand|mn|bn))?|[\d,]+(?:\.\d+)?\s*(?:million|billion|thousand)\s*dollars",
    re.IGNORECASE,
)

# Date patterns
_DATE_RE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\b|"
    r"\b\d{1,2}/\d{1,2}/\d{2,4}\b",
)

# Location: US state abbreviations after comma
_STATE_LOC_RE = re.compile(r"\b([A-Z][a-zA-Z\s]{1,25}),\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b")

# Names followed by age
_NAME_AGE_RE = re.compile(
    r"\b([A-Z][a-z]{2,}\s+[A-Z][a-z]{2,}),?\s+(?:age\s+)?(\d{1,3})\b"
)

# Court/docket references
_DOCKET_RE = re.compile(r"(?:case\s+no\.?|docket\s+no\.?|case\s+#)\s*([\w\-\.]+)", re.IGNORECASE)


def extract_entities(text):
    """Extract named entities from article text.

    Returns a list of (entity_type, entity_value, normalized_value).
    """
    entities = []
    seen = set()

    def add(etype, value, normalized=None):
        norm = (normalized or value).lower().strip()
        if not norm or len(norm) < 2:
            return
        key = (etype, norm)
        if key in seen:
            return
        seen.add(key)
        entities.append((etype, value.strip(), norm))

    # People from title prefixes — keep the title, it's useful context
    for m in _PERSON_RE.finditer(text):
        full_name = f"{m.group(1)} {m.group(2)}"
        if full_name.lower() not in _NOT_PERSON:
            add("person", full_name)

    # Simple capitalized two-word names (filter aggressively)
    SKIP_NAMES = _NOT_PERSON | {
        "united states",
    }
    for m in _SIMPLE_PERSON_RE.finditer(text[:ENTITY_SEARCH_LIMIT]):  # only scan first 2K chars
        val = m.group(1)
        if val.lower() not in SKIP_NAMES:
            words = val.split()
            if len(words) == 2 and len(words[0]) >= 2 and len(words[1]) >= 2:
                # First word should not be a common article/demonstrative
                if words[0].lower() in ("the", "a", "an", "this", "that", "these", "those", "their", "his", "her"):
                    continue
                add("person", val)

    # Name + age
    for m in _NAME_AGE_RE.finditer(text):
        add("person", f"{m.group(1)} (age {m.group(2)})")

    # Organizations
    for m in _ORG_RE.finditer(text):
        add("org", m.group(1))

    # Amounts
    for m in _AMOUNT_RE.finditer(text):
        add("amount", m.group(0))

    # Dates
    for m in _DATE_RE.finditer(text):
        add("date", m.group(0))

    # Locations
    for m in _STATE_LOC_RE.finditer(text):
        add("location", f"{m.group(1)}, {m.group(2)}")

    # Docket numbers
    for m in _DOCKET_RE.finditer(text):
        add("docket", m.group(1))

    return entities


# ═════════════════════════════════════════════════════════════════════════════
# STORY CLUSTERING
# ═════════════════════════════════════════════════════════════════════════════

def compute_clusters(only_new=True):
    """Group articles into clusters based on shared named entities.

    Uses an inverted index approach: entity -> articles, then union-find.
    High-frequency entities (>5% of articles) are skipped as noise.
    This avoids the O(n^2) explosion.

    When only_new=True, only process articles that aren't yet clustered.
    """
    con = get_db()
    cur = con.cursor()
    try:
        # Get articles already clustered
        cur.execute("SELECT article_id, cluster_id FROM article_metadata WHERE cluster_id IS NOT NULL")
        existing = {}
        for aid, cid in cur.fetchall():
            existing[aid] = cid

        if only_new:
            if existing:
                placeholders = ",".join("?" for _ in existing)
                query = f"""
                    SELECT ae.article_id, ae.entity_type, ae.entity_normalized
                    FROM article_entities ae
                    WHERE ae.entity_type IN ('person', 'org', 'location', 'docket')
                    AND ae.article_id NOT IN ({placeholders})
                    ORDER BY ae.article_id
                """
                cur.execute(query, list(existing.keys()))
            else:
                cur.execute("""
                    SELECT ae.article_id, ae.entity_type, ae.entity_normalized
                    FROM article_entities ae
                    WHERE ae.entity_type IN ('person', 'org', 'location', 'docket')
                    ORDER BY ae.article_id
                """)
        else:
            cur.execute("""
                SELECT ae.article_id, ae.entity_type, ae.entity_normalized
                FROM article_entities ae
                WHERE ae.entity_type IN ('person', 'org', 'location', 'docket')
                ORDER BY ae.article_id
            """)

        # Build article -> entity set map AND inverted index
        article_entities = {}
        entity_to_articles = {}

        for article_id, etype, enormalized in cur.fetchall():
            if article_id not in article_entities:
                article_entities[article_id] = set()
            article_entities[article_id].add((etype, enormalized))
            entity_to_articles.setdefault((etype, enormalized), set()).add(article_id)

        if not article_entities:
            logger.debug("No articles to cluster")
            return 0

        # Filter out high-frequency entities (noise threshold)
        total_articles = len(article_entities)
        max_freq = max(3, int(total_articles * ENTITY_FREQ_THRESHOLD))
        entity_to_articles = {
            k: v for k, v in entity_to_articles.items()
            if len(v) <= max_freq
        }

        article_ids = list(article_entities.keys())

        # Union-Find
        parent = {}
        def find(x):
            while parent.get(x, x) != x:
                parent[x] = parent.get(parent[x], parent[x])
            return parent.get(x, x)
        def union(x, y):
            px, py = find(x), find(y)
            if px != py:
                parent[px] = py

        # For each entity, union all articles that share it
        for entity_key, article_set in entity_to_articles.items():
            article_list = list(article_set)
            for i in range(1, len(article_list)):
                union(article_list[0], article_list[i])

        # Build cluster groups
        groups = {}
        for aid in article_ids:
            root = find(aid)
            groups.setdefault(root, []).append(aid)

        clusters = {k: v for k, v in groups.items() if len(v) >= 2}

        # Assign cluster IDs and labels
        next_cid = 1
        cur.execute("SELECT COALESCE(MAX(id), 0) FROM clusters")
        row = cur.fetchone()
        if row:
            next_cid = row[0] + 1

        new_cluster_count = 0
        for root, members in clusters.items():
            existing_clusters = set(existing.get(m) for m in members)
            if len(existing_clusters) == 1 and None not in existing_clusters:
                continue

            placeholders = ",".join("?" for _ in members)
            cur.execute(f"""
                SELECT a.title FROM articles a
                JOIN article_metadata m ON a.id = m.article_id
                WHERE a.id IN ({placeholders})
                ORDER BY m.confidence_score DESC LIMIT 1
            """, members)
            label_row = cur.fetchone()
            label = label_row[0][:120] + "..." if label_row else f"Cluster {next_cid}"

            sig_entities = {}
            for aid in members:
                for etype, enorm in article_entities.get(aid, set()):
                    sig_entities.setdefault(etype, set()).add(enorm)
            signature = json.dumps({k: sorted(v) for k, v in sig_entities.items()})

            cur.execute("INSERT INTO clusters (id, label, entity_signature) VALUES (?, ?, ?)",
                       (next_cid, label, signature))
            for aid in members:
                cur.execute(
                    "UPDATE article_metadata SET cluster_id = ? WHERE article_id = ?",
                    (next_cid, aid),
                )
            next_cid += 1
            new_cluster_count += 1

        con.commit()
        logger.info(f"Clustering complete: {next_cid - 1} total clusters, {new_cluster_count} new ({len(article_ids)} articles)")
        return new_cluster_count

    except Exception as e:
        logger.error(f"Clustering error: {e}")
        con.rollback()
        return 0
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# SCORING
# ═════════════════════════════════════════════════════════════════════════════


def score_item(text, keywords_dict):
    """Score text against keywords. Uses word boundaries to avoid substring false positives."""
    text_lower = text.lower()
    total_score = 0
    matched_threads = set()
    for keyword, (score, thread) in keywords_dict.items():
        # Use word boundary for multi-char keywords, substring for short ones
        if len(keyword) >= 3:
            if re.search(rf"\b{re.escape(keyword)}\b", text_lower):
                total_score += score
                matched_threads.add(thread)
        else:
            if keyword in text_lower:
                total_score += score
                matched_threads.add(thread)

    # Pedodict boost — articles using coded trafficking language get scored higher
    coded_boost, coded_matches = score_coded_terms(text)
    if coded_boost:
        total_score += coded_boost
        matched_threads.add("coded-argot")
        logger.debug(f"Coded term boost +{coded_boost}: {[m['term_found'] for m in coded_matches]}")

    return min(total_score, MAX_SCORE), list(matched_threads)


def get_keywords():
    """Load enabled keywords with their scores and threads."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT term, score, thread FROM keywords WHERE enabled = 1")
        keywords = {}
        for term, score, thread in cur.fetchall():
            keywords[term] = (score, thread)
        return keywords
    finally:
        con.close()


def get_blocked_terms():
    """Load blocked terms/phrases. If any blocked term is found in text, article is skipped."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT term, reason FROM blocked_terms ORDER BY id")
        return [(row[0].lower(), row[1]) for row in cur.fetchall()]
    finally:
        con.close()


def is_blocked(text, blocked_list):
    """Check if text contains any blocked phrase. Returns (True, reason) or (False, None)."""
    text_lower = text.lower()
    for term, reason in blocked_list:
        if term in text_lower:
            return True, reason
    return False, None


def clean_html(raw_html):
    """Strip HTML tags and decode entities."""
    if not raw_html:
        return ""
    cleantext = _CLEAN_HTML_RE.sub("", raw_html)
    cleantext = cleantext.replace("&nbsp;", " ")
    return html.unescape(cleantext).strip()


# ═════════════════════════════════════════════════════════════════════════════
# FEED FETCHING
# ═════════════════════════════════════════════════════════════════════════════


def fetch_url(url):
    timeout = config.get("feeds", {}).get("timeout_seconds", FEED_FETCH_TIMEOUT)
    user_agent = config.get("feeds", {}).get("user_agent", USER_AGENT)
    headers = {"User-Agent": user_agent}
    try:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        return resp.content
    except requests.RequestException as e:
        logger.warning(f"Failed to fetch {url[:70]}: {type(e).__name__}: {e}")
        return None


def parse_feed(xml_bytes, source):
    """Parse RSS or Atom feed using feedparser for robust handling.

    feedparser handles: RSS 0.9x/1.0/2.0, Atom 1.0, malformed XML,
    encoding issues, relative URLs, and namespace quirks.
    """
    try:
        feed = feedparser.parse(xml_bytes)

        if feed.bozo and not feed.entries:
            logger.warning(f"Failed to parse feed from {source}: {feed.bozo_exception}")
            return []

        items = []
        for entry in feed.entries:
            # Resolve relative URLs (feedparser does this for most, but not all)
            link = entry.get("link", "")
            if hasattr(feed, "url") and feed.url and link and not link.startswith(("http://", "https://")):
                from urllib.parse import urljoin
                link = urljoin(feed.url, link)

            # Extract content:encoded (full body from RSS)
            content_encoded = ""
            if "content" in entry and entry.content:
                content_encoded = entry.content[0].get("value", "")
            elif hasattr(entry, "summary_detail") and entry.summary_detail:
                # Atom: content may be in summary
                content_encoded = entry.summary_detail.get("value", "")

            pub_date = entry.get("published", "")
            if not pub_date and hasattr(entry, "updated"):
                pub_date = entry.updated
            if not pub_date:
                pub_date = datetime.now(timezone.utc).isoformat()

            items.append({
                "title": entry.get("title", ""),
                "link": link,
                "description": entry.get("summary", ""),
                "content_encoded": content_encoded,
                "published_at": pub_date,
                "guid": entry.get("id") or link or f"atom-{datetime.now(timezone.utc).isoformat()}",
                "source": source,
            })

        return items

    except Exception as e:
        logger.warning(f"Failed to parse feed from {source}: {type(e).__name__}: {e}")
        return []


def _fetch_one_feed(feed_id, feed_name, feed_url, keywords):
    """Fetch and process a single feed, inserting new articles into the database."""
    xml_bytes = fetch_url(feed_url)
    if not xml_bytes:
        con = get_db()
        cur = con.cursor()
        try:
            cur.execute("UPDATE feeds SET error_count = error_count + 1 WHERE id = ?", (feed_id,))
            con.commit()
        finally:
            con.close()
        return 0

    items = parse_feed(xml_bytes, feed_name)
    min_fulltext_score = config.get("articles", {}).get("fetch_full_text_min_score", 4)

    # Load blocked terms once per feed refresh
    blocked_list = get_blocked_terms()

    con = get_db()
    cur = con.cursor()
    new_article_ids = []
    blocked_count = 0

    try:
        for item in items:
            # Check against blocked phrases before processing
            check_text = f"{item['title']} {item.get('description', '')}"
            blocked, reason = is_blocked(check_text, blocked_list)
            if blocked:
                blocked_count += 1
                logger.debug(f"Blocked article from {feed_name}: '{item['title'][:60]}' — reason: {reason}")
                continue

            desc = clean_html(item.get("description", ""))
            score, threads = score_item(f"{item['title']} {desc}", keywords)

            try:
                # Skip articles that don't match any keywords — no point storing noise
                if score <= 0:
                    continue

                cur.execute(
                    """INSERT OR IGNORE INTO articles
                       (feed_id, title, link, description, content, published_at, guid)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        feed_id,
                        item["title"],
                        item["link"],
                        desc,
                        clean_html(item.get("content_encoded", "")),
                        item["published_at"],
                        item["guid"],
                    ),
                )

                article_id = cur.lastrowid
                if not article_id:
                    cur.execute("SELECT id FROM articles WHERE link = ?", (item["link"],))
                    row = cur.fetchone()
                    article_id = row[0] if row else None

                if article_id:
                    cur.execute(
                        """INSERT OR IGNORE INTO article_metadata
                           (article_id, status, confidence_score, tagged_threads)
                           VALUES (?, 'inbox', ?, ?)""",
                        (article_id, score, json.dumps(threads)),
                    )
                    # Queue for full-text extraction if score is high enough
                    if score >= min_fulltext_score and item.get("link"):
                        new_article_ids.append((article_id, item["link"]))

            except sqlite3.IntegrityError:
                pass

        cur.execute(
            "UPDATE feeds SET last_fetch = CURRENT_TIMESTAMP, error_count = 0 WHERE id = ?",
            (feed_id,),
        )
        con.commit()
    finally:
        con.close()

    logger.info(f"Processed {len(items)} items from {feed_name}, {blocked_count} blocked, {len(new_article_ids)} queued for full-text")

    # Enqueue full-text fetches (the worker will pick them up)
    if new_article_ids:
        _enqueue_fulltext(new_article_ids)

    return len(items)


def _enqueue_fulltext(pairs):
    """Insert article_id + URL pairs into the fulltext work queue."""
    con = get_db()
    cur = con.cursor()
    try:
        for aid, url in pairs:
            cur.execute(
                "INSERT OR IGNORE INTO fulltext_queue (article_id, url) VALUES (?, ?)",
                (aid, url),
            )
        con.commit()
    finally:
        con.close()


def refresh_feeds():
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT id, name, url FROM feeds WHERE enabled = 1")
        feeds = cur.fetchall()
    finally:
        con.close()

    if not feeds:
        return

    keywords = get_keywords()
    max_workers = config.get("feeds", {}).get("max_workers", MAX_WORKERS_DEFAULT)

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
                logger.error(f"Feed worker failed for {fname}: {type(e).__name__}: {e}")


# ═════════════════════════════════════════════════════════════════════════════
# BACKGROUND WORKERS
# ═════════════════════════════════════════════════════════════════════════════


def polling_loop():
    global _polling_active
    _polling_active = True
    while _polling_active:
        try:
            poll_interval = config.get("feeds", {}).get("poll_interval_seconds", 300)
            refresh_feeds()
            logger.info(f"Feed refresh complete. Next in {poll_interval}s")
            _shutdown_event.wait(timeout=poll_interval)
        except Exception as e:
            logger.error(f"Polling error: {type(e).__name__}: {e}")
            _shutdown_event.wait(timeout=POLL_INTERVAL_DEFAULT)


def classify_worker():
    """Classify articles by pin type (govt, ring, repeat, single)."""
    time.sleep(CLASSIFY_INITIAL_DELAY)
    while not _shutdown_event.is_set():
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute(f"""
                    SELECT a.id, a.title FROM articles a
                    JOIN article_metadata m ON a.id = m.article_id
                    WHERE m.pin_type IS NULL
                    ORDER BY a.fetched_at DESC LIMIT {CLASSIFY_LIMIT}
                """)
                rows = cur.fetchall()
            finally:
                con.close()

            if rows:
                updates = [(pt, pv, pr, rid) for rid, title in rows for pt, pv, pr in [classify_pin(title)]]
                con = get_db()
                try:
                    con.executemany(
                        "UPDATE article_metadata SET pin_type=?, pin_victim=?, pin_resolved=? WHERE article_id=?",
                        updates,
                    )
                    con.commit()
                finally:
                    con.close()
        except Exception as e:
            logger.error(f"Classify worker error: {type(e).__name__}: {e}")
        _shutdown_event.wait(timeout=CLASSIFY_LOOP_SLEEP)


def geocode_worker():
    """Extract place names from article titles and geocode them."""
    time.sleep(GEOCODE_INITIAL_DELAY)
    while not _shutdown_event.is_set():
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute("""
                    SELECT a.id, a.title, f.name as feed_name
                    FROM articles a
                    JOIN article_metadata m ON a.id = m.article_id
                    JOIN feeds f ON a.feed_id = f.id
                    WHERE m.geo_lat IS NULL AND m.geo_place IS NULL
                    ORDER BY a.fetched_at DESC LIMIT 50
                """)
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
                            "UPDATE article_metadata SET geo_lat=?, geo_lon=?, geo_place=? WHERE article_id=?",
                            (coords[0], coords[1], place, article_id),
                        )
                    else:
                        con.execute(
                            "UPDATE article_metadata SET geo_place=? WHERE article_id=?",
                            (place, article_id),
                        )
                    con.commit()
                finally:
                    con.close()
                time.sleep(GEOCODE_RATE_LIMIT_DELAY)
        except Exception as e:
            logger.error(f"Geocode worker error: {type(e).__name__}: {e}")
        _shutdown_event.wait(timeout=GEOCODE_LOOP_SLEEP)


def fulltext_worker():
    """Background worker: fetch full article text, extract entities, store."""
    time.sleep(FULLTEXT_INITIAL_DELAY)
    max_workers = config.get("articles", {}).get("max_full_text_workers", FULLTEXT_WORKERS_DEFAULT)
    while not _shutdown_event.is_set():
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute(f"""
                    SELECT article_id, url FROM fulltext_queue
                    WHERE status = 'pending' AND attempts < {FULLTEXT_RETRY_ATTEMPTS}
                    ORDER BY queued_at ASC LIMIT ?
                """, (max_workers,))
                queue = cur.fetchall()
            finally:
                con.close()

            if not queue:
                _shutdown_event.wait(timeout=FULLTEXT_LOOP_SLEEP)
                continue

            for article_id, url in queue:
                # Mark as in-progress
                con = get_db()
                cur = con.cursor()
                try:
                    cur.execute(
                        "UPDATE fulltext_queue SET status='in_progress', attempts=attempts+1 WHERE article_id=?",
                        (article_id,),
                    )
                    con.commit()
                finally:
                    con.close()

                text = fetch_full_text(url)
                con = get_db()
                cur = con.cursor()
                try:
                    if text:
                        # Store full text
                        cur.execute(
                            "UPDATE articles SET full_text=?, full_text_fetched=1 WHERE id=?",
                            (text, article_id),
                        )
                        # Generate a simple summary
                        summary = text[:500].strip()
                        cur.execute(
                            "UPDATE article_metadata SET summary=? WHERE article_id=?",
                            (summary, article_id),
                        )
                        # Extract and store entities
                        entities = extract_entities(text)
                        for etype, evalue, enormalized in entities:
                            cur.execute(
                                """INSERT INTO article_entities
                                   (article_id, entity_type, entity_value, entity_normalized, occurrence_count)
                                   VALUES (?, ?, ?, ?, 1)
                                   ON CONFLICT(article_id, entity_type, entity_normalized)
                                   DO UPDATE SET occurrence_count = occurrence_count + 1""",
                                (article_id, etype, evalue, enormalized),
                            )
                        cur.execute(
                            "UPDATE fulltext_queue SET status='fetched' WHERE article_id=?",
                            (article_id,),
                        )
                        logger.info(f"Full-text + entities extracted for article {article_id} ({len(entities)} entities)")
                    else:
                        cur.execute(
                            "UPDATE fulltext_queue SET status='failed' WHERE article_id=?",
                            (article_id,),
                        )
                        logger.debug(f"Full-text fetch failed for article {article_id} at {url[:80]}")
                    con.commit()
                except Exception as e:
                    logger.error(f"Full-text worker error for article {article_id}: {type(e).__name__}: {e}")
                    con.rollback()
                    cur.execute(
                        "UPDATE fulltext_queue SET status='pending' WHERE article_id=?",
                        (article_id,),
                    )
                    con.commit()
                finally:
                    con.close()

                time.sleep(FULLTEXT_FETCH_DELAY)
                if _shutdown_event.is_set():
                    break

        except Exception as e:
            logger.error(f"Full-text worker error: {type(e).__name__}: {e}")
            time.sleep(FULLTEXT_ERROR_SLEEP)


def cluster_worker():
    """Background worker: periodically re-cluster articles."""
    time.sleep(CLUSTER_INITIAL_DELAY)
    while not _shutdown_event.is_set():
        try:
            compute_clusters(only_new=True)
        except Exception as e:
            logger.error(f"Cluster worker error: {type(e).__name__}: {e}")
        _shutdown_event.wait(timeout=CLUSTER_LOOP_SLEEP)


def queue_cleanup_worker():
    """Periodically clean up old fulltext_queue entries to prevent unbounded growth."""
    time.sleep(CLUSTER_INITIAL_DELAY + 60)
    while not _shutdown_event.is_set():
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute("""
                    DELETE FROM fulltext_queue
                    WHERE status IN ('failed', 'fetched')
                    AND queued_at < datetime('now', '-30 days')
                """)
                deleted = cur.rowcount
                if deleted > 0:
                    con.commit()
                    logger.info(f"Queue cleanup: removed {deleted} old entries")
                else:
                    con.rollback()
            finally:
                con.close()
        except Exception as e:
            logger.error(f"Queue cleanup error: {type(e).__name__}: {e}")
        _shutdown_event.wait(timeout=CLUSTER_LOOP_SLEEP)
        try:
            con = get_db()
            cur = con.cursor()
            try:
                cur.execute("""
                    DELETE FROM fulltext_queue
                    WHERE status IN ('failed', 'fetched')
                    AND queued_at < datetime('now', '-30 days')
                """)
                deleted = cur.rowcount
                if deleted > 0:
                    con.commit()
                    logger.info(f"Queue cleanup: removed {deleted} old entries")
                else:
                    con.rollback()
            finally:
                con.close()
        except Exception as e:
            logger.error(f"Queue cleanup error: {type(e).__name__}: {e}")
        time.sleep(CLUSTER_LOOP_SLEEP)  # same interval as cluster worker


def start_polling():
    global _polling_thread, _polling_active
    if _polling_thread and _polling_thread.is_alive():
        return
    _polling_active = True
    _polling_thread = threading.Thread(target=polling_loop, daemon=True)
    _polling_thread.start()
    threading.Thread(target=classify_worker, daemon=True).start()
    threading.Thread(target=geocode_worker, daemon=True).start()
    threading.Thread(target=fulltext_worker, daemon=True).start()
    threading.Thread(target=cluster_worker, daemon=True).start()
    threading.Thread(target=queue_cleanup_worker, daemon=True).start()
    logger.info("All background workers started")


# Thread-stacking prevention locks
_refresh_lock = threading.Lock()
_rebuild_lock = threading.Lock()


def stop_polling():
    global _polling_active
    _polling_active = False
    _shutdown_event.set()


# ═════════════════════════════════════════════════════════════════════════════
# API — ARTICLES
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/articles", methods=["GET"])
def api_articles():
    status = request.args.get("status", "inbox")
    thread = request.args.get("thread", None)
    search = request.args.get("search", "")
    min_score = safe_int_param(request.args.get("min_score"), 0, max_value=10)
    limit = safe_int_param(request.args.get("limit"), ARTICLE_LIST_LIMIT)
    offset = safe_int_param(request.args.get("offset"), 0, max_value=100000)

    con = get_db()
    cur = con.cursor()
    try:
        query = """
            SELECT a.id, a.title, a.link, a.published_at, m.status,
                   m.confidence_score, m.tagged_threads, m.cluster_id,
                   a.full_text_fetched
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE 1=1
        """
        params = []

        # Default: hide zero-score articles (didn't match any keywords)
        if min_score == 0 and status == "inbox":
            query += " AND m.confidence_score > 0"
        elif min_score > 0:
            query += " AND m.confidence_score >= ?"
            params.append(min_score)

        if status != "all":
            query += " AND m.status = ?"
            params.append(status)
        if thread and thread != "all":
            query += " AND m.tagged_threads LIKE ?"
            params.append(f"%{thread}%")
        if search:
            query += " AND (a.title LIKE ? OR a.description LIKE ? OR a.full_text LIKE ?)"
            search_term = f"%{search}%"
            params.extend([search_term, search_term, search_term])

        query += " ORDER BY a.published_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        cur.execute(query, params)
        articles = []
        for row in cur.fetchall():
            articles.append({
                "id": row[0],
                "title": row[1],
                "link": row[2],
                "published_at": row[3],
                "status": row[4],
                "score": row[5],
                "threads": json.loads(row[6] or "[]"),
                "cluster_id": row[7],
                "has_full_text": bool(row[8]),
            })
        return jsonify({"articles": articles})
    finally:
        con.close()


@app.route("/api/articles/<int:article_id>", methods=["GET"])
def api_article_detail(article_id):
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("""
            SELECT a.id, a.title, a.link, a.description, a.content, a.full_text,
                   a.published_at, m.status, m.confidence_score, m.tagged_threads,
                   m.internal_notes, m.geo_lat, m.geo_lon, m.geo_place,
                   m.pin_type, m.pin_victim, m.pin_resolved, m.summary,
                   m.cluster_id
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE a.id = ?
        """, (article_id,))

        row = cur.fetchone()
        if not row:
            return jsonify({"error": "Article not found"}), 404

        # Entities
        cur.execute(
            "SELECT entity_type, entity_value, occurrence_count FROM article_entities WHERE article_id=? ORDER BY entity_type, entity_value",
            (article_id,),
        )
        entities = [{"type": e[0], "value": e[1], "count": e[2]} for e in cur.fetchall()]

        # Cluster mates
        if row[18]:
            cur.execute("""
                SELECT a.id, a.title, m.confidence_score
                FROM articles a
                JOIN article_metadata m ON a.id = m.article_id
                WHERE m.cluster_id = ? AND a.id != ?
                ORDER BY m.confidence_score DESC LIMIT 10
            """, (row[18], article_id))
            cluster_mates = [{"id": c[0], "title": c[1], "score": c[2]} for c in cur.fetchall()]
        else:
            cluster_mates = []

        # Notes
        cur.execute("SELECT id, text, created_at FROM notes WHERE article_id = ?", (article_id,))
        notes = [{"id": n[0], "text": n[1], "created_at": n[2]} for n in cur.fetchall()]

        return jsonify({
            "id": row[0],
            "title": row[1],
            "link": row[2],
            "description": row[3],
            "content": row[4],
            "full_text": row[5],
            "published_at": row[6],
            "status": row[7],
            "score": row[8],
            "threads": json.loads(row[9] or "[]"),
            "internal_notes": row[10],
            "geo_lat": row[11],
            "geo_lon": row[12],
            "geo_place": row[13],
            "pin_type": row[14],
            "pin_victim": row[15],
            "pin_resolved": row[16],
            "summary": row[17],
            "cluster_id": row[18],
            "entities": entities,
            "cluster_mates": cluster_mates,
            "notes": notes,
        })
    finally:
        con.close()


_VALID_STATUSES = {"inbox", "in-review", "verified", "published", "archived"}

@app.route("/api/articles/<int:article_id>/status", methods=["POST"])
def api_article_status(article_id):
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    new_status = data.get("status")
    if new_status not in _VALID_STATUSES:
        return jsonify({"error": f"Invalid status. Must be one of: {', '.join(sorted(_VALID_STATUSES))}"}), 400
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute(
            "UPDATE article_metadata SET status = ?, updated_at = ? WHERE article_id = ?",
            (new_status, datetime.now(timezone.utc).isoformat(), article_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Article not found"}), 404
        con.commit()
        return jsonify({"success": True})
    finally:
        con.close()


@app.route("/api/articles/<int:article_id>/note", methods=["POST"])
def api_article_add_note(article_id):
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    text = data.get("text", "")
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("INSERT INTO notes (article_id, text) VALUES (?, ?)", (article_id, text))
        note_id = cur.lastrowid
        con.commit()
        return jsonify({"id": note_id, "text": text})
    finally:
        con.close()


@app.route("/api/articles/<int:article_id>/note/<int:note_id>", methods=["DELETE"])
def api_article_delete_note(article_id, note_id):
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("DELETE FROM notes WHERE id = ? AND article_id = ?", (note_id, article_id))
        con.commit()
        return jsonify({"success": True})
    finally:
        con.close()


@app.route("/api/articles/link", methods=["POST"])
def api_link_articles():
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    source_id = data.get("source_id")
    target_id = data.get("target_id")
    reason = data.get("reason", "")
    if not source_id or not target_id:
        return jsonify({"error": "Source and Target IDs required"}), 400
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute(
            "INSERT OR IGNORE INTO article_links (source_article_id, target_article_id, reason) VALUES (?, ?, ?)",
            (source_id, target_id, reason),
        )
        con.commit()
        return jsonify({"success": True})
    except sqlite3.Error as e:
        return jsonify({"error": str(e)}), 500
    finally:
        con.close()


@app.route("/api/articles/links", methods=["GET"])
def api_get_links():
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT source_article_id, target_article_id, reason FROM article_links")
        links = [{"source_id": r[0], "target_id": r[1], "reason": r[2]} for r in cur.fetchall()]
        return jsonify({"links": links})
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# API — ENTITIES & CLUSTERS
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/entities", methods=["GET"])
def api_entities():
    """List entities across all articles, with article counts."""
    etype = request.args.get("type", "")
    con = get_db()
    cur = con.cursor()
    try:
        query = """
            SELECT entity_type, entity_value, COUNT(DISTINCT article_id) as article_count
            FROM article_entities
        """
        params = []
        if etype:
            query += " WHERE entity_type = ?"
            params.append(etype)
        query += " GROUP BY entity_type, entity_value HAVING article_count > 1 ORDER BY article_count DESC LIMIT ?"
        params.append(ENTITY_LIST_LIMIT)
        cur.execute(query, params)
        entities = [{"type": r[0], "value": r[1], "article_count": r[2]} for r in cur.fetchall()]
        return jsonify({"entities": entities})
    finally:
        con.close()


@app.route("/api/entities/<entity_type>/<path:entity_value>/articles", methods=["GET"])
def api_entity_articles(entity_type, entity_value):
    """Get all articles containing a specific entity. Supports pagination."""
    limit = safe_int_param(request.args.get("limit"), ENTITY_LIST_LIMIT)
    offset = safe_int_param(request.args.get("offset"), 0, max_value=100000)
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute(f"""
            SELECT a.id, a.title, a.published_at, m.confidence_score, m.status
            FROM article_entities e
            JOIN articles a ON e.article_id = a.id
            JOIN article_metadata m ON a.id = m.article_id
            WHERE e.entity_type = ? AND e.entity_normalized = ?
            ORDER BY a.published_at DESC LIMIT ? OFFSET ?
        """, (entity_type, entity_value.lower(), limit, offset))
        articles = [{"id": r[0], "title": r[1], "published_at": r[2], "score": r[3], "status": r[4]} for r in cur.fetchall()]
        return jsonify({"articles": articles, "limit": limit, "offset": offset})
    finally:
        con.close()


@app.route("/api/clusters", methods=["GET"])
def api_clusters():
    """List all auto-generated clusters. Supports pagination."""
    limit = safe_int_param(request.args.get("limit"), ARTICLE_LIST_LIMIT)
    offset = safe_int_param(request.args.get("offset"), 0, max_value=100000)
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute(f"""
            SELECT c.id, c.label, c.created_at,
                   (SELECT COUNT(*) FROM article_metadata m WHERE m.cluster_id = c.id) as article_count
            FROM clusters c
            ORDER BY article_count DESC, c.created_at DESC
            LIMIT ? OFFSET ?
        """, (limit, offset))
        clusters = [{"id": r[0], "label": r[1], "created_at": r[2], "article_count": r[3]} for r in cur.fetchall()]
        return jsonify({"clusters": clusters, "limit": limit, "offset": offset})
    finally:
        con.close()


@app.route("/api/clusters/<int:cluster_id>", methods=["GET"])
def api_cluster_detail(cluster_id):
    """Get all articles in a cluster. Supports pagination."""
    limit = safe_int_param(request.args.get("limit"), CLUSTER_MATE_LIMIT * 5)
    offset = safe_int_param(request.args.get("offset"), 0, max_value=100000)
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute(f"""
            SELECT a.id, a.title, a.link, a.published_at, m.confidence_score,
                   m.status, m.tagged_threads, m.geo_lat, m.geo_lon, m.geo_place
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE m.cluster_id = ?
            ORDER BY m.confidence_score DESC
            LIMIT ? OFFSET ?
        """, (cluster_id, limit, offset))
        articles = []
        for row in cur.fetchall():
            articles.append({
                "id": row[0],
                "title": row[1],
                "link": row[2],
                "published_at": row[3],
                "score": row[4],
                "status": row[5],
                "threads": json.loads(row[6] or "[]"),
                "geo_lat": row[7],
                "geo_lon": row[8],
                "geo_place": row[9],
            })
        return jsonify({"cluster_id": cluster_id, "articles": articles})
    finally:
        con.close()


@app.route("/api/clusters/rebuild", methods=["POST"])
def api_rebuild_clusters():
    """Trigger manual cluster rebuild. Prevents duplicate runs with a lock."""
    if not _rebuild_lock.acquire(blocking=False):
        return jsonify({"success": False, "message": "Cluster rebuild already in progress"})
    t = threading.Thread(target=_rebuild_and_release, daemon=True)
    t.start()
    return jsonify({"success": True})


def _rebuild_and_release():
    """Wrapper for cluster rebuild that releases the lock when done."""
    with _rebuild_lock:
        compute_clusters(only_new=False)


# ═════════════════════════════════════════════════════════════════════════════
# API — REPORTS
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/reports", methods=["GET"])
def api_list_reports():
    reports_dir = DATA_DIR / "documents"
    reports_dir.mkdir(parents=True, exist_ok=True)
    files = [f.name for f in reports_dir.glob("*.md")]
    return jsonify({"reports": sorted(files)})


@app.route("/api/reports/<filename>", methods=["GET"])
def api_get_report(filename):
    reports_dir = DATA_DIR / "documents"
    if ".." in filename or "/" in filename:
        return jsonify({"error": "Invalid filename"}), 400
    path = reports_dir / filename
    if not path.exists():
        return jsonify({"error": "Report not found"}), 404
    return jsonify({"content": path.read_text(encoding="utf-8")})


@app.route("/api/reports", methods=["POST"])
def api_save_report():
    reports_dir = DATA_DIR / "documents"
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    filename = data.get("filename")
    content = data.get("content", "")
    if not filename:
        return jsonify({"error": "Filename required"}), 400
    if not filename.endswith(".md"):
        filename += ".md"
    if ".." in filename or "/" in filename:
        return jsonify({"error": "Invalid filename"}), 400
    path = reports_dir / filename
    path.write_text(content, encoding="utf-8")
    return jsonify({"success": True})


@app.route("/api/reports/<filename>", methods=["DELETE"])
def api_delete_report(filename):
    reports_dir = DATA_DIR / "documents"
    if ".." in filename or "/" in filename:
        return jsonify({"error": "Invalid filename"}), 400
    path = reports_dir / filename
    if path.exists():
        path.unlink()
    return jsonify({"success": True})


# ═════════════════════════════════════════════════════════════════════════════
# API — FEEDS
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/feeds", methods=["GET"])
def api_feeds():
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT id, name, url, enabled, last_fetch, error_count FROM feeds ORDER BY created_at DESC")
        feeds = []
        for row in cur.fetchall():
            feeds.append({
                "id": row[0],
                "name": row[1],
                "url": row[2],
                "enabled": bool(row[3]),
                "last_fetch": row[4],
                "error_count": row[5],
            })
        return jsonify({"feeds": feeds})
    finally:
        con.close()


@app.route("/api/feeds", methods=["POST"])
def api_add_feed():
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    name = data.get("name", "")
    url = data.get("url", "")
    if not name or not url:
        return jsonify({"error": "Name and URL required"}), 400
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("INSERT INTO feeds (name, url, enabled) VALUES (?, ?, 1)", (name, url))
        feed_id = cur.lastrowid
        con.commit()
        return jsonify({"id": feed_id, "name": name, "url": url})
    except sqlite3.IntegrityError:
        return jsonify({"error": "Feed URL already exists"}), 400
    finally:
        con.close()


@app.route("/api/feeds/<int:feed_id>/toggle", methods=["POST"])
def api_toggle_feed(feed_id):
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("UPDATE feeds SET enabled = NOT enabled WHERE id = ?", (feed_id,))
        con.commit()
        cur.execute("SELECT enabled FROM feeds WHERE id = ?", (feed_id,))
        row = cur.fetchone()
        return jsonify({"enabled": bool(row[0])})
    finally:
        con.close()


@app.route("/api/feeds/refresh", methods=["POST"])
def api_feeds_refresh():
    """Trigger immediate feed refresh. Prevents duplicate runs with a lock."""
    if not _refresh_lock.acquire(blocking=False):
        return jsonify({"success": False, "message": "Feed refresh already in progress"})
    t = threading.Thread(target=_refresh_and_release, daemon=True)
    t.start()
    return jsonify({"success": True})


def _refresh_and_release():
    """Wrapper for feed refresh that releases the lock when done."""
    with _refresh_lock:
        refresh_feeds()


@app.route("/api/feeds/<int:feed_id>", methods=["DELETE"])
def api_delete_feed(feed_id):
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
        con.commit()
        return jsonify({"success": True})
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# API — KEYWORDS
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/keywords", methods=["GET"])
def api_keywords():
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT id, term, score, thread, enabled FROM keywords ORDER BY thread, term")
        keywords = []
        for row in cur.fetchall():
            keywords.append({"id": row[0], "term": row[1], "score": row[2], "thread": row[3], "enabled": bool(row[4])})
        return jsonify({"keywords": keywords})
    finally:
        con.close()


@app.route("/api/keywords", methods=["POST"])
def api_add_keyword():
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    term = data.get("term", "").strip().lower()
    try:
        score = int(data.get("score", 5))
    except (TypeError, ValueError):
        return jsonify({"error": "Score must be an integer"}), 400
    thread = data.get("thread", "other")
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("INSERT INTO keywords (term, score, thread, enabled) VALUES (?, ?, ?, 1)", (term, score, thread))
        keyword_id = cur.lastrowid
        con.commit()
        return jsonify({"id": keyword_id, "term": term, "score": score, "thread": thread})
    except sqlite3.IntegrityError:
        return jsonify({"error": "Keyword already exists"}), 400
    finally:
        con.close()


@app.route("/api/keywords/<int:keyword_id>", methods=["DELETE"])
def api_delete_keyword(keyword_id):
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("DELETE FROM keywords WHERE id = ?", (keyword_id,))
        con.commit()
        return jsonify({"success": True})
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# API — BLOCKED TERMS
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/blocked", methods=["GET"])
def api_blocked_terms():
    """List all blocked terms/phrases with their reasons."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT id, term, reason FROM blocked_terms ORDER BY term")
        terms = [{"id": row[0], "term": row[1], "reason": row[2]} for row in cur.fetchall()]
        return jsonify({"blocked": terms})
    finally:
        con.close()


@app.route("/api/blocked", methods=["POST"])
def api_add_blocked_term():
    """Add a blocked term/phrase. Articles matching this phrase will be silently skipped."""
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    term = data.get("term", "").strip().lower()
    reason = data.get("reason", "").strip()
    if not term:
        return jsonify({"error": "Term is required"}), 400
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("INSERT INTO blocked_terms (term, reason) VALUES (?, ?)", (term, reason))
        blocked_id = cur.lastrowid
        con.commit()
        return jsonify({"id": blocked_id, "term": term, "reason": reason})
    except sqlite3.IntegrityError:
        return jsonify({"error": "Blocked term already exists"}), 400
    finally:
        con.close()


@app.route("/api/blocked/<int:term_id>", methods=["DELETE"])
def api_delete_blocked_term(term_id):
    """Remove a blocked term/phrase."""
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("DELETE FROM blocked_terms WHERE id = ?", (term_id,))
        con.commit()
        return jsonify({"success": True})
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# API — AI ASSISTANT
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/ai/summarize", methods=["POST"])
def api_ai_summarize():
    """Summarize article text using the configured AI provider."""
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    text = data.get("text", "")
    if not text:
        return jsonify({"error": "Text is required"}), 400
    summary = ai_provider.summarize(text)
    if not summary:
        return jsonify({"error": "AI provider unavailable or request failed"}), 503
    return jsonify({"summary": summary})


@app.route("/api/ai/tags", methods=["POST"])
def ai_suggest_tags():
    """Suggest tags for article text using the configured AI provider."""
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    text = data.get("text", "")
    if not text:
        return jsonify({"error": "Text is required"}), 400
    tags = ai_provider.suggest_tags(text)
    return jsonify({"tags": tags})


@app.route("/api/ai/draft", methods=["POST"])
def ai_draft_article():
    """Generate a platform-optimized draft for an article."""
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    title = data.get("title", "")
    text = data.get("text", "")
    platform = data.get("platform", "x")
    if not title or not text:
        return jsonify({"error": "Title and text are required"}), 400
    if platform not in ("x", "substack", "patreon", "truthsocial"):
        return jsonify({"error": "Invalid platform. Use: x, substack, patreon, truthsocial"}), 400
    draft = ai_provider.draft_article(title, text, platform)
    if not draft:
        return jsonify({"error": "AI provider unavailable or request failed"}), 503
    return jsonify({"draft": draft, "platform": platform})


@app.route("/api/ai/status", methods=["GET"])
def ai_status():
    """Check if the AI provider is available."""
    # Try a simple request to Ollama
    if isinstance(ai_provider, OllamaProvider):
        try:
            resp = requests.get(f"{ai_provider.base_url}/api/tags", timeout=5)
            available = resp.status_code == 200
            models = []
            if available:
                models = [m.get("name", "") for m in resp.json().get("models", [])]
            return jsonify({
                "provider": "ollama",
                "available": available,
                "model": ai_provider.model,
                "models": models,
            })
        except requests.RequestException:
            return jsonify({"provider": "ollama", "available": False, "model": ai_provider.model})
    return jsonify({"provider": "unknown", "available": False})


# ═════════════════════════════════════════════════════════════════════════════
# API — PEDODICT (Trafficker Argot Dictionary)
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/pedodict/status", methods=["GET"])
def api_pedodict_status():
    """Show pedodict load status and stats."""
    pd = load_pedodict()
    inbound = pd.get("inbound", [])
    outbound = pd.get("outbound", [])
    return jsonify({
        "loaded": bool(inbound),
        "inbound_entries": len(inbound),
        "outbound_entries": len(outbound),
        "categories": {
            "food": sum(1 for e in inbound if "pizza" in e["coded"] or "food" in e.get("real", "").lower()),
        },
    })


@app.route("/api/pedodict/scan", methods=["POST"])
def api_pedodict_scan():
    """Scan text for coded trafficking argot. Returns matches and a boost score."""
    data = request.json
    if not data or not data.get("text"):
        return jsonify({"error": "Text is required"}), 400
    boost, matches = score_coded_terms(data["text"])
    return jsonify({"boost": boost, "matches": matches})


@app.route("/api/pedodict/swap", methods=["POST"])
def api_pedodict_swap():
    """Swap investigative terms for coded equivalents for publishing."""
    data = request.json
    if not data or not data.get("text"):
        return jsonify({"error": "Text is required"}), 400
    platform = data.get("platform", "x")
    swapped, flags = swap_for_publishing(data["text"], platform)
    return jsonify({
        "original": data["text"],
        "swapped": swapped,
        "flags": flags,
        "platform": platform,
        "changed": swapped != data["text"],
    })


@app.route("/api/pedodict/reload", methods=["POST"])
def api_pedodict_reload():
    """Force reload the pedodict from disk (after editing pedodict.yaml)."""
    load_pedodict(force=True)
    pd = load_pedodict()
    return jsonify({
        "status": "reloaded",
        "inbound_entries": len(pd.get("inbound", [])),
        "outbound_entries": len(pd.get("outbound", [])),
    })


# ═════════════════════════════════════════════════════════════════════════════
# API — CONFIG
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/config", methods=["GET"])
def api_get_config():
    safe_config = {k: v for k, v in config.items() if k != "database"}
    return jsonify(safe_config)


@app.route("/api/config", methods=["POST"])
def api_set_config():
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    for key, value in data.items():
        if key not in ["database"]:
            if isinstance(value, dict) and key in config and isinstance(config[key], dict):
                config[key].update(value)
            else:
                config[key] = value
    save_config()
    return jsonify({"success": True})


@app.route("/api/config/reset", methods=["POST"])
def api_reset_config():
    global config
    if not DEFAULT_CONFIG_PATH.exists():
        return jsonify({"error": "Default config file not found"}), 500
    try:
        with open(DEFAULT_CONFIG_PATH) as f:
            config = json.load(f)
    except json.JSONDecodeError as e:
        return jsonify({"error": f"Invalid default config: {e}"}), 500
    save_config()
    return jsonify({"success": True, "config": config})


@app.route("/api/settings/theme", methods=["POST"])
def api_set_theme():
    data = request.json
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400
    theme = data.get("theme", "dark")
    if theme not in ["light", "dark"]:
        return jsonify({"error": "Invalid theme"}), 400
    if "app" not in config:
        config["app"] = {}
    config["app"]["theme"] = theme
    save_config()
    return jsonify({"success": True, "theme": theme})


# ═════════════════════════════════════════════════════════════════════════════
# API — STATS
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/api/stats", methods=["GET"])
def api_stats():
    con = get_db()
    cur = con.cursor()
    try:
        cur.execute("SELECT COUNT(*) FROM articles")
        total = cur.fetchone()[0]

        cur.execute("SELECT status, COUNT(*) FROM article_metadata GROUP BY status")
        by_status = {row[0]: row[1] for row in cur.fetchall()}

        cur.execute("SELECT COUNT(*) FROM feeds")
        feeds_total = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM feeds WHERE enabled = 1")
        feeds_active = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM article_entities")
        total_entities = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM clusters")
        total_clusters = cur.fetchone()[0]

        return jsonify({
            "total_articles": total,
            "by_status": by_status,
            "total_feeds": feeds_total,
            "active_feeds": feeds_active,
            "total_entities": total_entities,
            "total_clusters": total_clusters,
        })
    finally:
        con.close()


# ═════════════════════════════════════════════════════════════════════════════
# UI ROUTES
# ═════════════════════════════════════════════════════════════════════════════


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/pins")
def api_pins():
    thread_filter = request.args.get("thread", "")
    con = get_db()
    cur = con.cursor()
    try:
        query = """
            SELECT a.id, a.title, a.link, a.published_at,
                   m.confidence_score as score, m.tagged_threads,
                   m.status, m.geo_lat, m.geo_lon, m.geo_place,
                   m.pin_type, m.pin_victim, m.pin_resolved, m.cluster_id
            FROM articles a
            JOIN article_metadata m ON a.id = m.article_id
            WHERE m.geo_lat IS NOT NULL AND m.geo_lat != 0 AND m.confidence_score > 0
        """
        params = []
        if thread_filter:
            query += " AND m.tagged_threads LIKE ?"
            params.append(f"%{thread_filter}%")
        query += " ORDER BY m.confidence_score DESC, a.published_at DESC LIMIT ?"
        params.append(PIN_RESULT_LIMIT)
        cur.execute(query, params)
        pins = []
        for row in cur.fetchall():
            pins.append({
                "id": row[0],
                "title": row[1],
                "link": row[2],
                "published_at": row[3],
                "score": row[4],
                "threads": json.loads(row[5] or "[]"),
                "status": row[6],
                "geo_lat": row[7],
                "geo_lon": row[8],
                "geo_place": row[9],
                "pin_type": row[10],
                "pin_victim": row[11],
                "pin_resolved": row[12],
                "cluster_id": row[13],
            })
        return jsonify({"pins": pins})
    finally:
        con.close()


@app.route("/api/version")
def version():
    return jsonify({"name": "NewsFeed"})


# ═════════════════════════════════════════════════════════════════════════════
# STARTUP
# ═════════════════════════════════════════════════════════════════════════════


def main():
    parser = argparse.ArgumentParser(description="NewsFeed — Investigative Journalism Research Platform")
    parser.add_argument("--port", type=int, default=None, help="Override port (default: 5050 or config)")
    parser.add_argument("--host", type=str, default=None, help="Override host (default: 127.0.0.1 or config)")
    args = parser.parse_args()

    logger.info("=" * 70)
    logger.info("NewsFeed — Investigative Journalism Research Platform")
    logger.info("=" * 70)

    load_config()
    init_db()

    # Configure AI provider from config
    ai_config = config.get("ai", {})
    if ai_config.get("enabled", True):
        global ai_provider
        if ai_config.get("provider") == "ollama":
            ai_provider = OllamaProvider(
                base_url=ai_config.get("ollama_url", "http://localhost:11434"),
                model=ai_config.get("model", "llama3.2"),
            )
            logger.info(f"AI provider: Ollama ({ai_config.get('model', 'llama3.2')}) at {ai_config.get('ollama_url', 'localhost:11434')}")
        else:
            logger.info(f"Unknown AI provider: {ai_config.get('provider')}")

    start_polling()

    port = args.port or config.get("app", {}).get("port", 5050)
    host = args.host or config.get("app", {}).get("host", "127.0.0.1")
    debug = config.get("app", {}).get("debug", False)

    logger.info(f"Starting server on http://{host}:{port}")

    try:
        app.run(host=host, port=port, debug=debug, use_reloader=False)
    except KeyboardInterrupt:
        logger.info("Shutting down...")
        stop_polling()
        sys.exit(0)


if __name__ == "__main__":
    main()
