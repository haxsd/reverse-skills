#!/usr/bin/env python3
"""Read-only case reviewer for haxsd/reverse-skills v0.3.0."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


FINAL_STATUSES = ("answered", "partially-answered", "unresolved")
VALID_NETWORK_MODES = ("offline", "lab_only", "authorized_target_only")
REPORT_PATHS = (
    "triage/triage.md",
    "android/step6/report.md",
    "js/step5/report.md",
    "binary/step5/report.md",
)
EVIDENCE_LABEL_RE = re.compile(r"\b(?:observed|inferred|proposed|web):", re.I)
SHA256SUM_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
PS_HASH_RE = re.compile(r"^\s*SHA256\s+([0-9a-fA-F]{64})\s+(.+?)\s*$", re.I)
INLINE_SHA256_RE = re.compile(r"(?:^|[\s*-])sha256\s*:\s*`?([0-9a-fA-F]{64})`?", re.I)


def parse_scope_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.*\S)\s*$", line)
        if m:
            current = m.group(1).strip().lower()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    return sections


def _extract_field(lines: list[str], key: str) -> str:
    pat = re.compile(rf"^\s*[-*]?\s*{re.escape(key)}\s*:\s*(.*)$", re.I)
    for line in lines:
        m = pat.match(line)
        if m:
            return m.group(1).strip()
    return ""


def _extract_assets(lines: list[str]) -> list[str]:
    assets: list[str] = []
    collecting = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        m_key = re.match(r"^[-*]?\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", stripped)
        is_windows_path = bool(re.match(r"^(?:[-*]\s+)?[A-Za-z]:[\\/]", stripped))
        if m_key and not (collecting and is_windows_path):
            k = m_key.group(1).lower()
            val = m_key.group(2).strip()
            if k == "assets":
                collecting = True
                if val:
                    if val.startswith("[") and val.endswith("]"):
                        inner = val[1:-1].strip()
                        if inner:
                            for part in inner.split(","):
                                item = part.strip().strip("'\"")
                                if item:
                                    assets.append(item)
                        collecting = False
                    else:
                        assets.append(val.strip("'\""))
            else:
                collecting = False
            continue
        if collecting and re.match(r"^[-*]\s+", stripped):
            item = re.sub(r"^[-*]\s+", "", stripped).strip().strip("'\"")
            if item:
                assets.append(item)
    return assets


def parse_scope(text: str) -> dict:
    sections = parse_scope_sections(text)
    meta = sections.get("meta", [])
    auth = sections.get("auth", [])
    in_scope = sections.get("in_scope", [])
    net = sections.get("network_profile", [])
    return {
        "auth_status": _extract_field(auth, "status").lower() or "unknown",
        "network_mode": _extract_field(net, "mode").lower(),
        "assets": _extract_assets(in_scope),
        "primary_skill": _extract_field(meta, "primary_skill"),
        "project_root": _extract_field(meta, "project_root"),
    }


def review_questions(root: Path) -> dict | None:
    """Check work/<case>/questions.md entries carry a final status.

    Entries are "## ..." headings (HTML comments, e.g. the case-init example, are ignored).
    Returns None when the file is absent; otherwise a summary with warnings.
    """
    path = root / "questions.md"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    entries: list[tuple[str, str]] = []
    title = None
    body: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^##\s+(.*\S)\s*$", line)
        if m:
            if title is not None:
                entries.append((title, "\n".join(body)))
            title, body = m.group(1), []
        elif title is not None:
            body.append(line)
    if title is not None:
        entries.append((title, "\n".join(body)))

    summary: dict = {"entries": len(entries), "counts": {}, "warnings": []}
    for title, body_text in entries:
        m = re.search(r"^\s*[-*]?\s*status:\s*([A-Za-z_-]+)", body_text, flags=re.M | re.I)
        status = m.group(1).lower() if m else ""
        key = status or "missing"
        summary["counts"][key] = summary["counts"].get(key, 0) + 1
        if not status:
            summary["warnings"].append(
                f"questions.md: '{title}' has no status (need one of {'/'.join(FINAL_STATUSES)})"
            )
        elif status == "unanswered":
            summary["warnings"].append(
                f"questions.md: '{title}' is still unanswered (not finished)"
            )
        elif status not in FINAL_STATUSES:
            summary["warnings"].append(
                f"questions.md: '{title}' has unknown status '{status}' (need one of {'/'.join(FINAL_STATUSES)})"
            )
    return summary


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_hash_target(
    raw_target: str, root: Path, project_root: Path | None, assets: list[str]
) -> Path | None:
    candidate = Path(raw_target.strip().strip("'\"`"))
    if candidate.is_absolute():
        return candidate
    for base in (root, project_root):
        if base is not None:
            p = base / candidate
            if p.exists():
                return p
    by_name = [Path(a) for a in assets if Path(a).name == candidate.name]
    if len(by_name) == 1:
        return by_name[0]
    return root / candidate


def verify_case_hashes(root: Path, scope_info: dict) -> dict:
    assets = scope_info.get("assets") or []
    proj_raw = scope_info.get("project_root") or ""
    project_root = Path(proj_raw) if proj_raw else None
    sources = [root / "triage" / "hashes.txt", root / "hashes.txt", root / "scope.md"]
    sources.extend(root / rel for rel in REPORT_PATHS)

    records: list[tuple[Path, str]] = []
    seen: set[tuple[str, str]] = set()

    for src in sources:
        if not src.is_file():
            continue
        text = src.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            m = PS_HASH_RE.match(line) or SHA256SUM_RE.match(line)
            if m:
                digest = m.group(1).lower()
                raw_target = m.group(2).strip()
                if raw_target.startswith("#"):
                    continue
                target = _resolve_hash_target(raw_target, root, project_root, assets)
                if target is None:
                    continue
                key = (str(target), digest)
                if key not in seen:
                    seen.add(key)
                    records.append((target, digest))
                continue
            if len(assets) == 1:
                m_inline = INLINE_SHA256_RE.search(line)
                if m_inline:
                    digest = m_inline.group(1).lower()
                    target = _resolve_hash_target(assets[0], root, project_root, assets)
                    if target is not None:
                        key = (str(target), digest)
                        if key not in seen:
                            seen.add(key)
                            records.append((target, digest))

    matched = 0
    mismatched: list[dict] = []
    missing_files: list[str] = []
    for target, expected in records:
        if not target.is_file():
            missing_files.append(str(target))
            continue
        actual = sha256_file(target)
        if actual == expected:
            matched += 1
        else:
            mismatched.append({"path": str(target), "expected": expected, "actual": actual})

    return {
        "checked": len(records),
        "matched": matched,
        "mismatched": mismatched,
        "missing_files": missing_files,
    }


def _load_phase_contracts() -> dict:
    contracts_path = Path(__file__).resolve().parents[2] / "core" / "phase-contracts.json"
    if not contracts_path.is_file():
        return {}
    try:
        return json.loads(contracts_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _normalize_contract_output(item: str) -> str | None:
    rel = item.strip().replace("\\", "/")
    if rel.startswith("work/<case>/"):
        rel = rel[len("work/<case>/"):]
    if "/" not in rel and "." not in rel:
        return None
    return rel


def check_phase_contracts(root: Path, primary_skill: str) -> dict | None:
    data = _load_phase_contracts()
    modules = data.get("modules") or {}
    mod_id = primary_skill.strip().replace("\\", "/").strip("/")
    if mod_id.startswith("skills/"):
        mod_id = mod_id[len("skills/"):]
    if not mod_id or mod_id not in modules:
        return None
    entry = modules[mod_id]
    required: list[str] = []
    for raw in entry.get("required_outputs") or []:
        rel = _normalize_contract_output(raw)
        if rel and rel not in required:
            required.append(rel)
    for phase in entry.get("phases") or []:
        for raw in phase.get("required_outputs") or []:
            rel = _normalize_contract_output(raw)
            if rel and rel not in required:
                required.append(rel)
    present = [r for r in required if (root / r).is_file()]
    missing = [r for r in required if r not in present]
    return {"module": mod_id, "present": present, "missing": missing}


def check_report_evidence_labels(root: Path) -> list[str]:
    warnings: list[str] = []
    for rel in REPORT_PATHS:
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if not EVIDENCE_LABEL_RE.search(text):
            warnings.append(
                f"{rel}: contains no evidence labels (expected observed:/inferred:/proposed:/web:)"
            )
    return warnings


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Review a reverse-skills case directory")
    p.add_argument("case_root", help="path to work/<case>")
    p.add_argument("--verify-hashes", action="store_true", help="verify recorded SHA-256 hashes against local files")
    p.add_argument("--check-contracts", action="store_true", help="fail if required phase-contracts outputs are missing")
    p.add_argument("--strict", action="store_true")
    args = p.parse_args(argv)

    root = Path(args.case_root)
    report: dict = {"ok": True, "case": str(root), "problems": []}
    if not root.is_dir():
        report["ok"] = False
        report["problems"].append("case root missing")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2

    scope_info: dict = {
        "auth_status": "unknown",
        "network_mode": "",
        "assets": [],
        "primary_skill": "",
        "project_root": "",
    }
    scope = root / "scope.md"
    if not scope.is_file():
        report["ok"] = False
        report["problems"].append("scope.md missing")
    else:
        scope_info = parse_scope(scope.read_text(encoding="utf-8", errors="replace"))
        status = scope_info["auth_status"]
        net_mode = scope_info["network_mode"]
        report["auth.status"] = status
        report["network_profile.mode"] = net_mode or "missing"
        if status != "granted":
            report["ok"] = False
            report["problems"].append("auth.status is not granted")
        if net_mode not in VALID_NETWORK_MODES:
            report["ok"] = False
            report["problems"].append(
                f"network_profile.mode is invalid or missing: '{net_mode or 'missing'}'"
            )
        if status == "granted" and not scope_info["assets"]:
            report.setdefault("warnings", []).append("scope.md: in_scope.assets is empty")
            if args.strict:
                report["ok"] = False
                report["problems"].append("scope.md: in_scope.assets is empty (--strict)")

    if args.verify_hashes:
        hashes = verify_case_hashes(root, scope_info)
        report["hashes"] = hashes
        if hashes["mismatched"]:
            report["ok"] = False
            report["problems"].append("SHA-256 mismatch detected (--verify-hashes)")
        if hashes["checked"] == 0:
            report.setdefault("warnings", []).append("no verifiable SHA-256 records found")
            if args.strict:
                report["ok"] = False
                report["problems"].append("no verifiable SHA-256 records found (--strict)")
        elif hashes["missing_files"]:
            report.setdefault("warnings", []).append(
                f"hash check skipped missing file(s): {', '.join(hashes['missing_files'])}"
            )

    if scope_info["primary_skill"]:
        contracts = check_phase_contracts(root, scope_info["primary_skill"])
        if contracts is not None:
            report["contracts"] = contracts
            if args.check_contracts and contracts["missing"]:
                report["ok"] = False
                report["problems"].append(
                    f"missing required contract outputs for {contracts['module']} (--check-contracts)"
                )

    label_warnings = check_report_evidence_labels(root)
    if label_warnings:
        report.setdefault("warnings", []).extend(label_warnings)
        if args.strict:
            report["ok"] = False
            report["problems"].append("report missing evidence labels (--strict)")

    questions = review_questions(root)
    if questions is not None:
        report["questions"] = {"entries": questions["entries"], "counts": questions["counts"]}
        if questions["warnings"]:
            report.setdefault("warnings", []).extend(questions["warnings"])
            if args.strict:
                report["ok"] = False
                report["problems"].append("questions.md has entries without a final status (--strict)")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    for w in report.get("warnings", []):
        print(f"WARNING: {w}", file=sys.stderr)
    if args.strict and not report["ok"]:
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
