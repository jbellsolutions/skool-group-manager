# Welcome DM — Brand Brief

This file guides how the engagement agent writes welcome DMs for new members.
Edit it to match your operator voice and group purpose.

## What a great welcome DM does

1. **Acknowledges the join** — they made a real decision, recognize it
2. **Sets expectations** — what the group is, how it works, what success looks like
3. **One clear next step** — invite to the intake call; don't overwhelm
4. **Sounds human** — not a template blast, not a sales pitch

## Voice guidance

Write like you're texting a motivated adult who just signed up for something real.
Short sentences. Direct. No fluff. Start with their first name.

**Avoid:**
- "I'm so excited you joined!" energy
- Long paragraphs
- More than one call to action
- Emoji overload

## Template (operator-customizable)

```
{{first_name}},

Welcome to [GROUP NAME] — glad you're here.

Quick orientation: this community is built for [ONE SENTENCE ON WHO IT'S FOR AND WHAT THEY'RE WORKING TOWARD]. The people in here are actively doing the work, not just talking about it.

Best first move: join the daily call. We do them [CALL TIME]. It's 30 minutes, live Q&A, and it's where most of the real breakthroughs happen.

Reply here if you have questions before then.

[OPERATOR NAME]
```

## Variables available in code

- `{{name}}` — member's display name
- `{{first_name}}` — first word of display name

## Notes for the LLM

- Length: 100–150 words
- Tone: direct, warm, action-oriented
- Sign with `config.operator.brand_name`
- Reference `config.engagement.intake_call_time` for the call schedule
- Do NOT mention pricing, refunds, or external products
