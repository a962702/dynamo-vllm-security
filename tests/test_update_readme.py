import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from update_readme import render_summary_table, update_readme


def test_render_summary_table_formats_counts_and_dash_for_missing():
    entries = [
        {
            "version": "v0.28.0", "variant": "gpu",
            "before": {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4, "UNKNOWN": 5, "total": 15},
            "after": {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNKNOWN": 0, "total": 0},
            "status": "ok",
            "patched_image": "ghcr.io/owner/vllm-security/gpu:v0.28.0-patched",
        },
        {
            "version": "v0.28.0", "variant": "cpu",
            "before": None, "after": None,
            "status": "job_failed", "patched_image": None,
        },
    ]

    table = render_summary_table(entries)

    assert "v0.28.0" in table
    assert "1/2/3/4/5" in table
    assert "0/0/0/0/0" in table
    assert "ghcr.io/owner/vllm-security/gpu:v0.28.0-patched" in table
    assert table.count("| -") >= 2  # cpu row's missing before/after render as "-"


def test_update_readme_replaces_between_markers_and_preserves_rest():
    readme = (
        "# My Project\n\n"
        "Intro text.\n\n"
        "<!-- scan-summary:start -->\nold content\n<!-- scan-summary:end -->\n\n"
        "Footer text.\n"
    )

    updated = update_readme(readme, table_md="| a | b |", timestamp="2026-08-30T00:00:00Z", dashboard_url="https://example.github.io/repo/")

    assert "Intro text." in updated
    assert "Footer text." in updated
    assert "old content" not in updated
    assert "| a | b |" in updated
    assert "2026-08-30T00:00:00Z" in updated
    assert "https://example.github.io/repo/" in updated


def test_update_readme_raises_when_markers_missing():
    readme = "# My Project\n\nNo markers here.\n"
    try:
        update_readme(readme, table_md="x", timestamp="t", dashboard_url="u")
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_render_summary_table_dynamo_columns():
    counts = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4, "UNKNOWN": 0, "total": 10}
    table = render_summary_table([
        {"version": "1.7.0", "variant": "gpu", "vllm_version": "0.33.0", "before": counts, "after": counts,
         "status": "ok", "patched_image": "ghcr.io/o/dynamo-vllm-security/vllm-runtime:1.7.0-20261128"},
        {"version": "1.6.2", "variant": "gpu", "vllm_version": None, "before": None, "after": None,
         "status": "job_failed", "patched_image": None},
    ])
    lines = table.splitlines()
    assert lines[0] == "| Dynamo | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |"
    assert lines[1] == "|---|---|---|---|---|---|"
    assert lines[2] == ("| 1.7.0 | 0.33.0 | 1/2/3/4/0 | 1/2/3/4/0 | ok | "
                        "ghcr.io/o/dynamo-vllm-security/vllm-runtime:1.7.0-20261128 |")
    assert lines[3] == "| 1.6.2 | - | - | - | job_failed | - |"


from update_readme import render_source_table

COUNTS = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4, "UNKNOWN": 0, "total": 10}
SOURCE = {"version": "main-vllm0.34.0", "variant": "source", "kind": "source",
          "dynamo_commit": "d48216c0e2349a25", "vllm_tag": "v0.34.0", "vllm_version": "0.34.0",
          "before": COUNTS, "after": COUNTS, "status": "ok",
          "patched_image": "ghcr.io/o/dynamo-vllm-security/vllm-runtime-main:vllm0.34.0-d48216c-20261129"}
OFFICIAL = {"version": "1.7.0", "variant": "gpu", "before": COUNTS, "after": COUNTS,
            "status": "ok", "patched_image": "ghcr.io/o/x:1.7.0-20261129"}


def test_source_rows_not_in_official_table():
    table = render_summary_table([OFFICIAL, SOURCE])
    assert "1.7.0" in table
    assert "main-vllm0.34.0" not in table and "vllm-runtime-main" not in table


def test_source_table_empty_without_builds():
    assert render_source_table([OFFICIAL]) == ""


def test_source_table_row():
    table = render_source_table([OFFICIAL, SOURCE, {**SOURCE, "version": "main-vllm-nightly",
                                                    "vllm_version": None, "vllm_tag": "nightly-abc",
                                                    "status": "job_failed", "patched_image": None,
                                                    "before": None, "after": None}])
    assert table.startswith("### Source builds (Dynamo main)")
    assert "Unofficial combination: import-tested only, not verified on GPU." in table
    assert "| main@d48216c | 0.34.0 | 1/2/3/4/0 | 1/2/3/4/0 | ok | ghcr.io/o/dynamo-vllm-security/vllm-runtime-main:vllm0.34.0-d48216c-20261129 |" in table
    assert "| main@d48216c | nightly-abc | - | - | job_failed | - |" in table
    assert "1.7.0" not in table
