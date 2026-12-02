"""Embed a selected report into the standalone HTML slide deck; no remote assets."""

import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "report", nargs="?", type=Path, default=ROOT / "results/reference.json"
    )
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    if report.get("status") != "completed" or not all(
        row["verified"] for row in report["rows"]
    ):
        raise ValueError("Only completed, verified reports may be embedded")
    payload = {
        key: report[key]
        for key in (
            "run_id",
            "created_at",
            "config",
            "environment",
            "summary",
            "schema_checks",
        )
    }
    encoded = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    deck = ROOT / "web/slides.html"
    content, count = re.subn(
        r'(<script id="benchmark-data" type="application/json">).*?(</script>)',
        lambda match: match[1] + encoded + match[2],
        deck.read_text(),
        count=1,
        flags=re.DOTALL,
    )
    if count != 1:
        raise ValueError("Missing slide data marker")
    deck.write_text(content)
    print(f"Embedded {report['run_id']} into {deck}")


if __name__ == "__main__":
    main()
