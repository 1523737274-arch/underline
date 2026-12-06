"""Locate and invoke official zhihu-cli via subprocess (no invented APIs).

Never print or log Access Secret / Token values.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

# Vendored official skill (docs + run.sh status). Binary is NOT bundled.
DEFAULT_SKILL_DIR = Path(__file__).resolve().parents[2] / "tools" / "zhihu-cli-skill"


class CliError(RuntimeError):
    def __init__(self, code: str, message: str, detail: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict:
        out = {"code": self.code, "message": self.message}
        if self.detail is not None:
            out["detail"] = self.detail
        return out


def _skill_dir() -> Path:
    env = os.environ.get("ZHIHU_SKILL_DIR")
    if env:
        return Path(env).expanduser().resolve()
    return DEFAULT_SKILL_DIR


def _windows_binaries() -> list[Path]:
    """Official Windows install path plus this project's 看山 CLI home."""
    out: list[Path] = []
    env_home = os.environ.get("ZHIHU_CLI_HOME")
    if env_home:
        out.append(Path(env_home).expanduser() / "current" / "zhihu-cli.exe")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "ZhihuCLI" / "current" / "zhihu-cli.exe")
    out.append(Path.home() / ".box-agent-kanshan" / "cli" / "zhihu" / "current" / "zhihu-cli.exe")
    return out


def _parse_status_text(text: str) -> dict | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text.splitlines()[-1] if text[:1] != "{" else text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def status() -> dict:
    """Side-effect-free CLI status. Prefer official skill scripts; fall back to the binary."""
    skill = _skill_dir()
    run_ps1 = skill / "scripts" / "run.ps1"
    run_sh = skill / "scripts" / "run.sh"

    def _failed(code: str, message: str, raw: str = "") -> dict:
        err = {"code": code, "message": message}
        if raw:
            err["raw_preview"] = _scrub(raw)[:400]
        return {"ok": False, "installed": False, "auth": {"configured": False}, "error": err}

    # Windows: official run.ps1. If the binary lives under a non-default home
    # (e.g. 看山工作台), set ZHIHU_CLI_HOME so the script can find it.
    if os.name == "nt" and run_ps1.is_file():
        env = os.environ.copy()
        if not env.get("ZHIHU_CLI_HOME"):
            for cand in _windows_binaries():
                if cand.is_file():
                    env["ZHIHU_CLI_HOME"] = str(cand.parent.parent)
                    break
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(run_ps1), "status"],
                capture_output=True,
                text=True,
            encoding='utf-8',
            errors='replace',
                timeout=60,
                check=False,
                env=env,
            )
            data = _parse_status_text(proc.stdout) or _parse_status_text(proc.stderr)
            if data:
                return data
        except (OSError, subprocess.TimeoutExpired) as exc:
            # Fall through to bash / binary probes
            _ps_error = str(exc)
        else:
            _ps_error = None
    else:
        _ps_error = None

    if run_sh.is_file() and shutil.which("bash"):
        try:
            proc = subprocess.run(
                ["bash", str(run_sh), "status"],
                capture_output=True,
                text=True,
            encoding='utf-8',
            errors='replace',
                timeout=60,
                check=False,
            )
            data = _parse_status_text(proc.stdout) or _parse_status_text(proc.stderr)
            if data:
                return data
        except (OSError, subprocess.TimeoutExpired):
            pass

    # Direct binary status (no skill script required)
    binary = None
    env_bin = os.environ.get("ZHIHU_CLI_BIN")
    if env_bin and Path(env_bin).expanduser().is_file():
        binary = str(Path(env_bin).expanduser())
    if not binary:
        for cand in _windows_binaries() if os.name == "nt" else []:
            if cand.is_file():
                binary = str(cand)
                break
    if binary:
        try:
            proc = subprocess.run(
                [binary, "status", "--skill-version", "0.8.0", "--min-cli-version", "0.7.0"],
                capture_output=True,
                text=True,
            encoding='utf-8',
            errors='replace',
                timeout=60,
                check=False,
            )
            data = _parse_status_text(proc.stdout) or _parse_status_text(proc.stderr)
            if data:
                return data
        except (OSError, subprocess.TimeoutExpired):
            pass
        # Last resort: auth status (never print secrets)
        try:
            proc = subprocess.run(
                [binary, "auth", "status"],
                capture_output=True,
                text=True,
            encoding='utf-8',
            errors='replace',
                timeout=60,
                check=False,
            )
            auth = _parse_status_text(proc.stdout) or {}
            configured = bool(auth.get("configured") or auth.get("stored") or auth.get("ok"))
            if "source" in auth and str(auth.get("source")).lower() not in {"none", "", "unconfigured", "missing"}:
                configured = True
            return {
                "ok": True,
                "installed": True,
                "auth": {"configured": configured},
                "cli": {"binary_path": binary},
            }
        except (OSError, subprocess.TimeoutExpired):
            pass

    msg = "未找到可用的 zhihu-cli status"
    if _ps_error:
        msg = _ps_error
    return _failed("status_failed", msg)


def resolve_binary() -> str | None:
    """Return absolute zhihu-cli path, or None if unavailable."""
    env_bin = os.environ.get("ZHIHU_CLI_BIN")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p.resolve())

    if os.name == "nt":
        for cand in _windows_binaries():
            if cand.is_file():
                return str(cand.resolve())

    st = status()
    for key in ("binary_path", "BinaryPath"):
        bp = st.get(key)
        if isinstance(bp, str) and bp and Path(bp).is_file():
            return bp
    # Nested shapes seen in some status payloads
    for nest in ("cli", "binary", "paths"):
        node = st.get(nest)
        if isinstance(node, dict):
            bp = node.get("path") or node.get("binary_path")
            if isinstance(bp, str) and bp and Path(bp).is_file():
                return bp

    # XDG default location used by official installer (Linux)
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    candidate = data_home / "zhihu-cli" / "current" / "zhihu-cli"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)

    which = shutil.which("zhihu-cli") or (shutil.which("zhihu-cli.exe") if os.name == "nt" else None)
    if which:
        return which
    return None


def cli_ready() -> tuple[bool, dict]:
    """Whether live hot/search can be attempted."""
    st = status()
    binary = resolve_binary()
    installed = bool(st.get("installed")) or bool(binary)
    auth = st.get("auth") if isinstance(st.get("auth"), dict) else {}
    configured = bool(auth.get("configured"))
    # Headless boxes may use process-level ZHIHU_ACCESS_SECRET without keychain.
    secret_env = bool(os.environ.get("ZHIHU_ACCESS_SECRET"))
    ready = bool(binary) and (configured or secret_env)
    info = {
        "installed": installed,
        "binary_path": binary,
        "auth_configured": configured,
        "secret_env_present": secret_env,
        "ready": ready,
        "status_ok": bool(st.get("ok")),
    }
    if not ready:
        if not binary:
            info["reason"] = "未安装或未找到 zhihu-cli 二进制"
        elif not (configured or secret_env):
            info["reason"] = "zhihu-cli 已安装但未配置 Access Secret"
        else:
            info["reason"] = "zhihu-cli 尚未就绪"
    return ready, info


def run_cli(args: list[str], *, timeout: int = 120) -> dict:
    """Run `<binary> ...` and parse JSON stdout. Never logs secrets."""
    binary = resolve_binary()
    if not binary:
        raise CliError("cli_missing", "未找到 zhihu-cli，无法调用开放接口")
    # Refuse to echo secret-bearing env into errors
    env = os.environ.copy()
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CliError("cli_timeout", f"zhihu-cli 超时：{' '.join(args[:3])}") from exc
    except OSError as exc:
        raise CliError("cli_os_error", f"无法启动 zhihu-cli：{exc}") from exc

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        # Scrub possible secret-looking tokens from stderr preview
        preview = _scrub(err or out)[:600]
        raise CliError(
            "cli_nonzero",
            f"zhihu-cli 失败（exit={proc.returncode}）：{' '.join(args[:4])}",
            detail={"preview": preview, "exit": proc.returncode},
        )
    if not out:
        raise CliError("cli_empty", f"zhihu-cli 无输出：{' '.join(args[:4])}")
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise CliError(
            "cli_bad_json",
            f"zhihu-cli 返回非 JSON：{' '.join(args[:4])}",
            detail={"preview": _scrub(out)[:400]},
        ) from exc


def _scrub(text: str) -> str:
    """Best-effort redaction so secrets never land in API error bodies."""
    import re

    t = text or ""
    t = re.sub(r"(?i)(access[_-]?secret|token|authorization)\s*[:=]\s*\S+", r"\1=[REDACTED]", t)
    t = re.sub(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]+=*", "Bearer [REDACTED]", t)
    return t


def hot(limit: int = 30) -> dict:
    return run_cli(["hot", "--limit", str(limit)], timeout=90)


def search_zhihu(query: str, count: int = 5) -> dict:
    return run_cli(["search", "zhihu", "--query", query, "--count", str(count)], timeout=90)


def search_global(query: str, count: int = 5) -> dict:
    return run_cli(["search", "global", "--query", query, "--count", str(count)], timeout=90)
