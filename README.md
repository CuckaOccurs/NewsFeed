# NewsFeed — Investigative Journalism Research Platform

A self-contained, portable news aggregation and research management tool for journalists and investigators. Fetch feeds, score articles automatically, manage research workflow, track verification status, and export with full provenance.

## Features

- **RSS/Atom Feed Aggregation** — Add unlimited feed sources
- **Auto-Scoring** — Articles scored against configurable keywords and detection threads
- **Research Workflow** — Track article status: Inbox → In Review → Verified → Published
- **Full-Text Search** — Find articles by keywords, threads, or custom search
- **Internal Notes** — Annotate articles with research observations
- **Article Linking** — Connect related articles across feeds
- **Export** — Markdown, CSV, JSON export with metadata
- **Dark Theme** — Professional dark UI with CSS variables
- **Portable** — Self-contained folder structure, all data local
- **Zero Dependencies** — Runs on standard Python + Flask (no external services)

## Installation

### Requirements

- Python 3.9+
- pip

### Quick Start

```bash
# Clone/download the project
cd newsfeed_clean

# Install dependencies
pip install -r requirements.txt

# First run (creates database, config, folders)
python app.py

# Open browser to http://localhost:5050
```

### First Run

When you start the app for the first time, it will:

1. Create the folder structure:
   ```
   newsfeed_clean/
   ├── db/
   │   └── watchfeed.db          # SQLite database
   ├── data/
   │   ├── exports/              # Exported articles
   │   ├── documents/            # Uploaded files
   │   └── cache/                # Geocoding cache
   ├── config/
   │   ├── default_config.json   # Built-in defaults
   │   └── user_config.json      # Your settings
   └── logs/
       └── app.log               # Activity log
   ```

2. Initialize the database with default schema
3. Load default keywords and threads
4. Start the app on port 5050

### Custom Port

```bash
python app.py --port 5051
```

## Configuration

Edit `config/user_config.json` to customize:

- **Feed polling interval** (default: 300 seconds)
- **Article retention** (default: 3 days)
- **Minimum article scores** (for display filtering)
- **Geocoding** (enable/disable Nominatim)
- **Detection threads** (children, trafficking, government, money)
- **Communications** (Telegram, Slack, webhooks)

```json
{
  "app": {
    "port": 5050,
    "debug": false,
    "theme": "dark"
  },
  "feeds": {
    "poll_interval_seconds": 300,
    "timeout_seconds": 15
  },
  "threads": {
    "children": {
      "keywords": ["child", "children", "minor", "abuse", ...],
      "enabled": true
    }
  }
}
```

## Usage

### Adding Feeds

1. Go to **Feeds** view
2. Click **+ Add Feed**
3. Enter feed name and RSS/Atom URL
4. Feed will fetch on next poll cycle (or click **Refresh Now**)

### Managing Articles

**Inbox View:**
- View all unread articles
- Click article to see details
- Change status in dropdown
- Add notes
- Click source link to read full article

**Research Board:**
- Kanban-style columns: Inbox → In Review → Verified → Published
- Drag cards between columns (TODO: implement drag)
- Bulk select and export

**Threads View:**
- See all detection keywords
- Keywords grouped by thread (children, trafficking, government, money)
- Edit keywords in Settings

### Research Workflow

1. **Inbox** — New articles, unsorted
2. **In Review** — Reading, checking sources
3. **Verified** — Fact-checked, ready for publication
4. **Published** — Exported or published externally
5. **Archived** — Closed/reference only

### Exporting

Click **Export** on an article to download as Markdown with:
- Title, link, source
- Current status
- Detection threads
- Confidence score
- All internal notes

Export multiple verified articles at once to create a research package.

## Database Relocation

By default, the database lives in `./db/watchfeed.db` next to the app. To move it:

1. Go to **Settings** → **Database**
2. Click **Relocate...**
3. Choose new path
4. App will copy data and update config automatically

Useful for:
- Syncing to cloud storage (Nextcloud, Dropbox, etc.)
- Storing on fast RAM drive
- Backing up to external drive

## Communications

Optionally integrate with your team's communication tools:

### Telegram

When you mark an article as "verified", get instant Telegram notification:

1. Create a bot: [@BotFather](https://t.me/BotFather)
2. Get your Chat ID: [@userinfobot](https://t.me/userinfobot)
3. Add token and chat ID in **Settings** → **Communications** → **Telegram**

### Slack

Post verified articles to a Slack channel:

1. Create incoming webhook: https://api.slack.com/apps → Incoming Webhooks
2. Copy webhook URL
3. Add to **Settings** → **Communications** → **Slack**

### Webhook

Send HTTP POST to any URL when article status changes:

```json
{
  "article_id": 123,
  "title": "...",
  "status": "verified",
  "threads": ["trafficking", "government"],
  "link": "...",
  "timestamp": "2026-04-08T16:00:00Z"
}
```

## API

All API endpoints are local to the app and documented in `/docs/API.md`.

### Key Endpoints

```
GET  /api/articles                # Fetch articles
POST /api/articles/:id/status     # Update article status
POST /api/articles/:id/note       # Add note
GET  /api/feeds                   # List feeds
POST /api/feeds                   # Add feed
POST /api/keywords                # Add keyword
GET  /api/config                  # Get configuration
POST /api/config                  # Update configuration
GET  /api/stats                   # Platform statistics
```

## Performance

- **Memory:** ~50-100MB for typical setup (50-100 feeds, 10K articles)
- **CPU:** Minimal (polling thread sleeps between fetches)
- **Disk:** ~50MB per 10K articles in database
- **Network:** Only when polling feeds (configurable interval)

### RAM Drive (Linux/Cachy OS)

To run the app from RAM for speed:

```bash
# Create 1GB RAM drive
sudo mkdir -p /mnt/ramdisk
sudo mount -t tmpfs -o size=1G tmpfs /mnt/ramdisk

# Copy app there
cp -r ~/Projects/apps/NewsFeed/newsfeed_clean /mnt/ramdisk/newsfeed

# Run from RAM
cd /mnt/ramdisk/newsfeed
python app.py

# Database will be in RAM (fast reads/writes)
# Periodically backup: cp db/watchfeed.db ~/backup/
```

## Troubleshooting

### "Failed to fetch feed"

- Check feed URL is valid RSS/Atom
- Check internet connection
- Check feed server isn't blocking requests
- Increase timeout in Settings

### "Articles not updating"

- Check poll interval in Settings (default: 5 minutes)
- Click **Refresh Now** to force fetch
- Check app logs: `tail -f logs/app.log`

### "Database locked"

- Only one instance can access database at a time
- Close other NewsFeed windows
- Check for stale processes: `ps aux | grep app.py`

### "Out of memory"

- Reduce article retention (Settings → Article Retention)
- Disable geocoding (Settings → General)
- Archive old articles to reduce active set

## Legal & Privacy

- **Data storage:** All data stored locally, never transmitted
- **Feed content:** Fetched from public RSS feeds only
- **Privacy:** No tracking, no analytics, no external calls except:
  - Nominatim for geocoding (if enabled) — rate-limited
  - Feed URLs you add
  - Communication services you configure (Telegram, Slack)

## Development

### Project Structure

```
newsfeed_clean/
├── app.py               # Flask server + feed engine
├── setup.py             # First-run wizard (TODO)
├── requirements.txt     # Dependencies
├── db/                  # SQLite database
├── config/              # Configuration files
├── data/                # Exports, documents, cache
├── static/              # HTML + CSS + JS
└── logs/                # Activity logs
```

### Adding a New Detection Thread

1. Edit `config/default_config.json`:
   ```json
   "threads": {
     "my_thread": {
       "keywords": ["keyword1", "keyword2", ...],
       "enabled": true
     }
   }
   ```

2. Restart app — keywords loaded automatically

3. Articles re-scored on next poll

### Adding a Communication Channel

1. Create a `Communicator` class in app.py
2. Implement `send(article, status)` method
3. Register in config
4. Add UI in Settings view

## Support

- **Documentation:** See `/docs/` folder
- **Issues:** Report on GitHub
- **Discussions:** GitHub Discussions

## License

[TODO: License type]

## Changelog

### v1.0.0 (Initial Release)

- Core feed aggregation
- Keyword-based scoring
- Research workflow management
- Export functionality
- Communications integration
- Dark theme UI

---

**NewsFeed** — Making investigative journalism tools for everyone.
