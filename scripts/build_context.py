#!/usr/bin/env python3
"""
scripts/build_context.py — Build the Skool group context index.

Ported from SuperAgent's scripts/build_skool_context.py.
Reads vault/data, vault/skills, vault/runs (last 3 days) and writes
a structured context index to vault/projects/<slug>/.

Usage:
    python scripts/build_context.py
    python scripts/build_context.py ai-integrators  # explicit slug override
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def main() -> int:
    # Allow slug override from command line (for testing with different configs)
    slug_override = sys.argv[1] if len(sys.argv) > 1 else None

    try:
        from skool_manager.config import load_config
        config = load_config("config.yaml")
    except Exception as e:
        print(f"ERROR: failed to load config — {e}")
        return 1

    slug = slug_override or config.group.slug
    project_dir = Path("vault") / "projects" / f"skool-{slug}"
    project_dir.mkdir(parents=True, exist_ok=True)

    print(f"Building context index for: {config.group.name} ({slug})\n")

    sections: list[str] = []

    # --- 1. Group identity ---
    sections.append(f"""# Skool Group Context — {config.group.name}
# Generated: {date.today().isoformat()}
# Slug: {slug}

## Group
- Name: {config.group.name}
- URL: {config.group.skool_url}
- Timezone: {config.schedule.timezone}
- Operator: {config.operator.name} (brand: {config.operator.brand_name})
""")

    # --- 2. Content voice ---
    sections.append(f"""## Content Voice
Tone: {config.content.tone}

{config.content.post_voice.strip() if config.content.post_voice else "(no post_voice configured)"}

Topics:
{chr(10).join(f"  - {t}" for t in (config.post_topics if hasattr(config, "post_topics") else config.content.post_topics))}
""")

    # --- 3. Recent run summaries (last 3 days) ---
    run_sections: list[str] = []
    for i in range(3):
        run_date = (date.today() - timedelta(days=i)).isoformat()
        run_dir = Path("vault") / "runs" / run_date
        if run_dir.exists():
            for agent_file in sorted(run_dir.glob("*.md")):
                if agent_file.name == "bucket-updates.md":
                    continue
                try:
                    text = agent_file.read_text()[:500]  # first 500 chars only
                    run_sections.append(f"### {run_date} / {agent_file.stem}\n{text}\n")
                except Exception:
                    pass

    if run_sections:
        sections.append("## Recent Runs (last 3 days)\n\n" + "\n".join(run_sections))
    else:
        sections.append("## Recent Runs\n\n(no run data found — first deploy?)\n")

    # --- 4. Skills index ---
    skills_dir = Path("vault") / "skills"
    skill_files = list(skills_dir.rglob("*.md")) if skills_dir.exists() else []
    skill_lines = [f"  - {f.relative_to(skills_dir)}" for f in sorted(skill_files)]
    sections.append(f"""## Skills
{chr(10).join(skill_lines) if skill_lines else "  (none)"}
""")

    # --- 5. Members summary ---
    try:
        from skool_manager.vault.reader import load_members_db
        members = load_members_db(config.vault.member_log_path)
        from skool_manager.models import MemberStage
        stage_counts: dict[str, int] = {}
        for m in members:
            s = m.stage if isinstance(m.stage, str) else str(m.stage)
            stage_counts[s] = stage_counts.get(s, 0) + 1
        stage_lines = "\n".join(f"  - {s}: {c}" for s, c in sorted(stage_counts.items()))
        sections.append(f"""## Members DB
Total: {len(members)}
{stage_lines if stage_lines else "  (empty)"}
""")
    except Exception as e:
        sections.append(f"## Members DB\n\n(failed to load: {e})\n")

    # Write index
    output_path = project_dir / "context.md"
    output_path.write_text("\n".join(sections))
    print(f"  ✓ Context index written: {output_path}")

    # Write a brief summary file for quick reads
    summary_path = project_dir / "summary.md"
    summary_path.write_text(
        f"Group: {config.group.name}\n"
        f"URL: {config.group.skool_url}\n"
        f"Operator: {config.operator.name} ({config.operator.brand_name})\n"
        f"Generated: {date.today().isoformat()}\n"
    )
    print(f"  ✓ Summary written: {summary_path}\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
