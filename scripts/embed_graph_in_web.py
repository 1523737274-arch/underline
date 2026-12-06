"""Refresh web/graph_data.js and the inline graph inside web/index.html."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "graph.json"
WEB = ROOT / "web"
JS = WEB / "graph_data.js"
HTML = WEB / "index.html"


def main() -> None:
    graph = json.loads(DATA.read_text(encoding="utf-8"))
    payload = "window.UNDERLINE_GRAPH = " + json.dumps(graph, ensure_ascii=False) + ";"
    JS.write_text(payload + "\n", encoding="utf-8")

    html = HTML.read_text(encoding="utf-8")
    # Replace first script block that assigns UNDERLINE_GRAPH
    new_html, n = re.subn(
        r"<script>\s*window\.UNDERLINE_GRAPH = \{.*?\};?\s*</script>",
        "<script>\n" + payload + "\n</script>",
        html,
        count=1,
        flags=re.S,
    )
    if n != 1:
        raise SystemExit(f"failed to rewrite inline graph in index.html (replacements={n})")
    HTML.write_text(new_html, encoding="utf-8")
    print(f"embedded {len(graph.get('nodes', []))} nodes / {len(graph.get('edges', []))} edges into web/")


if __name__ == "__main__":
    main()
