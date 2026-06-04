# WATCHFEED / NEWSFEED - Version Management

## Current Structure

### `NewsFeed/` (CURRENT / ACTIVE)
- **Status**: Production, actively running
- **Port**: 5050
- **Features**: Full-text extraction, named entity extraction, automatic story clustering, entity search, cluster view, full-text search
- **Layout**: Multi-panel with Inbox, Board, Clusters, Entities, Reports, Threads, Feeds, Settings
- **Run**: `cd NewsFeed && python app.py`

### `_archive/watchfeed_app.py` (LEGACY / STABLE)
- **Status**: Previous production version, archived
- **Port**: 5050 (historical)
- **Features**: Basic RSS aggregation, keyword scoring, Adwaita Dark theme
- **Layout**: 3-column (left feed, center workspace, right details)
- **Archived code improvements**: LRU geo cache, centralized config constants, better error handling

### `_archive/watchfeed-v2/` (ABANDONED)
- **Status**: Incomplete redesign, archived
- **Was being built with**: Map-centric layout (God's Eye View inspired)

---

## Development Workflow

### Keep Stable (v1)
- Continue running on port 5050
- Use for production curation
- Make bug fixes here if needed
- Reference for testing

### Experimental (v2)
- Run on port 5051 when testing
- Can break and rebuild freely
- Independent database = no data loss risk
- When stable, can merge back to v1

---

## Database Migration (When Ready)

When v2 is complete and stable:
1. Backup current v1 database
2. Export article data from v1
3. Import into v2 with mapping
4. Test thoroughly
5. Switch production to v2

---

## Implementation Plan (v2)

See `/home/cuckaoccurs/.copilot/session-state/.../plan.md` for full details.

### Phase 1: Settings Infrastructure
- Configurable theme, keywords, block words
- Collection manager (add/edit investigation groups)

### Phase 2: Layout Redesign  
- Map-centric interface
- Floating left/right panels

### Phase 3: Article Metadata
- Full status/tag/collection editor in right panel

### Phase 4: Intelligence Features
- Article linking and relationship visualization

### Phase 5: Polish & Export
- Social media queue, export, timeline scrubber
