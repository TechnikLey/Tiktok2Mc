# Changelog

## Unreleased

### Changed
- Gift images are no longer bundled in release builds; missing icons are downloaded in the background on app start (no blocking, no download cap) and stored in a persistent location outside versioned app payloads so updates do not re-download them.
- The dashboard shows a sidebar progress indicator while gift images are being downloaded.
- The Actions gift sync endpoint now refreshes the catalog immediately and triggers image downloads in the background.

### Fixed
- Removed the API/tool version label from the sidebar status area (kept the live connection status indicator).
- Hooks tab now shows a proper management/empty state like the Plugins tab.
- Added a quick "Reconnect TikTok" action in the sidebar when the TikTok connection is disabled.
- Fixed Diagnostics metric cards (RCON/Trigger queue etc.) so labels and values render cleanly.
- Gift image lookup now supports WebP/JPG/GIF icons in addition to PNG.
- Stale gift images are pruned automatically when gifts are removed from the synced catalog.
