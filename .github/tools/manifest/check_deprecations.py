#!/usr/bin/env python3
# Copyright © 2026, SAS Institute Inc., Cary, NC, USA. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# IaC Deprecation Checker: azurerm CHANGELOG analysis
#
# Compares the pinned azurerm version (from .iac-manifest.json) with the latest
# release on the Terraform Registry, collects every CHANGELOG entry in between
# (across major versions, which HashiCorp splits into CHANGELOG-vN.md files),
# and reports the entries that mention resource types used by this repo.
#
# Severity levels (from the CHANGELOG section an entry appears in):
#   BREAKING   - listed under "BREAKING CHANGES" (or a removal/rename in a major release)
#   DEPRECATED - entry announces a deprecation
#   CHANGED    - feature / enhancement / bug fix; review recommended
#
# Status values: UP_TO_DATE, REVIEW_REQUIRED, UNVERIFIED (a source could not be reached)
#
# Usage (from repo root):
#   python .github/tools/manifest/check_deprecations.py --root /path/to/repo

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timezone

REGISTRY_API = "https://registry.terraform.io/v1/providers/hashicorp/azurerm"
CHANGELOG_BASE = "https://raw.githubusercontent.com/hashicorp/terraform-provider-azurerm/main"
CHANGELOG_PAGE = "https://github.com/hashicorp/terraform-provider-azurerm/blob/main/CHANGELOG.md"
UPGRADE_GUIDE = "https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/guides/{major}.0-upgrade-guide"


class FetchError(Exception):
    pass


def fetch_url(url, label):
    print(f"  Fetching {label}...")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "iac-deprecation-checker/2.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise FetchError(f"{url}: HTTP {e.code}")
    except Exception as e:
        raise FetchError(f"{url}: {e}")


def parse_version(raw):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", raw or "")
    if not m:
        m2 = re.search(r"(\d+)\.(\d+)", raw or "")
        return (int(m2.group(1)), int(m2.group(2)), 0) if m2 else None
    return tuple(int(x) for x in m.groups())


def get_latest_version():
    data = json.loads(fetch_url(REGISTRY_API, "Terraform Registry (latest azurerm version)"))
    if not data.get("version"):
        raise FetchError("Terraform Registry response had no version")
    return data["version"]


def fetch_changelogs(current, latest):
    """Fetch CHANGELOG.md plus CHANGELOG-vN.md for every older major in the upgrade range."""
    texts = [fetch_url(f"{CHANGELOG_BASE}/CHANGELOG.md", "azurerm CHANGELOG.md")]
    for major in range(current[0], latest[0]):
        texts.append(fetch_url(f"{CHANGELOG_BASE}/CHANGELOG-v{major}.md", f"azurerm CHANGELOG-v{major}.md"))
    return "\n".join(texts)


def parse_changelog(text):
    """Return {version_tuple: {"version": str, "entries": [{"section", "text"}]}}."""
    releases = {}
    current_rel = None
    section = ""
    for line in text.splitlines():
        h = re.match(r"^##\s+(\d+\.\d+\.\d+)", line)
        if h:
            vt = parse_version(h.group(1))
            current_rel = releases.setdefault(vt, {"version": h.group(1), "entries": []})
            section = ""
            continue
        if current_rel is None:
            continue
        s = re.match(r"^([A-Z][A-Z ]+):\s*$", line.strip())
        if s:
            section = s.group(1)
            continue
        if line.strip().startswith("*"):
            current_rel["entries"].append({"section": section, "text": line.strip()})
        elif line.startswith("  ") and current_rel["entries"] and line.strip():
            current_rel["entries"][-1]["text"] += " " + line.strip()
    return releases


def classify(entry, version_tuple):
    low = entry["text"].lower()
    if "BREAKING" in entry["section"]:
        return "BREAKING"
    if version_tuple[1] == 0 and version_tuple[2] == 0 and re.search(r"\b(removed|renamed)\b", low):
        return "BREAKING"
    if re.search(r"\bdeprecat", low):
        return "DEPRECATED"
    return "CHANGED"


def lifecycle_note(entries):
    for e in entries:
        m = re.search(r"`([^`]+)`\s+(?:property\s+)?has been renamed to\s+`([^`]+)`", e["text"], re.IGNORECASE)
        if m:
            return f"`{m.group(1)}` renamed to `{m.group(2)}` in {e['version']}; update .tf files before upgrading"
    for e in entries:
        if e["severity"] == "BREAKING":
            return f"Breaking change in {e['version']}; review before upgrading"
    for e in entries:
        m = re.search(r"deprecate[ds]?\s+`?([\w.]+)`?\s+in favou?r of\s+`?([\w.]+)`?", e["text"], re.IGNORECASE)
        if m:
            return f"`{m.group(1)}` deprecated in favour of `{m.group(2)}` ({e['version']})"
    for e in entries:
        if e["severity"] == "DEPRECATED":
            return f"Deprecation announced in {e['version']}; still functional until a future major release"
    return None


def load_manifest(manifest_path):
    if not os.path.exists(manifest_path):
        print(f"\nERROR: {manifest_path} not found.")
        print("Run this first:  python .github/tools/manifest/generate_manifest.py")
        raise SystemExit(1)
    with open(manifest_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_resource_types(manifest):
    types = set()
    for file_data in manifest.get("files", {}).values():
        types.update(file_data.get("resources", {}).keys())
        types.update(file_data.get("data_sources", {}).keys())
    return sorted(types)


def find_files_for_resource(manifest, resource_type):
    return [
        path for path, fd in manifest.get("files", {}).items()
        if resource_type in fd.get("resources", {}) or resource_type in fd.get("data_sources", {})
    ]


def fetch_upgrade_guides(current, latest):
    """Fetch the major-version upgrade guide for every major crossed. Returns (guides, errors)."""
    guides, errors = {}, []
    for major in range(current[0] + 1, latest[0] + 1):
        url = f"{CHANGELOG_BASE}/website/docs/guides/{major}.0-upgrade-guide.html.markdown"
        try:
            guides[major] = fetch_url(url, f"azurerm {major}.0 upgrade guide")
        except FetchError as e:
            errors.append(str(e))
    return guides, errors


def parse_upgrade_guide(text, major):
    """Return {resource_type: [entry]} from '### `azurerm_x`' sections of an upgrade guide."""
    result = {}
    parent, rtype, buf = "", None, []

    def flush():
        if rtype:
            bullets = [b for b in buf if b.startswith("*")]
            body = bullets or [" ".join(b for b in buf if b)[:400] or "Listed in the upgrade guide"]
            for b in body:
                result.setdefault(rtype, []).append({
                    "version": f"{major}.0.0",
                    "section": f"UPGRADE GUIDE: {parent}",
                    "severity": "BREAKING",
                    "text": b if b.startswith("*") else f"* {b}",
                })

    for line in text.splitlines():
        h2 = re.match(r"^##\s+(?!#)(.+)", line)
        h3 = re.match(r"^###\s+`?(azurerm_\w+)`?\s*$", line)
        if h2 or h3 or re.match(r"^#{1,6}\s", line):
            flush()
            rtype, buf = None, []
            if h2:
                parent = h2.group(1).strip()
            if h3:
                rtype = h3.group(1)
            continue
        if rtype and line.strip():
            buf.append(line.strip())
    flush()
    return result


def find_affected_resources(resource_types, releases, guide_entries=None):
    guide_entries = guide_entries or {}
    affected = []
    order = {"BREAKING": 0, "DEPRECATED": 1, "CHANGED": 2}
    for rtype in resource_types:
        # Exact name match: `azurerm_kubernetes_cluster` must not match `azurerm_kubernetes_cluster_node_pool`
        pattern = re.compile(rf"(?<![\w]){re.escape(rtype)}(?![\w])")
        entries = list(guide_entries.get(rtype, []))
        for vt in sorted(releases, reverse=True):
            rel = releases[vt]
            for e in rel["entries"]:
                if pattern.search(e["text"]):
                    entries.append({
                        "version": rel["version"],
                        "section": e["section"],
                        "severity": classify(e, vt),
                        "text": e["text"],
                    })
        if not entries:
            continue
        severity = min((e["severity"] for e in entries), key=lambda s: order[s])
        affected.append({
            "resource_type": rtype,
            "severity": severity,
            "lifecycle_note": lifecycle_note(entries),
            "changelog_entries": entries,
            "changelog_lines": [f"[{e['version']} {e['section'] or 'NOTES'}] {e['text']}" for e in entries],
        })
    affected.sort(key=lambda x: order.get(x["severity"], 9))
    return affected


def main():
    parser = argparse.ArgumentParser(description="Check azurerm Terraform resources for deprecations")
    parser.add_argument("--root", default=".", help="Root directory of the Terraform repo")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    manifest_path = os.path.join(root, ".iac-manifest.json")
    report_path = os.path.join(root, "deprecation-report.json")

    print("=" * 60)
    print("  IaC Deprecation Checker (azurerm CHANGELOG)")
    print(f"  Date: {date.today().isoformat()}")
    print("=" * 60)

    manifest = load_manifest(manifest_path)
    current_version = manifest.get("last_checked_version", "unknown")
    resource_types = get_resource_types(manifest)

    report = {
        "metadata": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tool": "iac-deprecation-checker",
            "repo": os.path.basename(root),
        },
        "summary": {
            "status": "UNVERIFIED",
            "current_version": current_version,
            "latest_version": "unknown",
            "total_resources": len(resource_types),
            "affected_count": 0,
            "breaking_count": 0,
            "deprecated_count": 0,
            "changed_count": 0,
            "releases_in_range": 0,
            "changelog_range": "",
            "error": "",
        },
        "affected_resources": [],
        "references": {"changelog": CHANGELOG_PAGE},
    }

    try:
        latest_version = get_latest_version()
        report["summary"]["latest_version"] = latest_version
        report["summary"]["changelog_range"] = f"{current_version} to {latest_version}"
        report["references"]["terraform_registry"] = (
            f"https://registry.terraform.io/providers/hashicorp/azurerm/{latest_version}/docs")
        print(f"  Pinned azurerm : {current_version}")
        print(f"  Latest azurerm : {latest_version}")

        cur, lat = parse_version(current_version), parse_version(latest_version)
        if not cur or not lat:
            raise FetchError(f"Could not parse versions '{current_version}' / '{latest_version}'")

        if cur >= lat:
            report["summary"]["status"] = "UP_TO_DATE"
            _write_report(report, report_path)
            return

        if lat[0] > cur[0]:
            report["references"]["upgrade_guides"] = [UPGRADE_GUIDE.format(major=m) for m in range(cur[0] + 1, lat[0] + 1)]

        guide_entries = {}
        if lat[0] > cur[0]:
            guides, guide_errors = fetch_upgrade_guides(cur, lat)
            report["summary"]["upgrade_guide_errors"] = guide_errors
            for major, text in guides.items():
                for rtype, entries in parse_upgrade_guide(text, major).items():
                    guide_entries.setdefault(rtype, []).extend(entries)

        releases = parse_changelog(fetch_changelogs(cur, lat))
        in_range = {vt: r for vt, r in releases.items() if cur < vt <= lat}
        report["summary"]["releases_in_range"] = len(in_range)
        if not in_range:
            raise FetchError("No CHANGELOG releases found in the upgrade range")
        print(f"  Releases in range: {len(in_range)}")

        affected = find_affected_resources(resource_types, in_range, guide_entries)
        for a in affected:
            a["files"] = find_files_for_resource(manifest, a["resource_type"])

        s = report["summary"]
        s["status"] = "REVIEW_REQUIRED" if affected else "UP_TO_DATE"
        s["affected_count"] = len(affected)
        s["breaking_count"] = sum(1 for r in affected if r["severity"] == "BREAKING")
        s["deprecated_count"] = sum(1 for r in affected if r["severity"] == "DEPRECATED")
        s["changed_count"] = sum(1 for r in affected if r["severity"] == "CHANGED")
        report["affected_resources"] = affected

        print(f"\n  Affected resource types: {len(affected)} "
              f"(BREAKING {s['breaking_count']}, DEPRECATED {s['deprecated_count']}, CHANGED {s['changed_count']})")
        for a in affected:
            print(f"   [{a['severity']}] {a['resource_type']} ({len(a['changelog_entries'])} entries)")
    except FetchError as e:
        report["summary"]["status"] = "UNVERIFIED"
        report["summary"]["error"] = str(e)
        print(f"\n  WARNING: could not complete CHANGELOG analysis: {e}")

    _write_report(report, report_path)
    manifest["last_checked_date"] = date.today().isoformat()
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


def _write_report(report, report_path):
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"\n  Report written : {report_path}")
    print(f"  Status         : {report['summary']['status']}")


if __name__ == "__main__":
    main()
