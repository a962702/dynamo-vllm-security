"""Render the vulnerability summary table and splice it into README.md."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

START_MARKER = "<!-- scan-summary:start -->"
END_MARKER = "<!-- scan-summary:end -->"


def _format_counts(counts: dict | None) -> str:
    if not counts:
        return "-"
    return f"{counts['CRITICAL']}/{counts['HIGH']}/{counts['MEDIUM']}/{counts['LOW']}/{counts['UNKNOWN']}"


SOURCE_NOTICE = "Unofficial combination: import-tested only, not verified on GPU."


def is_source(entry: dict) -> bool:
    return entry.get("kind") == "source"


def render_summary_table(entries: list[dict]) -> str:
    header = (
        "| Dynamo | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |\n"
        "|---|---|---|---|---|---|"
    )
    rows = []
    for entry in (e for e in entries if not is_source(e)):
        patched = entry.get("patched_image") or "-"
        vllm = entry.get("vllm_version") or "-"
        rows.append(
            f"| {entry['version']} | {vllm} | "
            f"{_format_counts(entry.get('before'))} | {_format_counts(entry.get('after'))} | "
            f"{entry.get('status')} | {patched} |"
        )
    return "\n".join([header, *rows])


def render_source_table(entries: list[dict]) -> str:
    """Dynamo main builds against vLLM no release supports yet; "" when none."""
    sources = [e for e in entries if is_source(e)]
    if not sources:
        return ""
    rows = [
        f"| main@{(e.get('dynamo_commit') or '-')[:7]} | {e.get('vllm_version') or e.get('vllm_tag') or '-'} | "
        f"{_format_counts(e.get('before'))} | {_format_counts(e.get('after'))} | "
        f"{e.get('status')} | {e.get('patched_image') or '-'} |"
        for e in sources
    ]
    return "\n".join([
        "### Source builds (Dynamo main)",
        "",
        f"_{SOURCE_NOTICE}_",
        "",
        "| Dynamo commit | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |",
        "|---|---|---|---|---|---|",
        *rows,
    ])


def update_readme(readme_text: str, table_md: str, timestamp: str, dashboard_url: str) -> str:
    if START_MARKER not in readme_text or END_MARKER not in readme_text:
        raise ValueError("README is missing scan-summary markers")

    start_idx = readme_text.index(START_MARKER) + len(START_MARKER)
    end_idx = readme_text.index(END_MARKER)

    block = f"\n\n_Last scanned: {timestamp}_ · [Full dashboard]({dashboard_url})\n\n{table_md}\n\n"
    return readme_text[:start_idx] + block + readme_text[end_idx:]


def main() -> None:
    parser = argparse.ArgumentParser(description="Update README.md scan-summary block")
    parser.add_argument("--summary-path", type=Path, required=True)
    parser.add_argument("--readme-path", type=Path, required=True)
    parser.add_argument("--dashboard-url", required=True)
    parser.add_argument("--timestamp", required=True)
    args = parser.parse_args()

    entries = json.loads(args.summary_path.read_text())
    table = render_summary_table(entries)
    source_table = render_source_table(entries)
    if source_table:
        table = f"{table}\n\n{source_table}"
    readme_text = args.readme_path.read_text()
    updated = update_readme(readme_text, table, args.timestamp, args.dashboard_url)
    args.readme_path.write_text(updated)


if __name__ == "__main__":
    main()
