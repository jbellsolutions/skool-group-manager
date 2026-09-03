# Skool Group Operator

![Skool Group Operator welcoming and activating a connected member community](docs/assets/skool-group-operator.jpg)

Your always-on AI employee for welcoming members, publishing useful content, noticing disengagement, and keeping a [Skool](https://www.skool.com) community moving every day.

One deployment operates one group with its own brand voice, schedule, content themes, member lifecycle, and guardrails.

## The business outcome

A community grows when new members know what to do next, active members keep finding value, and quiet members do not disappear unnoticed. Skool Group Operator owns that operating rhythm so the founder can lead the community instead of chasing the checklist.

It can help you:

- Welcome new members and guide them through a structured onboarding sequence.
- Publish three useful content drops a day on the configured schedule.
- Detect stalled members and prepare timely coaching nudges.
- Track the member journey from new arrival through activation, graduation, or churn.
- Monitor resource links and route broken items for human review.
- Produce a daily operations report so the owner sees what happened and what needs attention.

## Daily operating cycle

```text
Member sync → Morning value post → Welcome and drip messages
     ↓                                      ↓
Daily report ← Re-engagement review ← Afternoon content and member support
```

Human judgment stays in the loop. Daily outreach caps, one-message-per-member limits, credential isolation, auth-failure shutdowns, and review queues are enforced by the implementation.

## Quick Start

Choose either the Railway path for a managed cloud service or the guided local customization path. In both cases, begin with the example configuration, load your real community context, confirm the guardrails, and run a controlled login test before enabling the schedule.

---

## Path A — Deploy to Railway

### Step 1 — Fork and configure

```bash
# Fork https://github.com/jbellsolutions/skool-group-manager on GitHub
# Then clone your fork:
git clone https://github.com/YOUR-USERNAME/skool-group-manager.git
cd skool-group-manager
```

Copy the example config and edit it for your group:

```bash
cp examples/ai-integrators/config.yaml config.yaml
```

Open `config.yaml` and update at minimum:
- `group.name`, `group.slug`, `group.skool_url`
- `operator.name`, `operator.brand_name`
- `content.post_topics`
- `engagement.intake_call_time`

Commit and push:

```bash
git add config.yaml
git commit -m "config: add my group config"
git push
```

### Step 2 — Create a Railway service

1. Go to [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**
2. Select your fork
3. Railway detects the Dockerfile and starts building

### Step 3 — Set environment variables

In the Railway service dashboard → **Variables**:

| Variable | Required | Description |
|---|---|---|
| `SKOOL_EMAIL` | Yes | Your Skool login email |
| `SKOOL_PASSWORD` | Yes | Your Skool login password |
| `ANTHROPIC_API_KEY` | Yes | Get at console.anthropic.com |
| `SLACK_WEBHOOK_URL` | Recommended | Incoming webhook for daily reports |
| `WEBHOOK_SECRET` | Recommended | Authenticates /trigger and /call-notes API |
| `OPENAI_API_KEY` | Optional | Fallback LLM if Anthropic is unavailable |
| `EXA_API_KEY` | Optional | AI news search (requires `features.exa_content_research: true`) |

### Step 4 — Add a persistent volume

In the Railway project canvas → open your service → **New Volume**:
- **Mount Path**: `/app/vault`
- **Name**: `vault-data`

> **Critical:** Without this volume, all member tracking history is wiped on every redeploy.

### Step 5 — Verify it's running

```bash
curl https://your-service.railway.app/health
# → {"ok": true, "service": "skool-group-manager"}
```

The scrape agent runs at 07:45 on first boot and bootstraps the member database from your live Skool group.

---

## Path B — Guided custom configuration

Clone the repo, open in Claude Code, and run the guided interview:

```bash
git clone https://github.com/jbellsolutions/skool-group-manager.git
cd skool-group-manager
claude
```

Claude reads `CLAUDE.md` and `onboarding.md`, then walks you through 12 questions to generate a config for your specific group — voice, topics, schedule, DM strategy, KPIs.

---

## Config Reference

`config.yaml` at the project root controls everything. Full schema and two reference configs:

- `examples/ai-integrators/config.yaml` — AI community, 25 DMs/day, 7-day drip
- `examples/sanders/config.yaml` — Career coaching, weekdays-only, 15 DMs/day

---

## API

The service exposes 4 endpoints:

```
GET  /health       — liveness probe (no auth)
POST /trigger      — manually fire any agent (X-Webhook-Secret required)
POST /call-notes   — write call recap + dispatch engagement agent (auth required)
GET  /status       — per-agent run status + DM counter today (no auth)
```

**Trigger any agent manually:**
```bash
curl -X POST https://your-service.railway.app/trigger \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: your-secret" \
  -d '{"trigger": "scrape"}'
```

**Valid triggers:** `scrape`, `morning`, `afternoon`, `jap_review`, `eod_report`,
`resources_check`, `call_notes`, `all`

---

## Daily Schedule

| Time | Agent | What it does |
|---|---|---|
| 06:00 Mon | resources_agent | Check resource links for broken URLs |
| 07:45 | scrape_agent | Scrape members + activity, merge DB |
| 08:00 | morning burst | Content post + welcome/drip DMs + recruiting (concurrent) |
| 14:00 | content_agent | Afternoon post drop 1 |
| 16:00 | content_agent | Afternoon post drop 2 |
| 17:00 | jap_agent | Stall detection + coaching DMs |
| 18:00 | eod_agent | Apply member updates + Slack report |

Times are in your configured timezone (`config.schedule.timezone`).

---

## Member Lifecycle

```
NEW_MEMBER → INDOCTRINATING → ACTIVE → STALLED → RE_ENGAGED → GRADUATED | CHURNED
```

- New members get a welcome DM and enter a drip sequence
- After the drip completes, they graduate to ACTIVE
- Members who go quiet past the stall threshold get coaching DMs
- Members who leave Skool are automatically marked as CHURNED

Member data persists in `vault/data/<slug>-members.md`.

---

## Unbreakable Rules

- One DM per member per day (hard limit)
- Daily DM cap is enforced by `daily_outreach_target`
- Broken resource links create PendingActions — never auto-edited
- Skool credentials only in env vars — never in config or code
- 3 consecutive Skool auth failures → all browser agents halt + Slack alert

---

## Local Development

```bash
uv sync
cp .env.example .env   # fill in your keys

# Validate config
uv run python scripts/validate_config.py

# Test browser login
uv run python scripts/test_browser.py

# Run the server
uv run uvicorn skool_manager.main:app --reload --port 8080

# Run tests
uv run pytest tests/
```

---

## Requirements

- Python 3.12+
- uv (package manager)
- Playwright Chromium (auto-installed by Dockerfile)
- Anthropic API key (required)
- Slack webhook (recommended for reports)
