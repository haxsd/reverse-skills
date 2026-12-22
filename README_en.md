# reverse-skills

**Lean reverse-engineering agent skills**: auth/scope gate + routing + triage + Android/APK + JS + native binary depth.

[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![version](https://img.shields.io/badge/version-0.3.0-informational)](VERSION)

Maintained independently alongside [toolkit-map](https://github.com/haxsd/toolkit-map). The `reverse-skill` entry inside [agent-skills](https://github.com/haxsd/agent-skills) is only a thin router pointing here.

## Ecosystem layout

```text
agent-skills (skills/reverse-skill/)  ──thin entry & preflight──▶  reverse-skills (auth gate / routing / playbooks)
                                                                           │
                                                              optional read-only lookup (TOOLKIT_MAP_ROOT or PATH)
                                                                           ▼
                                                                toolkit-map (verified absolute tool paths)
```

## Install

```bash
git clone https://github.com/haxsd/reverse-skills.git "$HOME/tools/reverse-skills"
export REVERSE_SKILL_ROOT="$HOME/tools/reverse-skills"
```

```powershell
git clone https://github.com/haxsd/reverse-skills.git "$env:USERPROFILE\tools\reverse-skills"
$env:REVERSE_SKILL_ROOT = "$env:USERPROFILE\tools\reverse-skills"
```

## Hot path

1. Read `RULES.md` / `RULES_zh.md` (hard authorization gate).
2. Route: `skills/MASTER-ROUTING.md` or `skills/scripts/master-route.{sh,ps1}` (outputs `ROOT=`, `PRIMARY=`).
3. Init case: `skills/scripts/case-init.{sh,ps1}` (`auth.status=granted` or `--preset offline-sample`). Preserves existing `scope.md` unless `--overwrite-scope` / `-OverwriteScope` is passed, and scaffolds `questions.md` and `timeline/timeline.md`.
4. Check tools: `skills/scripts/check-tools.{sh,ps1} --skill <id>` (reads `skills/registry.json`, optionally falls back to `toolkit-map`, exits `1` when required tools are missing or broken).
5. Open PRIMARY: `skills/triage/` · `skills/android-apk/` · `skills/js-reverse/` · `skills/binary-reverse/`.
6. Review case: `python3 skills/case-review/scripts/review_case.py work/<case> --strict --verify-hashes --check-contracts`.

If a complete source tree for the software is already available, read the source first instead of starting with reverse-engineering tools. Broad investigations start with `work/<case>/questions.md` and finish with each entry marked `answered`, `partially-answered`, or `unresolved`.

## Modules

| id | Purpose |
|---|---|
| `triage` | General file/binary triage decision tree; locates the real application layer in packaged runtimes (PyInstaller, Bun/Deno compile, WASM) |
| `android-apk` | APK/XAPK/JAR/AAR fingerprint → decompile → API/call-flow; static fingerprint next steps for Flutter (`libapp.so`) and Hermes bytecode |
| `js-reverse` | JS obfuscation tiers, static/AST, dynamic hook boundary, signing/param chains; desktop Electron/ASAR (check fuses first) and bytenode `.jsc` |
| `binary-reverse` | ELF/PE/Mach-O depth (surface → tool choice → disasm/decompile with honest degrade); Go, Rust `.dep-v0`, NativeAOT vs managed `.NET` (`ilspycmd`) |

Out of scope: pentest payload dictionaries, EDR/AV bypass, protocol/CTF/firmware specialty packs.

If [REA](https://github.com/morluto/rea) (`npx rea-agents`) is already installed locally, it may be used as an optional execution backend for the current route; it is neither required nor vendored.

## Verification

```bash
python3 skills/scripts/preflight.py
python3 -m unittest discover -s tests -v
```

## License

MIT (this repo). Adapted Apache-2.0 and MIT upstream credits are listed in `NOTICE` and `ATTRIBUTION.md`.
