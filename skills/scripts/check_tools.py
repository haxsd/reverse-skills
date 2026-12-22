#!/usr/bin/env python3
"""Check registry.json prerequisites. Honest degrade — never silent."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def resolve_root() -> Path:
    raw = os.environ.get("REVERSE_SKILL_ROOT", "").strip()
    if raw:
        candidate = Path(raw).expanduser().resolve()
        if candidate.is_dir() and (candidate / "skills" / "registry.json").is_file():
            return candidate
        print(f"ERROR: REVERSE_SKILL_ROOT is set but invalid: {candidate}", file=sys.stderr)
        raise SystemExit(2)
    here = Path(__file__).resolve().parent
    candidate = here.parents[1]
    if (candidate / "skills" / "registry.json").is_file():
        return candidate
    print("ERROR: cannot resolve skill root; set REVERSE_SKILL_ROOT", file=sys.stderr)
    raise SystemExit(2)


def find_via_toolkit_map(tool: str) -> tuple[str, str] | None:
    """Optional read-only lookup via toolkit-map when PATH lookup misses.

    Never required and never mutates the map. Returns (path, version) only when
    toolkit-map confirms ok=true, found=true, verification=='verified', and the
    reported path exists locally.
    """
    cmd: list[str] | None = None
    tm_root = os.environ.get("TOOLKIT_MAP_ROOT", "").strip()
    if tm_root:
        entry = Path(tm_root).expanduser() / "bin" / "toolkit-map.mjs"
        node = shutil.which("node")
        if entry.is_file() and node:
            cmd = [node, str(entry), "find", tool, "--compact", "--json"]
    if cmd is None:
        tm_bin = shutil.which("toolkit-map")
        if tm_bin:
            cmd = [tm_bin, "find", tool, "--compact", "--json"]
    if cmd is None:
        return None
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if p.returncode != 0 or not p.stdout.strip():
            return None
        payload = json.loads(p.stdout)
    except Exception:
        return None
    if (
        payload.get("ok") is True
        and payload.get("found") is True
        and payload.get("verification") == "verified"
    ):
        found_path = payload.get("path")
        if isinstance(found_path, str) and found_path and Path(found_path).exists():
            version = str(payload.get("version") or "verified")
            return found_path, version[:120]
    return None


def tool_present(
    tool: str,
    check_argv: list[str],
    *,
    aliases: list[str] | None = None,
    check_mode: str = "version",
) -> tuple[str, str, str]:
    """Probe a prerequisite tool.

    Returns (status, detail, source) where status is one of:
    'ok', 'missing', or 'broken'. source is 'path', 'toolkit-map', or ''.
    """
    candidates = list(aliases) if aliases else [tool]
    if check_argv and check_argv[0] not in candidates:
        candidates.append(check_argv[0])

    resolved: str | None = None
    resolved_name = ""
    for name in candidates:
        hit = shutil.which(name)
        if not hit:
            continue
        # On Windows, skip the Microsoft Store python/python3 alias stub if broken.
        if (
            os.name == "nt"
            and "\\windowsapps\\" in hit.lower()
            and name.lower() in ("python3", "python")
        ):
            try:
                probe = subprocess.run([hit, "-c", "import sys"], capture_output=True, timeout=4)
                if probe.returncode != 0:
                    continue
            except Exception:
                continue
        resolved = hit
        resolved_name = name
        break

    source = "path"
    if resolved is None:
        tm_hit = find_via_toolkit_map(tool)
        if tm_hit is None:
            return "missing", "", ""
        resolved, tm_ver = tm_hit
        source = "toolkit-map"
        if check_mode == "which_only":
            return "ok", f"{resolved} ({tm_ver})", source

    if check_mode == "which_only":
        return "ok", resolved, source

    if check_argv and (resolved_name == check_argv[0] or source == "toolkit-map"):
        cmd = [resolved, *check_argv[1:]]
    else:
        cmd = [resolved, "--version"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired:
        return "broken", "timeout", source
    except OSError as exc:
        return "broken", str(exc)[:120], source

    out = (p.stdout or p.stderr or "").strip().splitlines()
    first = out[0][:120] if out else ""
    if p.returncode != 0:
        detail = f"exit={p.returncode}" + (f": {first}" if first else "")
        return "broken", detail[:120], source
    return "ok", (first or "present"), source


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check reverse-skills registry tool prerequisites")
    ap.add_argument("--skill", default="all", help="skill id or 'all'")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON output")
    args = ap.parse_args(argv)

    root = resolve_root()
    reg_path = root / "skills" / "registry.json"
    if not reg_path.is_file():
        print(f"ERROR: registry missing: {reg_path}", file=sys.stderr)
        return 2

    data = json.loads(reg_path.read_text(encoding="utf-8"))
    skills = data.get("skills") or {}
    skill_filter = args.skill
    if skill_filter != "all":
        if skill_filter not in skills:
            print(f"ERROR: unknown skill id: {skill_filter}", file=sys.stderr)
            print(f"KNOWN={','.join(sorted(skills))}", file=sys.stderr)
            return 2
        skills = {skill_filter: skills[skill_filter]}

    results: list[dict] = []
    missing_required: list[str] = []
    any_missing_optional = False

    for sid, meta in skills.items():
        prereqs = meta.get("prerequisites") or []
        skill_items: list[dict] = []
        for item in prereqs:
            tool = item.get("tool") or "?"
            optional = bool(item.get("optional"))
            check = list(item.get("check") or [tool, "--version"])
            aliases = list(item.get("aliases") or []) or None
            check_mode = str(item.get("check_mode") or "version")
            status, detail, source = tool_present(
                tool, check, aliases=aliases, check_mode=check_mode
            )
            ok = status == "ok"
            skill_items.append(
                {
                    "tool": tool,
                    "status": status,
                    "required": not optional,
                    "source": source,
                    "detail": detail,
                }
            )
            if not ok and not optional:
                missing_required.append(f"{sid}:{tool}")
            if not ok and optional:
                any_missing_optional = True
        results.append({"skill": sid, "tools": skill_items})

    # Optional REA backend (MASTER-ROUTING «可选执行后端»): never a dependency, never affects exit code.
    rea_hits = [f"{name}={shutil.which(name)}" for name in ("rea", "rea-agents") if shutil.which(name)]
    degraded = "true" if missing_required else ("optional-only" if any_missing_optional else "false")

    if args.json:
        payload = {
            "root": str(root),
            "skill_filter": skill_filter,
            "skills": results,
            "missing_required": missing_required,
            "degraded": degraded,
            "rea_detected": rea_hits,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"ROOT={root}")
        print(f"SKILL_FILTER={skill_filter}")
        for entry in results:
            sid = entry["skill"]
            print(f"SKILL={sid}")
            if not entry["tools"]:
                print("NOTE=no prerequisites listed in registry")
                continue
            for item in entry["tools"]:
                req = "true" if item["required"] else "false"
                line = f"TOOL={item['tool']} STATUS={item['status']} REQUIRED={req} SKILL={sid}"
                if item["source"]:
                    line += f" SOURCE={item['source']}"
                if item["detail"]:
                    line += f" DETAIL={item['detail']}"
                print(line)
                if item["status"] != "ok" and not item["required"]:
                    print(f"DEGRADE_OPTIONAL={sid}:{item['tool']}")
        if rea_hits:
            print(f"NOTE=optional REA detected ({', '.join(rea_hits)}); may be used as optional execution backend, not required")
        for m in missing_required:
            print(f"MISSING_REQUIRED={m}")
        print(f"DEGRADED={degraded}")

    if missing_required:
        print(
            "HINT=Install missing required tools or continue with documented static-only degrade; "
            "do not invent tool output.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
