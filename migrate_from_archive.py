#!/usr/bin/env python3
"""Migrate V3 database into current schema."""
import sqlite3
import sys
import os

V3_DB = os.path.expanduser("~/Projects/apps/NewsFeed/_archive/watchfeed-v2/db/watchfeed.db")
CURRENT_DB = os.path.expanduser("~/Projects/apps/NewsFeed/NewsFeed/db/watchfeed.db")

if not os.path.exists(V3_DB):
    print(f"V3 DB not found at {V3_DB}")
    sys.exit(1)

# Start current app (create schema)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir))
import importlib.util
spec = importlib.util.spec_from_file_location("app", "app.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
app.load_config()
app.init_db()

v3 = sqlite3.connect(V3_DB)
v3.row_factory = sqlite3.Row
current = app.get_db()
cur = current.cursor()

# ── Migrate feeds ──
v3cur = v3.cursor()
v3cur.execute("SELECT * FROM feeds ORDER BY id")
feeds = v3cur.fetchall()
for f in feeds:
    cur.execute(
        "INSERT OR IGNORE INTO feeds (id, name, url, enabled, last_fetch, error_count, created_at) VALUES (?,?,?,?,?,?,?)",
        (f["id"], f["name"], f["url"], f["enabled"], f["last_fetch"], f["error_count"], f["created_at"]),
    )
print(f"Migrated {len(feeds)} feeds")

# ── Migrate articles ──
v3cur.execute("SELECT * FROM articles ORDER BY id")
articles = v3cur.fetchall()
for a in articles:
    cur.execute(
        "INSERT OR IGNORE INTO articles (id, feed_id, title, link, description, content, published_at, fetched_at, guid) VALUES (?,?,?,?,?,?,?,?,?)",
        (a["id"], a["feed_id"], a["title"], a["link"], a["description"], a["content"] or "",
         a["published_at"], a["fetched_at"], a["guid"]),
    )
print(f"Migrated {len(articles)} articles")

# ── Migrate article_metadata ──
v3cur.execute("SELECT * FROM article_metadata ORDER BY article_id")
metas = v3cur.fetchall()
for m in metas:
    cur.execute(
        """INSERT OR IGNORE INTO article_metadata
           (article_id, status, confidence_score, internal_notes, tagged_threads, external_tags,
            verified_at, published_at, created_at, updated_at,
            geo_lat, geo_lon, geo_place, pin_type, pin_victim, pin_resolved)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (m["article_id"], m["status"], m["confidence_score"], m["internal_notes"],
         m["tagged_threads"], m["external_tags"], m["verified_at"], m["published_at"],
         m["created_at"], m["updated_at"], m["geo_lat"], m["geo_lon"], m["geo_place"],
         m["pin_type"], m["pin_victim"], m["pin_resolved"]),
    )
print(f"Migrated {len(metas)} metadata rows")

# ── Migrate keywords ──
v3cur.execute("SELECT * FROM keywords ORDER BY id")
keywords = v3cur.fetchall()
for k in keywords:
    cur.execute(
        "INSERT OR IGNORE INTO keywords (id, term, score, thread, enabled) VALUES (?,?,?,?,?)",
        (k["id"], k["term"], k["score"], k["thread"], k["enabled"]),
    )
print(f"Migrated {len(keywords)} keywords")

# ── Migrate notes ──
v3cur.execute("SELECT * FROM notes ORDER BY id")
notes = v3cur.fetchall()
for n in notes:
    cur.execute(
        "INSERT OR IGNORE INTO notes (id, article_id, text, created_at, updated_at) VALUES (?,?,?,?,?)",
        (n["id"], n["article_id"], n["text"], n["created_at"], n["updated_at"]),
    )
print(f"Migrated {len(notes)} notes")

# ── Migrate article_links ──
v3cur.execute("SELECT * FROM article_links")
links = v3cur.fetchall()
for l in links:
    cur.execute(
        "INSERT OR IGNORE INTO article_links (source_article_id, target_article_id, reason) VALUES (?,?,?)",
        (l["source_article_id"], l["target_article_id"], l["reason"]),
    )
print(f"Migrated {len(links)} article links")

# ── Reset keyword id sequence ──
cur.execute("SELECT COALESCE(MAX(id),0)+1 FROM keywords")
next_id = cur.fetchone()[0]
# sqlite doesn't have setval, but the sequence auto-increments

current.commit()
current.close()
v3.close()

print("\nMigration complete!")
print(f"Current DB: {CURRENT_DB}")
