"""Environment check: run before using the tool (locally or in Docker).

  python env_check.py            # offline checks
  python env_check.py --ping     # also makes a tiny real API call to validate the key

Exit code 0 = ready, 1 = something to fix. Never prints the API key.
"""
from __future__ import annotations

import argparse
import os
import platform
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool | None, detail: str) -> None:
    results.append(("OK  " if ok else "WARN" if ok is None else "FAIL", name, detail))


def pinned_requirements() -> dict[str, str]:
    reqs = {}
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        line = line.split("#")[0].strip()
        if line:
            pkg, _, ver = line.partition("==")
            reqs[pkg.strip()] = ver.strip()
    return reqs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ping", action="store_true", help="validate the API key with a minimal call")
    args = ap.parse_args()

    check("Python >= 3.10", sys.version_info >= (3, 10), platform.python_version())

    for pkg, want in pinned_requirements().items():
        try:
            have = metadata.version(pkg)
            check(f"package {pkg}", have == want, f"installed {have}, pinned {want}")
        except metadata.PackageNotFoundError:
            check(f"package {pkg}", False, f"not installed (pinned {want})")

    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        check("ANTHROPIC_API_KEY", None, "not set → only --dry-run / --precheck-only will work")
    else:
        check("ANTHROPIC_API_KEY", key.startswith("sk-ant-"), f"set (length {len(key)}, value hidden)")
    check("ANTHROPIC_MODEL", True, os.environ.get("ANTHROPIC_MODEL", "default claude-sonnet-4-5"))
    gi = ROOT / ".gitignore"
    if gi.exists():
        check(".env git-ignored", ".env" in gi.read_text().split(), "yes" if ".env" in gi.read_text().split() else "ADD .env TO .gitignore")
    if (ROOT / ".env").exists() and Path("/.dockerenv").exists():
        check(".env not baked in image", False, ".env found inside the container — check .dockerignore")

    mode = os.environ.get("EMAIL_MODE", "outbox")
    if mode == "smtp":
        smtp_ok = all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"))
        check("EMAIL_MODE", smtp_ok, "smtp (REAL emails to ABS!)" + ("" if smtp_ok else " — SMTP_* vars missing"))
    else:
        check("EMAIL_MODE", mode == "outbox", f"{mode} → ABS requests saved as .eml, nothing is sent")
    for rel in ("config/abs_contacts.yaml", "config/lark.yaml", "config/checklist_mandatory.yaml", "config/resources.yaml", "config/ateco_whitelist.yaml", "prompts/onboarding_prompt.md", "prompts/dealer_types.yaml"):
        check(f"file {rel}", (ROOT / rel).exists(), "present" if (ROOT / rel).exists() else "missing")

    try:
        from onboarding.precheck import load_whitelist, run_precheck
        wl = load_whitelist(ROOT / "config/ateco_whitelist.yaml")
        check("whitelist parse", True, f"{len(wl['codes'])} codes, version {wl['version']}, policy {wl['policy']}")
        if "PLACEHOLDER" in str(wl.get("version")):
            check("whitelist is official", None, "PLACEHOLDER list — replace before real use")
        r = run_precheck(ROOT / "data/fake_visure/visura_fake_idoneo.pdf", ROOT / "config/ateco_whitelist.yaml")
        check("precheck smoke test", r.status.value == "IDONEO", f"sample visura → {r.status.value}")
    except Exception as e:  # noqa: BLE001
        check("precheck smoke test", False, f"{type(e).__name__}: {e}")

    if args.ping and key:
        try:
            import anthropic
            msg = anthropic.Anthropic().messages.create(
                model=os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5"),
                max_tokens=5, messages=[{"role": "user", "content": "Rispondi solo: ok"}])
            check("API ping", True, f"model {msg.model} answered")
        except Exception as e:  # noqa: BLE001
            check("API ping", False, type(e).__name__)

    print("NIU dealer onboarding · environment check\n")
    for status, name, detail in results:
        print(f"[{status}] {name:<32} {detail}")
    failed = any(s == "FAIL" for s, _, _ in results)
    print("\nRESULT:", "NOT READY" if failed else "READY")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
