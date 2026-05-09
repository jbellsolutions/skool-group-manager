# Skool Group Manager — Project Map

This is a standalone, one-click-deployable Railway service that automates a Skool community.
One deployment = one Skool group. All config lives in `config.yaml`.

---

## Quick Orientation

```
config.yaml                  ← single config per deployment
src/skool_manager/
├── main.py                  ← entrypoint (uvicorn + APScheduler lifespan)
├── config.py                ← load_config() + validate_config()
├── models.py                ← Member, BucketUpdate, DmCandidate, RunStatus
├── scheduler.py             ← AsyncIOScheduler, 7 cron jobs
├── server.py                ← FastAPI: /health /trigger /call-notes /status
├── orchestrator/
│   ├── hermes.py            ← dispatch(config, trigger) → agent
│   ├── daily_run.py         ← thin wrappers for APScheduler job registration
│   └── dm_budget.py         ← 9-tier priority queue, DM budget allocation
├── agents/
│   ├── scrape_agent.py      ← 07:45 — scrape members + activity → merge DB
│   ├── content_agent.py     ← 08:00/14:00/16:00 — generate + post content
│   ├── engagement_agent.py  ← 08:00 — welcome DMs, drip, call-recap
│   ├── recruiting_agent.py  ← 08:00 — outreach to warm leads
│   ├── jap_agent.py         ← 17:00 — stall detection + coaching nudges
│   ├── eod_agent.py         ← 18:00 — atomic bucket-update apply + Slack report
│   └── resources_agent.py   ← 06:00 Mon — HTTP health-check on resource links
├── browser/
│   ├── session.py           ← Playwright login, cookie persistence, browser lock
│   ├── runner.py            ← run_playbook(name, context) dispatcher
│   └── playbooks/           ← Python playbooks (YAML = spec docs)
├── tools/
│   ├── dm_counter.py        ← async-safe DM dedup (dm-sent.txt + asyncio.Lock)
│   ├── model_client.py      ← Anthropic (primary) + OpenAI (fallback)
│   ├── slack_client.py      ← post_message(webhook_url, text)
│   └── exa_client.py        ← search_recent_content, search_social_leads
└── vault/
    ├── reader.py            ← load_members_db, load_content_history, run_dir
    ├── writer.py            ← write_run_file, write_member_activity, write_bucket_updates
    ├── merger.py            ← merge_scraped_into_db (CRITICAL — see below)
    └── context.py           ← context index builder

vault/
├── data/                    ← COMMITTED — members.md, content-history.md
├── skills/                  ← COMMITTED — skill briefs, DM templates, drip sequence
├── runs/                    ← GITIGNORED — YYYY-MM-DD/ run outputs
├── secrets/                 ← GITIGNORED — cookies.json
└── projects/                ← GITIGNORED — context index
```

---

## Daily Run Sequence

```
06:00 Mon  resources_agent   — HTTP health-check on config.resources.links
07:45      scrape_agent       — scrape Skool members + activity → merge into members.md
08:00      morning burst (concurrent):
             content_agent    — generate + post morning content
             engagement_agent — welcome DMs, drip DMs, call-recap DMs
             recruiting_agent — outreach DMs to warm leads
14:00      content_agent      — afternoon post drop 1
16:00      content_agent      — afternoon post drop 2
17:00      jap_agent          — stall detection + coaching nudge DMs
18:00      eod_agent          — apply bucket-updates → members.md + Slack report
```

Browser actions from concurrent morning agents are serialized by `run_playbook_exclusive`
lock in `browser/session.py`. LLM calls and file I/O run in parallel.

---

## Member Lifecycle

```
PROSPECT → NEW_MEMBER → INDOCTRINATING → ACTIVE → STALLED → RE_ENGAGED → GRADUATED | CHURNED
```

- `NEW_MEMBER`: first_seen_date == today. Welcome DM queued.
- `INDOCTRINATING`: welcome DM sent. Drip sequence running (drip_day 1..N).
- `ACTIVE`: drip complete. Engaging in group.
- `STALLED`: today - last_activity_date > config.jap.stall_threshold_days.
- `RE_ENGAGED`: was STALLED, now active again (last 7 days activity).
- `GRADUATED`: completed KPIs.
- `CHURNED`: absent from scrape + not already GRADUATED/CHURNED.

**Day 1 bootstrap guard**: members whose `skool_join_date` is older than `drip_sequence_days`
start as `ACTIVE` (not `NEW_MEMBER`) — avoids mass welcome DM spam on first deploy.

---

## Vault Write Rules

**ONLY `eod_agent` writes to `members.md` directly.**

All other agents write staging entries to `vault/runs/<today>/bucket-updates.md`.
EOD reads all updates and applies them atomically at 18:00.

This means: the member DB is always consistent as-of-yesterday + today's EOD apply.
During the day, check `vault/runs/<today>/bucket-updates.md` for pending changes.

### bucket-updates.md format
```yaml
updates:
  - username: jdoe
    action: set_stage     # set_stage | set_field | increment | upsert_prospect
    value: INDOCTRINATING
    agent: engagement-agent
    reason: welcome_dm_sent
  - username: jdoe
    action: set_field
    field: welcome_dm_sent_at
    value: "2026-05-08T08:15:00Z"
    agent: engagement-agent
```

---

## DM Budget (9-tier priority)

| Priority | Type | Source |
|---|---|---|
| 1 | Welcome DMs | New members from today's scrape |
| 2 | Intake call reminders | welcome_dm_sent_at ≥ 48h ago, no call attended |
| 3 | Call-recap DMs | /call-notes triggered |
| 4 | Drip DMs | INDOCTRINATING members, drip_day N template |
| 5 | JAP coaching nudges | Newly stalled (stalled_since ≤ 3 days) |
| 6 | Re-engagement DMs | STALLED > re_engage_threshold_days |
| 7 | Warm lead follow-up | recruiting, follow_up_days elapsed |
| 8 | Connection DMs | member-referred prospects |
| 9 | Cold outreach | Net-new targets (cut first when near cap) |

**Hard cap**: `config.recruiting.daily_outreach_target` (default: 25).
**Same-day guard**: `vault/runs/<today>/dm-sent.txt` — one username per line.
Protected by `asyncio.Lock` in `dm_counter.py`. Always check before sending.
**Cross-day guard**: `last_dm_sent_date` in `members.md`.

---

## Critical Files — merger.py

`vault/merger.py::merge_scraped_into_db()` is the most important function.

```python
def merge_scraped_into_db(
    scraped: list[dict],       # from Skool Members tab scrape
    existing_db: list[dict],   # from members.md
    today: str,                # YYYY-MM-DD
    activity_feed: list[dict] | None = None,  # {username, last_post_date}
) -> tuple[list[dict], list[str], list[str]]:  # (merged, new_usernames, churned_usernames)
```

Rules:
- **Always updated from scrape**: display_name, profile_url, skool_join_date
- **Never overwritten by scrape**: stage, buckets, drip_day, DM history, stall markers, notes
- **First creation**: first_seen_date=today, stage=NEW_MEMBER (or ACTIVE if old member)
- **Churn detection**: members absent from scrape → set stage=CHURNED
- **Activity update**: if `activity_feed` has a newer date, update `last_activity_date`

**Test coverage**: `tests/test_member_merger.py` — run before touching merger.py.

---

## Browser Playbooks

Playbooks are Python functions in `browser/playbooks/`. YAML files are spec docs only.

| Playbook | File | Notes |
|---|---|---|
| login | login.py | First playbook — must work before any other |
| post-to-feed | post_to_feed.py | Morning + afternoon content posts |
| send-dm | send_dm.py | All DM types — welcome, drip, coaching, recruiting |
| scrape-activity | scrape_activity.py | Members + activity feed with pagination (Gap #19) |
| comment-on-post | comment_on_post.py | Does NOT count against DM cap |
| react-to-post | react_to_post.py | |
| pin-post | pin_post.py | |
| edit-resource | edit_resource.py | |
| edit-event | edit_event.py | |
| delete-post | delete_post.py | Feature-flagged: features.moderation |

---

## Unbreakable Constraints

1. **CAPTCHA → PendingAction always.** Never bypass, never retry CAPTCHA.
2. **DM cap is hard.** Stop sending when `dm-sent.txt` count >= `daily_outreach_target`.
3. **One DM per member per day.** `dm-sent.txt` check BEFORE every send. No exceptions.
4. **Skool credentials only in env vars.** `SKOOL_EMAIL`, `SKOOL_PASSWORD`. Never in code or config.
5. **Broken resource links → PendingAction only.** Never auto-edit classroom content.
6. **merger.py never overwrites tracking fields.** stage, buckets, drip_day, DM history are ours.
7. **Only eod_agent writes members.md.** All others write to bucket-updates.md staging.
8. **3 consecutive Skool auth failures → halt + Slack alert.** PendingAction: manual login required.
9. **Post verify step required.** After every feed post, verify it appeared. Never retry a verify failure.
10. **`/app/vault` must be a Railway persistent volume.** Never let members.md live in ephemeral container storage.

---

## Environment Variables

```bash
SKOOL_EMAIL=your@email.com
SKOOL_PASSWORD=your-password
ANTHROPIC_API_KEY=sk-ant-...
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
WEBHOOK_SECRET=your-secret          # authenticates /trigger and /call-notes
OPENAI_API_KEY=sk-...               # optional — fallback model
EXA_API_KEY=...                     # optional — features.exa_content_research
LOG_LEVEL=INFO                      # DEBUG | INFO | WARNING | ERROR
```

---

## API Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | /health | None | Liveness probe |
| POST | /trigger | X-Webhook-Secret | Fire any trigger manually |
| POST | /call-notes | X-Webhook-Secret | Write call notes + dispatch engagement |
| GET | /status | None | Per-agent run status + DM counter |

**`/trigger` body**: `{"trigger": "scrape", "payload": {}}`
**`/call-notes` body**: `{"text": "Call recap text..."}`

---

## Onboarding (Path B)

If a new operator clones this repo, they run through `onboarding.md` with Claude Code.
Claude reads this CLAUDE.md → understands the project → asks 12 questions → writes config.yaml.

After onboarding:
1. `python scripts/validate_config.py` — verify config is valid
2. `python scripts/test_browser.py` — verify Playwright login works
3. Set env vars in Railway dashboard
4. Add Railway volume at `/app/vault`
5. Push → deploy

---

## Skill Routing

When a user's request matches an available skill, invoke it first.

- Bugs, errors, "why is X broken" → investigate
- Ship, deploy, create PR → ship
- QA, test the service → qa
- Code review → review
