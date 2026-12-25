---
name: game-footage
description: Use when making videos, clips or many screenshots of a game. Keep them small.
---

# Game footage

Uncompressed frames are huge: a minute of 1080p at 60 fps is about 30 GB, and a normal video of it is usually hundreds of times smaller. Never leave raw frames on disk as the result.

- **A game connected to PlayRelay:** call `relay_record` with a new `.mp4` path, then keep playing. It compresses while it records.
- **A game's own renderer or capture tool:** pipe its frames straight into a video encoder such as ffmpeg instead of saving them first. Use a lossless codec when a check compares exact pixels.
- **Frames that must exist as files for a while:** encode them when the render ends, check that the video plays and has the right length, then remove the frames you made.
- **Screenshots:** save JPEG or PNG, not raw or BMP.

Only remove files you made in this task. Older footage belongs to the user, so ask first.
