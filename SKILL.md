---
name: hermes-antigravity-bridge
description: >-
  Sets up and manages the local OpenAI-compatible bridge proxy that routes Hermes Agent chat completion requests to the local Antigravity runtime, leveraging built-in Gemini account credits.
---

# Hermes Antigravity Bridge

## Overview
This skill configures a local proxy server running on port `8089` to intercept OpenAI chat completions requests from Hermes Agent. It automatically extracts Antigravity authentication parameters (CSRF token, active LS port) from running processes and delegates prompts to the Antigravity command line helper (`agentapi`). It also handles typewriter Server-Sent Events (SSE) streaming and stateful conversation mapping to prevent duplicate cards in the Antigravity desktop app.

## Quick Start
To install and start the daemon:
```bash
python3 setup.py install
```

To stop and remove the daemon:
```bash
python3 setup.py uninstall
```

## Utility Scripts
The skill provides a `setup.py` management CLI:
- **`python3 setup.py install`**: Installs `antigravity_bridge.py` in the workspace folder, configures and starts the launchd daemon, and updates `~/.hermes/config.yaml` to point to the bridge.
- **`python3 setup.py uninstall`**: Unloads the launchd daemon, deletes the plist configuration, and removes the copy of the bridge script.

## Rate Limiting
No external network rate limits apply because the proxy operates purely on your local loopback address (`localhost:8089` to `localhost:52003/52004`).

## Common Mistakes
- **Antigravity Desktop app is not running**: Ensure the Antigravity Desktop app is running and active on your Mac so the proxy can auto-detect the CSRF token and listen port. If Antigravity is closed, the setup and bridge calls will fail with a daemon lookup error.
- **Python stdout/stderr buffering**: The launchd plist runs Python with the `-u` unbuffered flag. If modified, stdout/stderr will buffer and log files (`antigravity_bridge.log` and `.err`) will appear empty until flush.
- **iCloud Path Syncing**: Make sure the skill is placed in `~/.hermes/config.yaml`'s `external_dirs` or copied directly to the folder in Obsidian's iCloud directories for automatic discovery by other agents.
