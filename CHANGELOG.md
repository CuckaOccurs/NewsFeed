# Changelog

All notable changes to NewsFeed will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-04-08

### Added

#### Core Features
- RSS/Atom feed aggregation from unlimited sources
- Automatic article scoring by keyword matching
- Detection threads: children, trafficking, government, money (extensible)
- Research workflow: Inbox → In-Review → Verified → Published → Archived
- Full-text search across articles
- Internal note management for articles
- Article linking and relationship discovery
- Markdown/CSV/JSON export with metadata

#### Backend
- Flask-based HTTP server
- SQLite database with 9 optimized tables
- Background polling thread for feed updates
- RESTful API with 20+ endpoints
- Configurable keyword and thread management
- Built-in error handling and logging

#### Frontend
- Single-page application (SPA)
- 5 main views: Inbox, Research Board, Threads, Feeds, Settings
- Dark theme with CSS variables (fully customizable)
- Responsive design (desktop/tablet)
- Real-time statistics
- Bulk operations

#### Configuration
- Built-in default configuration
- User configuration (persisted)
- Database path relocation support
- All settings customizable via UI or config file
- Optional communications integration (Telegram, Slack, webhooks)

#### Documentation
- Complete README with setup and usage guide
- API documentation
- First-run setup instructions
- Troubleshooting guide
- Architecture documentation

### Technical Details

- **Backend**: 806 lines of Python (Flask, SQLite)
- **Frontend**: 1,453 lines (HTML/CSS/JavaScript)
- **Total**: ~2,300 lines of production code
- **Dependencies**: Flask, requests (minimal, standard library heavy)
- **Portable**: Self-contained folder structure, runs on Windows/Mac/Linux
- **Local-only**: All data stored locally, no cloud dependencies

---

## [Unreleased]

### Planned Features

- Multi-user support with login
- Real-time collaboration
- Advanced NLP entity extraction
- Knowledge graph visualization
- Plugin system for custom threads
- Mobile app (React Native)
- Full-text search engine (Elasticsearch optional)
- Article similarity scoring (ML)
- Automated metadata extraction
- Social media integration (Twitter, Mastodon API)
- Real-time article monitoring by location
- Investigation project templates
- Batch import/export
- Article versioning and audit trail
