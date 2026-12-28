"""Reusable Antigravity Dynamic Workflow (/run-workflow) for Alchemux dependency maintenance.

Invoked by the local Antigravity `/automation` (`alchemux-weekly-dep-watch`) or
manually via:
    /run-workflow Run scripts/ai_dep_triage_workflow.py

Optional `Args`:
    shadow_mode (bool): Default True. When True, opens PRs without enabling
        `gh pr merge --auto --squash` (human merges first 2-4 canary PRs).
    cve_mode (bool): Default False. Bypasses the 1-day soak on Tier 0 security deps.
    tiers (list[str]): Optional subset of tiers to run.
"""

import json

SHADOW_MODE = bool(args.get("shadow_mode", True))
CVE_MODE = bool(args.get("cve_mode", False))
REPO_ROOT = WORKSPACES[0] if WORKSPACES else "/Users/bmurrtech/Code/alchemux"
VALID_TIERS = (
    "pass1_critical_security",
    "pass2_core_cli_media",
    "pass3_cloud_dev",
    "tier3_audiocpp",
)
REQUESTED_TIERS = args.get("tiers")
if REQUESTED_TIERS:
    unknown = [t for t in REQUESTED_TIERS if t not in VALID_TIERS]
    if unknown:
        raise ValueError(f"Unknown tier(s): {unknown}; valid: {VALID_TIERS}")
    SELECTED_TIERS = tuple(REQUESTED_TIERS)
else:
    SELECTED_TIERS = VALID_TIERS
UV_TIERS = tuple(t for t in SELECTED_TIERS if t != "tier3_audiocpp")
INCLUDE_AUDIOCPP = "tier3_audiocpp" in SELECTED_TIERS
TIER_CLI_FLAGS = " ".join(f"--tier {t}" for t in UV_TIERS)

RISK_SCHEMA = {
    "type": "object",
    "properties": {
        "package": {"type": "string"},
        "old_version": {"type": "string"},
        "new_version": {"type": "string"},
        "risk": {"type": "string", "enum": ["low", "medium", "breaking"]},
        "summary": {"type": "string"},
        "affected_files": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "package",
        "old_version",
        "new_version",
        "risk",
        "summary",
        "affected_files",
    ],
}

DISCOVER_SCHEMA = {
    "type": "object",
    "properties": {
        "uv_deltas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tier": {"type": "string"},
                    "package": {"type": "string"},
                    "old_version": {"type": "string"},
                    "new_version": {"type": "string"},
                },
                "required": ["tier", "package", "old_version", "new_version"],
            },
        },
        "audiocpp_candidate": {"type": "string"},
        "audiocpp_current": {"type": "string"},
    },
    "required": ["uv_deltas", "audiocpp_candidate", "audiocpp_current"],
}

phase("Discover")
discover = await agent(
    f"""In {REPO_ROOT}:
1. Ensure clean working tree on main (`git fetch origin main`).
2. {'Run a dry-run check of `python3 scripts/tiered_dep_upgrade.py ' + TIER_CLI_FLAGS + ' --apply-cooldowns' + (' --cve-mode' if CVE_MODE else '') + ' --json-out /tmp/alchemux-dep-discover.json` (restoring `uv.lock` after inspecting deltas) to list bumped packages per selected tier.' if UV_TIERS else 'Skip uv.lock discovery (no Python tiers selected); return empty uv_deltas.'}
3. {'Check `0xShug0/audio.cpp` latest stable SemVer release (`^v(?:0|[1-9][0-9]*)\\.(?:0|[1-9][0-9]*)\\.(?:0|[1-9][0-9]*)$`, `prerelease: false`, `draft: false`, published >=7 days ago) via `gh api repos/0xShug0/audio.cpp/releases` and compare with `AUDIOCPP_RELEASE` in `backend/app/core/runtime_manager.py`.' if INCLUDE_AUDIOCPP else 'Skip audio.cpp discovery (tier3_audiocpp not selected); return empty strings for audiocpp fields.'}
Return JSON matching the schema. Do not push or open PRs yet.""",
    schema=DISCOVER_SCHEMA,
    role="Discover updates",
    model="flash",
)
log("Discovered uv deltas:", len(discover["uv_deltas"]))
log(
    "audio.cpp:",
    discover["audiocpp_current"],
    "->",
    discover["audiocpp_candidate"] or "(up-to-date)",
)

phase("Changelog & Impact Analysis")
items = [d for d in discover["uv_deltas"] if d["tier"] in UV_TIERS]
if (
    INCLUDE_AUDIOCPP
    and discover["audiocpp_candidate"]
    and discover["audiocpp_candidate"] != discover["audiocpp_current"]
):
    items.append(
        {
            "tier": "tier3_audiocpp",
            "package": "0xShug0/audio.cpp",
            "old_version": discover["audiocpp_current"],
            "new_version": discover["audiocpp_candidate"],
        }
    )

reviews = []
if items:

    async def analyze_all(scope):
        res = await parallel(
            items,
            lambda item: agent(
                f"""Analyze dependency update for Alchemux ({REPO_ROOT}):
- Package: {item['package']} ({item['old_version']} -> {item['new_version']})
- Tier: {item['tier']}

Steps:
1. Fetch release notes via `gh api` (for GitHub repos like `0xShug0/audio.cpp` or `yt-dlp/yt-dlp`) or PyPI JSON (`https://pypi.org/pypi/{item['package']}/json`).
2. Grep `backend/app/` for usage/imports of `{item['package']}`.
3. Classify risk (`low`, `medium`, or `breaking`) with a concise 1-2 sentence summary and affected files.
Return JSON matching the schema.""",
                schema=RISK_SCHEMA,
                role=f"Analyze {item['package']}",
                model="flash",
            ),
        )
        log("Analysis tokens:", tokens_used(scope)["total_tokens"])
        return res

    reviews = await with_budget(
        analyze_all, max_tokens=250_000, max_agents=12, max_seconds=300
    )

for r in reviews:
    log(f"[{r['risk'].upper()}] {r['package']}: {r['old_version']} -> {r['new_version']} — {r['summary']}")

phase("Verify & Open Per-Tier PRs")
if not reviews:
    log("All tiers and audio.cpp are up-to-date. No PRs needed.")
else:
    summary_json = json.dumps(reviews, indent=2)
    outcome = await agent(
        f"""Execute per-tier verification and PR creation in {REPO_ROOT} using these analyzed updates:
{summary_json}

Rules:
- Create ONE branch and PR per tier that has changes (`chore/deps-<tier>` or `chore/audiocpp-<tag>`), branched from `origin/main`.
- For Python tiers: run `python3 scripts/tiered_dep_upgrade.py --tier <tier> --apply-cooldowns{' --cve-mode' if CVE_MODE else ''}`.
- If `yt-dlp` or `yt-dlp-ejs` changed, run `ALCHEMUX_LIVE=1 uv run --group dev python -m pytest backend/app/tests/test_live_media_probe.py -q` (retry once after 30s on failure; fail-closed -> label `needs-human`, do not auto-merge).
- For `tier3_audiocpp`: run `python3 scripts/generate_audiocpp_manifest.py <tag> --verify-urls`, update `backend/app/core/runtime_manager.py`, download the macOS arm64 binary to `/tmp`, run `backend/app/tests -q`, and if `local_tests/` exists run `ALCHEMUX_AUDIOCPP_BIN=<candidate> uv run --group dev python -m pytest local_tests -q` (otherwise record `local_tests/` as skipped in the PR body's PASS/FAIL rubric table).
- If a PR modifies any file outside `uv.lock`, run `coderabbit review --agent` locally before pushing and address actionable findings.
- Open each PR with `gh pr create --base main` including the risk table and verification results.
- Shadow mode is {'ON (do NOT call gh pr merge --auto)' if SHADOW_MODE else 'OFF (enable gh pr merge --auto --squash only when all local gates pass and PR is not labeled needs-human)'}.
Return a concise summary of opened PR URLs and statuses.""",
        schema={"type": "string"},
        role="Verify and open PRs",
    )
    log(outcome)
