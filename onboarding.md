# Skool Group Manager — Path B Onboarding

This file guides Claude Code through generating a custom `config.yaml` for a new operator.
Read it top to bottom. Ask the questions in order. After all 12, write the config.

---

## How to Use This File

Claude Code: read CLAUDE.md first (project map), then work through the 6 blocks below.
Ask each question, wait for the answer, then move to the next.
After all 12 answers, write `config.yaml` in the project root, run `python scripts/validate_config.py`, and fix any gaps.

---

## Block 1 — Group Identity (Questions 1–2)

**Question 1 — Group basics**
> What is your Skool group called, and what's the URL?
> (Example: "AI Integrators" at https://www.skool.com/ai-integrators)

What to extract: `group.name`, `group.slug` (the URL path slug), `group.skool_url`, `group.timezone`.
If they don't give a timezone, ask: "What timezone are your members in? (e.g. America/New_York)"

**Question 2 — What the group does**
> In 2-3 sentences, what does your group help members accomplish?
> What's the transformation — where do they start, where do they end up?

What to extract: this shapes `content.post_topics` and `jap.kpi_fields`.
Identify 3-5 measurable milestones (e.g. "interviews booked", "revenue closed", "sessions attended").
These become `jap.kpi_fields`.

---

## Block 2 — Operator Identity (Questions 3–4)

**Question 3 — You**
> What's your name, and what name or brand do you post under in the group?
> (Example: "I'm Justin Bell, I post as Xander")

What to extract: `operator.name`, `operator.brand_name`.

**Question 4 — Your voice**
> Describe how you write when you're at your best in the group.
> Pick 3 words that describe your tone. Share an example message if you have one.

What to extract: `content.tone` (3-word phrase), `content.post_voice` (2-3 sentence instruction
block for the LLM). If they share an example, use it to calibrate the voice instructions.

---

## Block 3 — Content (Question 5)

**Question 5 — What you post about**
> What are the main things you post in the group?
> List 4-6 topics you come back to again and again.

What to extract: `content.post_topics` list.
Also ask: "Do you want to pull in AI news or industry articles for content inspiration?
(This uses the Exa search API — optional)"
This sets `features.exa_content_research: true/false`.

---

## Block 4 — Recruiting & Engagement (Questions 6–8)

**Question 6 — DM volume**
> How many outreach DMs are you comfortable sending per day, total across all types?
> (Welcome DMs, follow-ups, coaching nudges, recruiting outreach — all combined)
> Most groups use 15-25. Higher is more aggressive.

What to extract: `recruiting.daily_outreach_target`.

**Question 7 — New member journey**
> When someone joins, what happens in the first week?
> Do you send them a welcome DM? Invite them to a call?
> How many days does your onboarding/indoctrination sequence last?

What to extract:
- `engagement.drip_sequence_days` (how many drip days)
- `engagement.follow_up_hours` (hours after welcome DM to send intake call reminder)
- `engagement.intake_call_time` and `engagement.intake_call_platform`

**Question 8 — Stall detection**
> How many days of silence before you consider a member stuck?
> (Default: 2 days for active groups, 3-5 days for slower communities)

What to extract: `jap.stall_threshold_days`, `jap.re_engage_threshold_days` (usually 7x stall threshold).

---

## Block 5 — Calls (Question 9)

**Question 9 — Live calls**
> Do you run live calls in your group? What type, and when?
> (Example: "Daily coaching call at 10 AM EST on Zoom" or "Weekly group call Fridays at 2 PM")

What to extract: populate `calls` section. Each call gets a label and platform.
If no calls: set `calls: {}`.

---

## Block 6 — Operations (Questions 10–12)

**Question 10 — Schedule**
> Do you want this to run 7 days a week or Monday–Friday only?

What to extract: `schedule.weekdays_only: true/false`.
Note: resources_check always runs Monday morning regardless.

**Question 11 — Slack**
> Do you have a Slack workspace for ops alerts?
> If yes: what channel should EOD reports go to?
> Preferred report format: detailed checklist, short summary, or table?

What to extract: `operator.slack_channel`, `notifications.eod_format` ("xander-checklist" | "summary" | "table").
If no Slack: `operator.slack_webhook_url: ""` — alerts will log only.

**Question 12 — Resources to monitor**
> Do you have any important links in your group classroom (videos, PDFs, Zoom links)?
> List the ones that should be checked weekly for broken links.
> Format: label + URL. (You can add more later in config.yaml)

What to extract: `resources.links` list.

---

## After the 12 Questions

1. Write `config.yaml` using the answers above. Reference `examples/ai-integrators/config.yaml`
   for the full schema.

2. Run validation:
   ```bash
   python scripts/validate_config.py
   ```
   Fix any errors before proceeding.

3. Generate the welcome DM template:
   - Path: `vault/skills/active/skool-group-manager/welcome-dm.md`
   - Use the operator's voice (Question 4) and group transformation (Question 2)
   - Keep it under 150 words. Warm, direct, one clear next step.

4. Create the drip sequence directory and at least Day 1 template:
   - Path: `vault/skills/active/skool-group-manager/drip/day-1.md`
   - One template per day, up to `drip_sequence_days` days

5. Set environment variables (remind the operator):
   ```
   SKOOL_EMAIL=
   SKOOL_PASSWORD=
   ANTHROPIC_API_KEY=
   SLACK_WEBHOOK_URL=
   WEBHOOK_SECRET=
   ```

6. Test browser login:
   ```bash
   python scripts/test_browser.py
   ```

7. Deploy:
   ```bash
   railway up
   ```
   Or push to GitHub and let Railway auto-deploy.

8. Remind the operator to add the Railway volume at `/app/vault` in the Railway dashboard.
   **This is critical** — without the volume, all member tracking is wiped on every redeploy.
