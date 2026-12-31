#!/usr/bin/env python3
"""
Integrated IaC Deprecation Scanner

Runs, against a target Terraform repository:
1. Lifecycle checks   - detected versions judged against live sources
                        (endoflife.date, Terraform Registry, GitHub Releases)
2. terraform validate - provider-reported deprecations (pinned and latest azurerm)
3. Pluto              - deprecated / removed Kubernetes APIs
4. azurerm CHANGELOG  - resource types affected between pinned and latest azurerm
5. Hygiene rules      - static security / hygiene patterns

Outputs (written to the output directory, default: target repo root):
  iac-deprecation-report.json   combined machine-readable report (input for the AI summary)
  iac-deprecation-report.html   in-depth human-readable report
  deprecation-report.json       raw azurerm CHANGELOG analysis

Usage:
  python run_full_scan.py <target_repo> [--tfvars path] [--tfvars-label name] [--ref branch]
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scanner import config
from scanner.core import DeprecationScanner
from scanner.html_report import SEVERITIES, generate_html, generate_job_summary
from scanner.inventory import build_inventory, effective_kubernetes_version
from scanner.lifecycle import run_lifecycle_checks
from scanner.live_sources import LiveSources
from scanner.report_generator import ReportGenerator
from scanner.tool_checks import pluto_checks, run_pluto, run_terraform_validate, terraform_validate_checks


def banner(title: str) -> None:
    print("\n" + "-" * 70 + f"\n  {title}\n" + "-" * 70)


def run_manifest_scanner(repo_root: str) -> Optional[Dict[str, Any]]:
    """Run the azurerm CHANGELOG scanner (generate_manifest.py + check_deprecations.py)."""
    manifest_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "manifest"))
    generate_script = os.path.join(manifest_dir, "generate_manifest.py")
    check_script = os.path.join(manifest_dir, "check_deprecations.py")
    if not os.path.exists(generate_script) or not os.path.exists(check_script):
        print("  ⚠️  Manifest scanner scripts not found, skipping")
        return None

    try:
        gen = subprocess.run([sys.executable, generate_script, "--root", repo_root],
                             capture_output=True, text=True, timeout=120, cwd=repo_root)
        if gen.returncode != 0:
            print(f"  ⚠️  Manifest generation failed: {gen.stderr.strip()[-500:]}")
            return None
        chk = subprocess.run([sys.executable, check_script, "--root", repo_root],
                             capture_output=True, text=True, timeout=300, cwd=repo_root)
        print("\n".join("  " + line for line in chk.stdout.strip().splitlines()[-15:]))
    except subprocess.TimeoutExpired:
        print("  ⚠️  Manifest scanner timed out")
        return None

    report_path = os.path.join(repo_root, "deprecation-report.json")
    if not os.path.exists(report_path):
        print("  ⚠️  deprecation-report.json was not generated")
        return None
    with open(report_path, "r", encoding="utf-8") as f:
        return json.load(f)


def summarize(checks, hygiene) -> Dict[str, Any]:
    issues = [c for c in checks if c["status"] == "ISSUE"]
    by_sev = {s: sum(1 for c in issues if c["severity"] == s) for s in SEVERITIES}
    by_cat: Dict[str, Dict[str, int]] = {}
    for c in checks:
        d = by_cat.setdefault(c["category"], {"checks": 0, "issues": 0, "unverified": 0})
        d["checks"] += 1
        d["issues"] += c["status"] == "ISSUE"
        d["unverified"] += c["status"] == "UNVERIFIED"
    return {
        "total_checks": len(checks),
        "issues": len(issues),
        "issues_by_severity": by_sev,
        "ok": sum(1 for c in checks if c["status"] == "OK"),
        "unverified": sum(1 for c in checks if c["status"] == "UNVERIFIED"),
        "skipped": sum(1 for c in checks if c["status"] == "SKIPPED"),
        "by_category": by_cat,
        "hygiene_findings": len(hygiene),
    }


def main() -> int:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Integrated IaC deprecation scan")
    parser.add_argument("target_repo", nargs="?", default=os.path.abspath(os.path.join(script_dir, "..", "..", "..")))
    parser.add_argument("--tfvars", default="", help="Path to a deployment .tfvars file to check")
    parser.add_argument("--tfvars-label", default="", help="Display name for the tfvars file in reports")
    parser.add_argument("--ref", default="", help="Branch/ref of the target repository (for display)")
    parser.add_argument("--output-dir", default="", help="Where to write reports (default: target repo root)")
    args = parser.parse_args()

    target = os.path.abspath(args.target_repo)
    if not os.path.isdir(target):
        print(f"Error: repository not found: {target}")
        return 1
    if args.tfvars and not os.path.isfile(args.tfvars):
        print(f"Error: tfvars file not found: {args.tfvars}")
        return 1
    out_dir = os.path.abspath(args.output_dir or target)
    os.makedirs(out_dir, exist_ok=True)

    print("=" * 70 + "\n  🔍 IaC Deprecation Scanner — Integrated Report\n" + "=" * 70)
    print(f"Repository: {target}\nRef: {args.ref or '(local)'}\ntfvars: {args.tfvars or '(none)'}")

    banner("🧹 Hygiene rules (static)")
    hygiene_result = DeprecationScanner(offline_mode=True, verbose=False).scan_repository(target)
    ReportGenerator(hygiene_result).to_console(show_info=False)
    hygiene = [{
        "file": f.file_path, "line": f.line_number, "severity": f.severity.name, "category": f.category,
        "rule_id": f.rule_id, "title": f.title, "description": f.description,
        "suggested_fix": f.suggested_fix, "documentation_url": f.documentation_url,
    } for f in hygiene_result.findings]

    banner("📋 azurerm CHANGELOG analysis")
    manifest_report = run_manifest_scanner(target)

    banner("📦 Inventory + 🌐 live lifecycle checks")
    inventory = build_inventory(target, args.tfvars or None)
    if inventory.get("tfvars"):
        inventory["tfvars"]["display_path"] = args.tfvars_label or args.tfvars
    sources = LiveSources()
    checks = run_lifecycle_checks(inventory, sources)
    print(f"  ✓ {len(checks)} lifecycle checks, {len(sources.fetch_log)} live requests "
          f"({sum(1 for x in sources.fetch_log if not x['ok'])} failed)")

    banner("🧪 terraform validate")
    pinned_azurerm = next((p["constraint"] for p in inventory["items"]["providers"]
                           if p["source"].endswith("/azurerm")), None)
    latest_azurerm, _ = sources.registry_latest("hashicorp", "azurerm")
    tf_validate = run_terraform_validate(target, pinned_azurerm, latest_azurerm)
    checks += terraform_validate_checks(tf_validate)
    if not tf_validate.get("available"):
        print(f"  ⚠️  {tf_validate.get('reason')}")

    banner("☸️  Pluto (Kubernetes APIs)")
    k8s = effective_kubernetes_version(inventory)
    pluto = run_pluto(target, k8s["version"] if k8s else None)
    checks += pluto_checks(pluto)
    if not pluto.get("available"):
        print(f"  ⚠️  {pluto.get('reason')}")

    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "repository": target,
        "repository_name": os.environ.get("TARGET_REPOSITORY", os.path.basename(target)),
        "target_ref": args.ref or "(local)",
        "tfvars": inventory.get("tfvars"),
        "effective_kubernetes_version": k8s,
        "summary": summarize(checks, hygiene),
        "checks": checks,
        "terraform_validate": tf_validate,
        "pluto": pluto,
        "manifest_scanner": manifest_report,
        "hygiene_findings": hygiene,
        "inventory": inventory,
        "data_sources": sources.fetch_log,
        "policy": {k: getattr(config, k) for k in (
            "EOL_CRITICAL_AFTER_DAYS", "EOL_UPCOMING_THRESHOLDS", "MINOR_LAG_MEDIUM", "MINOR_LAG_LOW",
            "MAJOR_BEHIND_SEVERITY", "ACTION_MAJOR_LAG_MEDIUM", "ACTION_MAJOR_LAG_LOW",
            "EXAMPLES_MAX_SEVERITY", "KUBECTL_MAX_SKEW")},
    }

    banner("📄 Writing reports")
    json_path = os.path.join(out_dir, "iac-deprecation-report.json")
    html_path = os.path.join(out_dir, "iac-deprecation-report.html")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=str)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(generate_html(report))
    print(f"  ✓ {json_path}\n  ✓ {html_path}")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(generate_job_summary(report))

    s = report["summary"]
    print("\n" + "=" * 70 + "\n  ✅ Scan complete\n" + "=" * 70)
    print(f"  Checks: {s['total_checks']}  |  Issues: {s['issues']}  |  Passed: {s['ok']}  |  "
          f"Unverified: {s['unverified']}  |  Skipped: {s['skipped']}")
    print("  " + "  ".join(f"{k}: {v}" for k, v in s["issues_by_severity"].items()))
    print(f"  Hygiene findings: {s['hygiene_findings']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
