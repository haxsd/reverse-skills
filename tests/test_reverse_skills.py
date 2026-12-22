"""Offline regression tests for haxsd/reverse-skills scripts and contracts."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scripts"
CHECK_TOOLS_PATH = SCRIPTS / "check_tools.py"
REVIEW_CASE_PATH = ROOT / "skills" / "case-review" / "scripts" / "review_case.py"
PREFLIGHT_PATH = SCRIPTS / "preflight.py"
ROUTE_RULES_PATH = SCRIPTS / "route-rules.tsv"
FIXTURE_JS = ROOT / "tests" / "fixtures" / "sample-l1.js"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check_tools = load_module("rs_check_tools", CHECK_TOOLS_PATH)
review_case = load_module("rs_review_case", REVIEW_CASE_PATH)
preflight = load_module("rs_preflight", PREFLIGHT_PATH)


def find_bash() -> str | None:
    if os.name == "nt":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
        return None
    return shutil.which("bash")


def find_pwsh() -> str | None:
    return shutil.which("pwsh") or shutil.which("powershell")


def parse_kv(output: str) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


ROUTE_CASES = [
    ("analyze app.apk", "skills/android-apk/"),
    ("inspect AndroidManifest.xml permissions", "skills/android-apk/"),
    ("inspect PE manifest resource in app.exe", "skills/binary-reverse/"),
    ("flutter libapp.so snapshot hash", "skills/android-apk/"),
    ("hermes index.android.bundle bytecode", "skills/android-apk/"),
    ("electron app.asar inspect", "skills/js-reverse/"),
    ("deobfuscate webpack bundle.js", "skills/js-reverse/"),
    ("bytenode compiled module.jsc", "skills/js-reverse/"),
    ("pyinstaller packaged app.exe", "skills/triage/"),
    ("bun --compile single executable", "skills/triage/"),
    ("deno compile binary", "skills/triage/"),
    ("unknown wasm blob", "skills/triage/"),
    ("analyze ELF binary with ghidra", "skills/binary-reverse/"),
    ("dotnet assembly with ilspycmd", "skills/binary-reverse/"),
    ("NativeAOT PE analysis", "skills/binary-reverse/"),
    ("Go binary buildinfo check", "skills/binary-reverse/"),
    ("rust-audit-info on target", "skills/binary-reverse/"),
    ("what is this unknown blob", "skills/triage/"),
]


class MetadataAndPreflightTests(unittest.TestCase):
    def test_preflight_passes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = preflight.main()
        self.assertEqual(0, code)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual([], payload["missing"])

    def test_versions_and_registry_modules_aligned(self):
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        registry = json.loads((ROOT / "skills" / "registry.json").read_text(encoding="utf-8"))
        contracts = json.loads(
            (ROOT / "skills" / "core" / "phase-contracts.json").read_text(encoding="utf-8")
        )
        self.assertEqual(version, registry["version"])
        self.assertEqual(version, contracts["version"])
        for sid, meta in registry["skills"].items():
            skill_md = ROOT / "skills" / meta["path"] / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing SKILL.md for {sid}")
            self.assertIn(sid, contracts["modules"])

    def test_route_rules_use_posix_ere_subset(self):
        text = ROUTE_RULES_PATH.read_text(encoding="utf-8")
        self.assertNotIn("\r", text, "route-rules.tsv must stay LF-only")
        for idx, line in enumerate(text.splitlines(), 1):
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            self.assertEqual(3, len(parts), f"Line {idx} must have 3 tab-separated columns")
            regex = parts[2]
            self.assertNotIn(r"\b", regex, f"Line {idx} uses non-POSIX \\b")
            self.assertNotIn(r"\s", regex, f"Line {idx} uses non-POSIX \\s")
            self.assertNotIn("(?", regex, f"Line {idx} uses PCRE group syntax")


class RoutingTests(unittest.TestCase):
    def _run_bash_route(self, bash: str, hint: str) -> dict[str, str]:
        env = dict(os.environ, REVERSE_SKILL_ROOT=str(ROOT))
        res = subprocess.run(
            [bash, str(SCRIPTS / "master-route.sh"), "--hint", hint],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
        )
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        return parse_kv(res.stdout)

    def _run_pwsh_route(self, pwsh: str, hint: str) -> dict[str, str]:
        env = dict(os.environ, REVERSE_SKILL_ROOT=str(ROOT))
        res = subprocess.run(
            [pwsh, "-NoProfile", "-File", str(SCRIPTS / "master-route.ps1"), "-Hint", hint],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
        )
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        return parse_kv(res.stdout)

    def test_route_matrix_bash(self):
        bash = find_bash()
        if not bash:
            self.skipTest("bash not available")
        for hint, expected in ROUTE_CASES:
            with self.subTest(shell="bash", hint=hint):
                kv = self._run_bash_route(bash, hint)
                self.assertEqual(expected, kv.get("PRIMARY"))

    def test_route_matrix_pwsh(self):
        pwsh = find_pwsh()
        if not pwsh:
            self.skipTest("pwsh/powershell not available")
        for hint, expected in ROUTE_CASES:
            with self.subTest(shell="pwsh", hint=hint):
                kv = self._run_pwsh_route(pwsh, hint)
                self.assertEqual(expected, kv.get("PRIMARY"))


class CaseInitTests(unittest.TestCase):
    def _assert_case_init_behavior(self, runner):
        with tempfile.TemporaryDirectory(prefix="rs-case-init-") as raw:
            proj = Path(raw)
            sample = proj / "sample.js"
            sample.write_bytes(FIXTURE_JS.read_bytes())

            # 1) pending case blocks ACT
            kv_pending = runner("js bundle", "pending-case", proj, None, None, False)
            self.assertEqual("pending", kv_pending["auth.status"])
            self.assertEqual("false", kv_pending["ready_for_act"])
            scope_pending = (proj / "work" / "pending-case" / "scope.md").read_text(encoding="utf-8")
            self.assertIn("- activities: [static_inspect, report]", scope_pending)
            self.assertTrue((proj / "work" / "pending-case" / "questions.md").is_file())
            self.assertTrue((proj / "work" / "pending-case" / "timeline" / "timeline.md").is_file())

            # 2) offline-sample preset grants static scope
            kv_ok = runner("js bundle", "sample-case", proj, "offline-sample", sample, False)
            self.assertEqual("granted", kv_ok["auth.status"])
            self.assertEqual("true", kv_ok["ready_for_act"])
            scope_path = proj / "work" / "sample-case" / "scope.md"
            custom_marker = "CUSTOM_SCOPE_MARKER_KEEP"
            scope_path.write_text(
                scope_path.read_text(encoding="utf-8") + f"\n# {custom_marker}\n",
                encoding="utf-8",
            )
            timeline_path = proj / "work" / "sample-case" / "timeline" / "timeline.md"
            timeline_path.write_text(
                timeline_path.read_text(encoding="utf-8") + "- 2026-12-22T00:00:00Z | triage | init\n",
                encoding="utf-8",
            )

            # 3) rerun without overwrite preserves scope.md and timeline.md
            kv_keep = runner("js bundle", "sample-case", proj, None, None, False)
            self.assertEqual("true", kv_keep.get("SCOPE_PRESERVED"))
            self.assertEqual("granted", kv_keep["auth.status"])
            self.assertEqual("true", kv_keep["ready_for_act"])
            self.assertIn(custom_marker, scope_path.read_text(encoding="utf-8"))
            self.assertIn("2026-12-22T00:00:00Z", timeline_path.read_text(encoding="utf-8"))

            # 4) overwrite flag replaces scope.md while keeping timeline.md
            kv_over = runner("js bundle", "sample-case", proj, "ctf-public", None, True)
            self.assertNotIn("SCOPE_PRESERVED", kv_over)
            self.assertEqual("granted", kv_over["auth.status"])
            new_scope = scope_path.read_text(encoding="utf-8")
            self.assertNotIn(custom_marker, new_scope)
            self.assertIn("- basis: ctf_public", new_scope)
            self.assertIn("2026-12-22T00:00:00Z", timeline_path.read_text(encoding="utf-8"))

    def test_case_init_bash(self):
        bash = find_bash()
        if not bash:
            self.skipTest("bash not available")

        def run(hint, name, proj, preset, sample, overwrite):
            cmd = [bash, str(SCRIPTS / "case-init.sh"), "--hint", hint, "--case-name", name, "--project-root", str(proj)]
            if preset:
                cmd += ["--preset", preset]
            if sample:
                cmd += ["--sample", str(sample)]
            if overwrite:
                cmd.append("--overwrite-scope")
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            return parse_kv(res.stdout)

        self._assert_case_init_behavior(run)

    def test_case_init_pwsh(self):
        pwsh = find_pwsh()
        if not pwsh:
            self.skipTest("pwsh/powershell not available")

        def run(hint, name, proj, preset, sample, overwrite):
            cmd = [pwsh, "-NoProfile", "-File", str(SCRIPTS / "case-init.ps1"), "-Hint", hint, "-CaseName", name, "-ProjectRoot", str(proj)]
            if preset:
                cmd += ["-Preset", preset]
            if sample:
                cmd += ["-Sample", str(sample)]
            if overwrite:
                cmd.append("-OverwriteScope")
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            return parse_kv(res.stdout)

        self._assert_case_init_behavior(run)


class CheckToolsTests(unittest.TestCase):
    def _run_with_registry(self, registry: dict, *, skill: str = "demo", extra_args=()):
        with tempfile.TemporaryDirectory(prefix="rs-check-tools-") as raw:
            root = Path(raw)
            (root / "skills").mkdir()
            (root / "skills" / "registry.json").write_text(
                json.dumps(registry), encoding="utf-8"
            )
            out = io.StringIO()
            err = io.StringIO()
            with mock.patch.dict(os.environ, {"REVERSE_SKILL_ROOT": str(root)}):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = check_tools.main(["--skill", skill, *extra_args])
            return code, out.getvalue(), err.getvalue()

    def test_missing_required_tool_exits_one(self):
        reg = {
            "version": "0.3.0",
            "skills": {
                "demo": {
                    "prerequisites": [
                        {"tool": "definitely-missing-tool-xyz", "check": ["definitely-missing-tool-xyz", "--version"], "optional": False}
                    ]
                }
            },
        }
        code, out, _ = self._run_with_registry(reg)
        self.assertEqual(1, code)
        self.assertIn("STATUS=missing", out)
        self.assertIn("MISSING_REQUIRED=demo:definitely-missing-tool-xyz", out)
        self.assertIn("DEGRADED=true", out)

    def test_nonzero_exit_reported_as_broken(self):
        reg = {
            "version": "0.3.0",
            "skills": {
                "demo": {
                    "prerequisites": [
                        {"tool": "broken-tool", "check": ["broken-tool", "--version"], "optional": False}
                    ]
                }
            },
        }
        fake_proc = subprocess.CompletedProcess(["broken-tool", "--version"], 1, "", "boom")
        with mock.patch.object(check_tools.shutil, "which", return_value="/fake/broken-tool"):
            with mock.patch.object(check_tools.subprocess, "run", return_value=fake_proc):
                code, out, _ = self._run_with_registry(reg, extra_args=("--json",))
        self.assertEqual(1, code)
        payload = json.loads(out)
        self.assertEqual("broken", payload["skills"][0]["tools"][0]["status"])
        self.assertEqual("true", payload["degraded"])

    def test_which_only_does_not_execute_command(self):
        reg = {
            "version": "0.3.0",
            "skills": {
                "demo": {
                    "prerequisites": [
                        {"tool": "ghidra", "aliases": ["analyzeHeadless", "ghidra"], "check_mode": "which_only", "optional": True}
                    ]
                }
            },
        }
        with mock.patch.object(check_tools.shutil, "which", side_effect=lambda n: "/fake/analyzeHeadless" if n == "analyzeHeadless" else None):
            with mock.patch.object(check_tools.subprocess, "run") as run_mock:
                code, out, _ = self._run_with_registry(reg, extra_args=("--json",))
        self.assertEqual(0, code)
        run_mock.assert_not_called()
        payload = json.loads(out)
        self.assertEqual("ok", payload["skills"][0]["tools"][0]["status"])

    def test_optional_toolkit_map_fallback(self):
        with tempfile.TemporaryDirectory(prefix="rs-tm-") as raw:
            fake_bin = Path(raw) / "tool.exe"
            fake_bin.write_text("bin", encoding="utf-8")
            tm_root = Path(raw) / "tm"
            (tm_root / "bin").mkdir(parents=True)
            (tm_root / "bin" / "toolkit-map.mjs").write_text("// stub", encoding="utf-8")
            tm_resp = json.dumps({
                "ok": True,
                "found": True,
                "verification": "verified",
                "path": str(fake_bin),
                "version": "1.2.3",
            })
            fake_proc = subprocess.CompletedProcess([], 0, tm_resp, "")
            with mock.patch.dict(os.environ, {"TOOLKIT_MAP_ROOT": str(tm_root)}):
                with mock.patch.object(check_tools.shutil, "which", side_effect=lambda n: "/bin/node" if n == "node" else None):
                    with mock.patch.object(check_tools.subprocess, "run", return_value=fake_proc):
                        status, detail, source = check_tools.tool_present(
                            "mytool", ["mytool", "--version"], check_mode="which_only"
                        )
            self.assertEqual("ok", status)
            self.assertEqual("toolkit-map", source)
            self.assertIn("1.2.3", detail)


class ReviewCaseTests(unittest.TestCase):
    def _make_case(self, root: Path, *, status="granted", net="offline", assets=None, primary="skills/js-reverse/"):
        root.mkdir(parents=True, exist_ok=True)
        asset_lines = "\n".join(f"- {a}" for a in (assets or []))
        scope = (
            "# Case Scope\n\n"
            "## meta\n"
            f"- case_id: {root.name}\n"
            f"- primary_skill: {primary}\n"
            f"- project_root: {root.parent.parent}\n\n"
            "## auth\n"
            f"- status: {status}\n"
            "- basis: own_system\n\n"
            "## in_scope\n"
            "- assets:\n"
            + (asset_lines + "\n" if asset_lines else "")
            + "- activities: [static_inspect, report]\n\n"
            "## network_profile\n"
            f"- mode: {net}\n"
        )
        (root / "scope.md").write_text(scope, encoding="utf-8")

    def _run_review(self, args: list[str]):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = review_case.main(args)
        return code, json.loads(out.getvalue()), err.getvalue()

    def test_scope_section_parsing_and_invalid_network(self):
        with tempfile.TemporaryDirectory(prefix="rs-review-") as raw:
            case = Path(raw) / "work" / "bad"
            sample = Path(raw) / "a.js"
            sample.write_text("1", encoding="utf-8")
            self._make_case(case, status="pending", net="bogus", assets=[str(sample)])
            code, report, _ = self._run_review([str(case)])
            self.assertEqual(1, code)
            self.assertFalse(report["ok"])
            self.assertEqual("pending", report["auth.status"])
            self.assertEqual("bogus", report["network_profile.mode"])
            self.assertTrue(any("auth.status" in p for p in report["problems"]))
            self.assertTrue(any("network_profile.mode" in p for p in report["problems"]))

    def test_empty_assets_warns_and_fails_strict(self):
        with tempfile.TemporaryDirectory(prefix="rs-review-") as raw:
            case = Path(raw) / "work" / "empty-assets"
            self._make_case(case, assets=[])
            code, report, _ = self._run_review([str(case)])
            self.assertEqual(0, code)
            self.assertTrue(any("assets" in w for w in report.get("warnings", [])))
            code_s, report_s, _ = self._run_review([str(case), "--strict"])
            self.assertEqual(2, code_s)
            self.assertFalse(report_s["ok"])

    def test_verify_hashes_match_and_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="rs-review-") as raw:
            case = Path(raw) / "work" / "hash-case"
            sample = Path(raw) / "sample.js"
            sample.write_bytes(FIXTURE_JS.read_bytes())
            digest = hashlib.sha256(FIXTURE_JS.read_bytes()).hexdigest()
            self._make_case(case, assets=[str(sample)])
            (case / "triage").mkdir()
            (case / "triage" / "hashes.txt").write_text(f"{digest}  {sample}\n", encoding="utf-8")
            code, report, _ = self._run_review([str(case), "--verify-hashes", "--strict"])
            self.assertEqual(0, code)
            self.assertEqual(1, report["hashes"]["matched"])
            self.assertEqual([], report["hashes"]["mismatched"])

            sample.write_text("tampered", encoding="utf-8")
            code_bad, report_bad, _ = self._run_review([str(case), "--verify-hashes"])
            self.assertEqual(1, code_bad)
            self.assertFalse(report_bad["ok"])
            self.assertEqual(1, len(report_bad["hashes"]["mismatched"]))

    def test_end_to_end_js_fixture_strict_contracts(self):
        with tempfile.TemporaryDirectory(prefix="rs-e2e-") as raw:
            case = Path(raw) / "work" / "js-e2e"
            sample = Path(raw) / "sample-l1.js"
            sample.write_bytes(FIXTURE_JS.read_bytes())
            digest = hashlib.sha256(FIXTURE_JS.read_bytes()).hexdigest()
            self._make_case(case, assets=[str(sample)], primary="skills/js-reverse/")
            (case / "js" / "step0").mkdir(parents=True)
            (case / "js" / "step5").mkdir(parents=True)
            (case / "js" / "step0" / "tier.md").write_text("observed: L1 string array `_0xabc`\n", encoding="utf-8")
            (case / "js" / "step5" / "report.md").write_text(
                f"observed: sha256: {digest}\ninferred: buildPayload concatenates sign and nonce\n",
                encoding="utf-8",
            )
            (case / "questions.md").write_text(
                "# Questions\n\n## Q1: How is payload assembled?\n- status: answered\n- answer: observed: buildPayload\n",
                encoding="utf-8",
            )
            code, report, _ = self._run_review([str(case), "--strict", "--verify-hashes", "--check-contracts"])
            self.assertEqual(0, code, report)
            self.assertTrue(report["ok"])
            self.assertEqual([], report["contracts"]["missing"])
            self.assertEqual(1, report["hashes"]["matched"])

            # Removing evidence label fails --strict
            (case / "js" / "step5" / "report.md").write_text("Unlabeled claim only\n", encoding="utf-8")
            code_lbl, report_lbl, _ = self._run_review([str(case), "--strict"])
            self.assertEqual(2, code_lbl)
            self.assertTrue(any("evidence labels" in p for p in report_lbl["problems"]))

            # Missing required output fails --check-contracts
            (case / "js" / "step0" / "tier.md").unlink()
            code_c, report_c, _ = self._run_review([str(case), "--check-contracts"])
            self.assertEqual(1, code_c)
            self.assertIn("js/step0/tier.md", report_c["contracts"]["missing"])


if __name__ == "__main__":
    unittest.main()
