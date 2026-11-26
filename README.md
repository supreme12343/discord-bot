# discord Bot

**A Discord community bot with games, a virtual economy, AI tools, and a companion web experience.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![discord.py 2.7](https://img.shields.io/badge/discord.py-2.7-5865F2?logo=discord&logoColor=white)](https://discordpy.readthedocs.io/)
[![Flask](https://img.shields.io/badge/Web-Flask-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)

The project brings the bot, browser-based game pages, and supporting API services together in one workspace. The Discord features are organized into cogs; the web experience combines Flask routes with a pnpm workspace for the API and component preview.

## What it includes

| Area | Highlights |
| --- | --- |
| **Community and games** | Wordle, heists, football, crafting, garage, and other interactive features |
| **Economy and trading** | Businesses, stocks, portfolios, trades, real estate, leveling, and server events |
| **AI and utilities** | AI chat, development assistant, announcements, and community tools |
| **Web experience** | Game pages, hub, admin tools, and API services |
| **Terminal console** | `d.py` lists Discord channels, completes channel and member names, shows display names, supports mentions, and can broadcast to writable channels |

Features depend on the bot’s Discord permissions, enabled intents, and configured service keys.

## Quick start

### Requirements

- Python 3.11 or newer
- A Discord application and bot added to your server
- Node.js and pnpm for the API and component-preview services

### Install Python dependencies

From the project root:

```bash
python -m pip install -r requirements.txt
```

### Configure secrets

Set `DISCORD_TOKEN` using Replit Secrets or your hosting provider’s secret manager. Never put bot tokens, API keys, or webhook URLs in source files or commit them to GitHub.

Optional integrations use environment variables such as `GEMINI_KEY_1` through `GEMINI_KEY_5`, `GEMINI_API_KEY`, `GOOGLE_SEARCH_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_SEARCH_CX`, and `NEWS_WEBHOOK_URL`. `OWNER_ID`, `DASHBOARD_URL`, and `PORT` can also be configured for your deployment.

For channel and member features, enable the **Message Content Intent** and **Server Members Intent** in the Discord Developer Portal, then grant the bot the appropriate server permissions.

### Start the bot and website

```bash
python main.py
```

This starts the Discord bot and the Python web server. In Replit, use the project’s Run workflow to start the configured services together.

## Terminal console

The standalone terminal client is `d.py`:

```bash
python d.py
```

It uses `DISCORD_TOKEN` from the environment. Inside the console:

- Type `:to <channel>` and press **Tab** to complete a channel name.
- Type `@<name>` and press **Tab** to complete a member mention.
- Use `:all` to select broadcast mode, or `:broadcast <message>` to send one message to every writable channel.
- Type `:help` to see all commands.

Broadcast mode can post the message in multiple channels. Check the active target shown in the prompt before sending.

## Optional API services

Install the workspace dependencies from the project root:

```bash
pnpm install
```

Run the API server in a separate terminal:

```bash
pnpm --filter @workspace/api-server run dev
```

Run the component preview when needed:

```bash
pnpm --filter @workspace/mockup-sandbox run dev
```

## Project layout

```text
.
├── main.py                    Discord bot and Flask web server
├── d.py                       Standalone terminal console
├── cogs/                      Discord feature modules
├── *.html, templates/         Browser pages and templates
├── artifacts/api-server/      TypeScript API service
├── artifacts/mockup-sandbox/  Component preview workspace
├── lib/                       Shared workspace packages
├── requirements.txt           Python dependencies
└── pnpm-workspace.yaml        JavaScript workspace definition
```

Runtime state, local credentials, user memories, uploads, and backups are intentionally kept out of the public source snapshot. Configure secrets separately for each deployment.

## Security

- Keep `DISCORD_TOKEN`, Gemini keys, Google API keys, and webhook URLs in a secret manager.
- Do not commit local state files, session data, user records, or backups.
- Use a test Discord server when developing or changing commands that send messages.

## Contributing

Issues and pull requests are welcome. Before opening a pull request, check Python syntax:

```bash
python -m py_compile main.py d.py
```

For TypeScript changes, use `pnpm run typecheck`. The API package currently reports existing type errors, so the full workspace check is not clean yet. Include a short description of the change and any setup steps needed to test it.
