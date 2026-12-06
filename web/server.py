#!/usr/bin/env python3
"""Local helper for 暗线：静态页 + 今日热榜 API。

- 竞赛快照 graph_data.js / 原始 snapshot 只读，永不覆盖。
- 今日产物只写 data/today/ 与 assets/graph_data_today.js（UNDERLINE_GRAPH_TODAY）。
- 默认不自动拉热榜；仅 POST /api/today/refresh 显式触发。
- 活拉需 zhihu-cli 就绪；本机自测可用 UNDERLINE_TODAY_SOURCE=fixture。
- 不打印 Access Secret / Token。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
TODAY_DIR = ROOT / "data" / "today"
TODAY_JS = ROOT / "assets" / "graph_data_today.js"
TODAY_JSON = TODAY_DIR / "graph.json"
TODAY_META = TODAY_DIR / "run_meta.json"
FIXTURE = TODAY_DIR / "fixtures" / "hot_snapshot_fixture.json"

def _scripts_dir() -> Path:
    """Support box layout (暗线/underline-web) and laptop layout (暗线/underline/web)."""
    candidates = [
        ROOT.parent / "underline" / "scripts",
        ROOT.parent / "scripts",
    ]
    for d in candidates:
        if (d / "today_pipeline.py").is_file():
            return d
    return candidates[0]

SCRIPTS_DIR = _scripts_dir()
PIPELINE = SCRIPTS_DIR / "today_pipeline.py"
CLI_RUNNER_DIR = SCRIPTS_DIR

_refresh_lock = threading.Lock()
_refresh_state = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "last_error": None,
}


def _add_scripts_path() -> None:
    p = str(CLI_RUNNER_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


def load_today_graph():
    if TODAY_JSON.is_file():
        try:
            data = json.loads(TODAY_JSON.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("nodes"), list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    if TODAY_JS.is_file():
        text = TODAY_JS.read_text(encoding="utf-8")
        marker = "window.UNDERLINE_GRAPH_TODAY"
        if marker in text and "=" in text:
            try:
                payload = text.split("=", 1)[1].strip()
                if payload.endswith(";"):
                    payload = payload[:-1].strip()
                data = json.loads(payload)
                if isinstance(data, dict) and isinstance(data.get("nodes"), list):
                    return data
            except (json.JSONDecodeError, IndexError):
                pass
    return None


def load_run_meta() -> dict | None:
    if not TODAY_META.is_file():
        return None
    try:
        data = json.loads(TODAY_META.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def resolve_refresh_mode() -> dict:
    """Decide how refresh would run right now (no side effects)."""
    _add_scripts_path()
    import cli_runner  # local scripts

    env_source = (os.environ.get("UNDERLINE_TODAY_SOURCE") or "").strip().lower()
    allow_live = (os.environ.get("UNDERLINE_TODAY_ALLOW_LIVE") or "").strip() in {"1", "true", "yes"}
    ready, cli_info = cli_runner.cli_ready()

    if env_source == "fixture":
        return {
            "mode": "fixture",
            "can_refresh": FIXTURE.is_file(),
            "message": "当前为夹具模式（UNDERLINE_TODAY_SOURCE=fixture），不会调用热榜接口。",
            "cli": cli_info,
            "fixture_present": FIXTURE.is_file(),
        }
    if env_source == "live":
        return {
            "mode": "live",
            "can_refresh": ready,
            "message": (
                "当前为活拉模式。"
                if ready
                else ("无法活拉：" + (cli_info.get("reason") or "zhihu-cli 未就绪"))
            ),
            "cli": cli_info,
            "fixture_present": FIXTURE.is_file(),
        }

    # auto
    if allow_live and ready:
        return {
            "mode": "live",
            "can_refresh": True,
            "message": "可以拉取今日热榜（zhihu-cli 已就绪）。",
            "cli": cli_info,
            "fixture_present": FIXTURE.is_file(),
        }
    if ready and not allow_live:
        return {
            "mode": "live_blocked",
            "can_refresh": False,
            "message": (
                "检测到 zhihu-cli，但尚未打开活拉开关（UNDERLINE_TODAY_ALLOW_LIVE=1）。"
                "避免误耗额度；确认后请设置该环境变量再获取。"
            ),
            "cli": cli_info,
            "fixture_present": FIXTURE.is_file(),
        }
    if FIXTURE.is_file() and (os.environ.get("UNDERLINE_TODAY_FALLBACK_FIXTURE") or "").strip() in {
        "1",
        "true",
        "yes",
    }:
        return {
            "mode": "fixture",
            "can_refresh": True,
            "message": "cli 未就绪；已允许夹具回退（UNDERLINE_TODAY_FALLBACK_FIXTURE=1）。",
            "cli": cli_info,
            "fixture_present": True,
        }
    return {
        "mode": "unavailable",
        "can_refresh": False,
        "message": (
            (cli_info.get("reason") or "zhihu-cli 未就绪")
            + "。请安装并配置 zhihu-cli，或在确认后设置 UNDERLINE_TODAY_SOURCE=fixture 做本地夹具自测。"
        ),
        "cli": cli_info,
        "fixture_present": FIXTURE.is_file(),
    }


def status_payload() -> dict:
    graph = load_today_graph()
    meta = load_run_meta() or {}
    mode = resolve_refresh_mode()
    available = graph is not None
    source_mode = None
    if graph and isinstance(graph.get("source_mode"), str):
        source_mode = graph["source_mode"]
    elif meta.get("source"):
        source_mode = meta.get("source")

    honest = {
        "available": available,
        "can_refresh": bool(mode.get("can_refresh")) and not _refresh_state["running"],
        "refresh_running": bool(_refresh_state["running"]),
        "refresh_mode": mode.get("mode"),
        "refresh_message": mode.get("message"),
        "fetched_at": (meta.get("generated_at") or (graph or {}).get("generated_at")),
        "snapshot_at": (graph or {}).get("snapshot_at") if graph else None,
        "source_mode": source_mode,
        "cli": mode.get("cli"),
        "helper": "local_server",
        "static_host_note": "AI Works 等静态托管无法在此活拉今日热榜，请用本地 python3 server.py。",
    }
    if not available:
        honest["message"] = "尚无今日数据。点击「获取今日热榜」才会拉取/分析；不会动本次快照。"
        honest["message"] += " " + (mode.get("message") or "")
        return honest

    label = "夹具演示数据" if source_mode == "fixture" else "今日热榜"
    honest["message"] = f"已有{label}（{honest.get('snapshot_at') or '时间未知'}）。"
    if source_mode == "fixture":
        honest["message"] += " 这不是实时热榜。"
    honest["graph"] = graph
    return honest


def run_refresh() -> dict:
    if not PIPELINE.is_file():
        return {
            "ok": False,
            "error": "pipeline_missing",
            "message": f"找不到今日管线脚本：{PIPELINE}",
        }
    mode = resolve_refresh_mode()
    if not mode.get("can_refresh"):
        return {
            "ok": False,
            "error": "cannot_refresh",
            "message": mode.get("message") or "当前不能获取今日热榜",
            "refresh_mode": mode.get("mode"),
            "cli": mode.get("cli"),
        }

    source = "fixture" if mode.get("mode") == "fixture" else "live"
    env = os.environ.copy()
    env["UNDERLINE_TODAY_SOURCE"] = source
    # Search off unless explicitly enabled — protect quota
    if source != "live":
        env.pop("UNDERLINE_TODAY_SEARCH", None)

    cmd = [
        sys.executable,
        str(PIPELINE),
        "--source",
        source,
        "--out-dir",
        str(TODAY_DIR),
        "--today-js",
        str(TODAY_JS),
        "--fixture",
        str(FIXTURE),
    ]
    if source == "live" and (os.environ.get("UNDERLINE_TODAY_SEARCH") or "").strip() in {
        "1",
        "true",
        "yes",
    }:
        cmd.append("--enable-search")

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=300,
            check=False,
            env=env,
            cwd=str(ROOT),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "message": "今日管线超时，未写入不完整结果（若有半成品请检查 data/today/）。"}
    except OSError as exc:
        return {"ok": False, "error": "spawn_failed", "message": f"无法启动管线：{exc}"}

    if proc.returncode != 0:
        err_preview = (proc.stderr or proc.stdout or "").strip()[:800]
        # Try parse JSON error from pipeline
        parsed = None
        for stream in (proc.stderr, proc.stdout):
            if not stream:
                continue
            try:
                parsed = json.loads(stream.strip().splitlines()[-1])
                break
            except (json.JSONDecodeError, IndexError):
                continue
        message = "今日获取失败"
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            message = parsed["error"].get("message") or message
        elif err_preview:
            message = err_preview
        return {
            "ok": False,
            "error": "pipeline_failed",
            "message": message,
            "refresh_mode": source,
        }

    graph = load_today_graph()
    if graph is None:
        return {
            "ok": False,
            "error": "no_graph_after_run",
            "message": "管线结束但未找到今日图（data/today/graph.json）。本次快照未改动。",
        }
    meta = load_run_meta() or {}
    return {
        "ok": True,
        "message": (
            "已用本地夹具生成今日图（非实时热榜）。"
            if source == "fixture"
            else "已拉取并分析今日热榜。"
        ),
        "source": source,
        "graph": graph,
        "meta": {
            "snapshot_at": meta.get("snapshot_at") or graph.get("snapshot_at"),
            "generated_at": meta.get("generated_at") or graph.get("generated_at"),
            "node_count": graph.get("node_count"),
            "edge_count": graph.get("edge_count"),
            "search_meta": meta.get("search_meta"),
        },
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def _send_json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/today/status":
            self._send_json(200, status_payload())
            return
        if path == "/api/today/graph":
            graph = load_today_graph()
            if graph is None:
                self._send_json(
                    404,
                    {
                        "available": False,
                        "error": "not_found",
                        "message": "尚无今日图。请先获取今日热榜。",
                    },
                )
            else:
                self._send_json(200, graph)
            return
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/today/refresh":
            # Read and discard body if any
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)

            if not _refresh_lock.acquire(blocking=False):
                self._send_json(
                    409,
                    {
                        "ok": False,
                        "error": "refresh_in_progress",
                        "message": "已有获取任务在进行，请稍候。",
                    },
                )
                return
            _refresh_state["running"] = True
            _refresh_state["started_at"] = time.time()
            _refresh_state["last_error"] = None
            try:
                result = run_refresh()
                _refresh_state["finished_at"] = time.time()
                if not result.get("ok"):
                    _refresh_state["last_error"] = result.get("message")
                    code = 503 if result.get("error") in {"cannot_refresh", "cli_not_ready"} else 500
                    if result.get("error") == "cannot_refresh":
                        code = 503
                    self._send_json(code, result)
                else:
                    self._send_json(200, result)
            finally:
                _refresh_state["running"] = False
                _refresh_lock.release()
            return
        self._send_json(404, {"error": "not_found", "message": f"未知接口 {path}"})


def main() -> None:
    parser = argparse.ArgumentParser(description="暗线 local helper (static + today API)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    TODAY_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT / "assets").mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    mode = resolve_refresh_mode()
    print(f"Serving {ROOT} at http://{args.host}:{args.port}/")
    print("APIs: GET /api/today/status | GET /api/today/graph | POST /api/today/refresh")
    print(f"Refresh mode now: {mode.get('mode')} | can_refresh={mode.get('can_refresh')}")
    print("Contest graph_data.js is read-only for this helper.")
    print("Tip: 浏览器打开上述地址，不要用 file://；活拉需 UNDERLINE_TODAY_ALLOW_LIVE=1 且 zhihu-cli 就绪。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
