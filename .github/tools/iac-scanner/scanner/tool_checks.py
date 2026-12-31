"""Checks that run external tools: `terraform validate` and Pluto.

Both tools carry their own up-to-date deprecation data:
- terraform validate uses the provider schema downloaded at run time, so any
  deprecated argument in use is reported by the provider itself.
- Pluto ships the Kubernetes API deprecation/removal table for each release.

If a tool is not installed, its checks are reported as UNVERIFIED.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional

from scanner.live_sources import parse_version

_IGNORE = shutil.ignore_patterns(".git", ".terraform", "node_modules", "test", "*.tfstate*",
                                 "iac-deprecation-report.*", "deprecation-report.json")


def _check(category, component, location, status, severity="", message="", recommendation="",
           current="", latest="", source=None) -> Dict[str, Any]:
    return {
        "category": category, "component": component, "location": location,
        "current": current, "latest": latest, "support_end": "",
        "status": status, "severity": severity if status == "ISSUE" else "",
        "message": message, "recommendation": recommendation, "source": source or {},
    }


# ---------------------------------------------------------------------------
# terraform validate
# ---------------------------------------------------------------------------

def _run(cmd: List[str], cwd: str, env: Dict[str, str], timeout: int):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def _set_azurerm_version(root: str, version: str) -> int:
    changed = 0
    pattern = re.compile(r'(azurerm\s*=\s*\{[^}]*?version\s*=\s*")([^"]+)(")', re.DOTALL)
    for dirpath, _, files in os.walk(root):
        for f in files:
            if not f.endswith(".tf"):
                continue
            p = os.path.join(dirpath, f)
            with open(p, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
            new, n = pattern.subn(lambda m: m.group(1) + version + m.group(3), text)
            if n:
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(new)
                changed += n
    lock = os.path.join(root, ".terraform.lock.hcl")
    if os.path.exists(lock):
        os.remove(lock)
    return changed


def _validate_once(tf: str, repo_root: str, label: str, plugin_cache: str,
                   azurerm_override: Optional[str]) -> Dict[str, Any]:
    work = tempfile.mkdtemp(prefix=f"tfvalidate-{label}-")
    src_copy = os.path.join(work, "repo")
    shutil.copytree(repo_root, src_copy, ignore=_IGNORE)
    if azurerm_override:
        _set_azurerm_version(src_copy, azurerm_override)

    env = dict(os.environ, TF_IN_AUTOMATION="1", TF_INPUT="0", TF_PLUGIN_CACHE_DIR=plugin_cache,
               CHECKPOINT_DISABLE="1")
    result: Dict[str, Any] = {"label": label, "azurerm_version": azurerm_override or "pinned"}
    try:
        init = _run([tf, "init", "-backend=false", "-input=false", "-no-color", "-upgrade"], src_copy, env, 900)
        if init.returncode != 0:
            result.update(status="INIT_FAILED", error=(init.stderr or init.stdout)[-3000:])
            return result
        val = _run([tf, "validate", "-json", "-no-color"], src_copy, env, 600)
        try:
            data = json.loads(val.stdout)
        except json.JSONDecodeError:
            result.update(status="VALIDATE_FAILED", error=(val.stderr or val.stdout)[-3000:])
            return result
        diags = []
        for d in data.get("diagnostics", []):
            rng = d.get("range") or {}
            diags.append({
                "severity": d.get("severity", ""),
                "summary": d.get("summary", ""),
                "detail": d.get("detail", ""),
                "file": (rng.get("filename") or "").replace("\\", "/"),
                "line": (rng.get("start") or {}).get("line", 0),
                "deprecation": "deprecat" in (d.get("summary", "") + d.get("detail", "")).lower(),
            })
        result.update(status="OK", valid=data.get("valid", False), diagnostics=diags,
                      error_count=data.get("error_count", 0), warning_count=data.get("warning_count", 0))
        return result
    except subprocess.TimeoutExpired as e:
        result.update(status="TIMEOUT", error=str(e))
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_terraform_validate(repo_root: str, pinned_azurerm: Optional[str],
                           latest_azurerm: Optional[str]) -> Dict[str, Any]:
    tf = shutil.which("terraform")
    if not tf:
        return {"available": False, "reason": "terraform CLI not found on PATH", "runs": []}

    version = _run([tf, "version", "-json"], repo_root, dict(os.environ), 60)
    try:
        tf_version = json.loads(version.stdout).get("terraform_version", "")
    except json.JSONDecodeError:
        tf_version = version.stdout.strip().splitlines()[0] if version.stdout else ""

    plugin_cache = tempfile.mkdtemp(prefix="tf-plugin-cache-")
    runs = []
    try:
        print("  → terraform validate (pinned providers)...")
        runs.append(_validate_once(tf, repo_root, "pinned", plugin_cache, None))
        pv, lv = parse_version(pinned_azurerm or ""), parse_version(latest_azurerm or "")
        if latest_azurerm and pv != lv:
            print(f"  → terraform validate (azurerm {latest_azurerm})...")
            runs.append(_validate_once(tf, repo_root, "latest_azurerm", plugin_cache, latest_azurerm))
    finally:
        shutil.rmtree(plugin_cache, ignore_errors=True)
    return {"available": True, "terraform_version": tf_version, "pinned_azurerm": pinned_azurerm,
            "latest_azurerm": latest_azurerm, "runs": runs}


def terraform_validate_checks(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    cat = "Terraform Deprecations"
    src = {"name": "terraform validate (provider schema)", "url": "https://developer.hashicorp.com/terraform/cli/commands/validate"}
    if not result.get("available"):
        return [_check(cat, "terraform validate", "-", "UNVERIFIED",
                       message=f"Skipped: {result.get('reason', 'not run')}", source=src)]

    out = []
    pinned_keys = set()
    for run in result["runs"]:
        is_latest = run["label"] == "latest_azurerm"
        label = f"azurerm {run['azurerm_version']}" if is_latest else "pinned providers"
        if run.get("status") != "OK":
            out.append(_check(cat, f"terraform validate ({label})", "-", "UNVERIFIED",
                              message=f"{run.get('status')}: {run.get('error', '')[:400]}", source=src))
            continue
        relevant = [d for d in run["diagnostics"] if d["severity"] == "error" or d["deprecation"]]
        if not relevant:
            out.append(_check(cat, f"terraform validate ({label})", "-", "OK",
                              message="No deprecation warnings or errors", source=src))
        for d in relevant:
            key = (d["summary"], d["file"], d["line"])
            loc = f"{d['file']}:{d['line']}" if d["file"] else "-"
            detail = re.sub(r"\s+", " ", d["detail"]).strip()
            if not is_latest:
                pinned_keys.add(key)
                if d["severity"] == "error":
                    out.append(_check(cat, "Configuration error (pinned providers)", loc, "ISSUE", "HIGH",
                                      message=f"{d['summary']}: {detail}",
                                      recommendation="Fix the configuration error; validate fails with current pins.",
                                      source=src))
                else:
                    out.append(_check(cat, "Deprecated usage (pinned providers)", loc, "ISSUE", "MEDIUM",
                                      message=f"{d['summary']}: {detail}",
                                      recommendation="Migrate to the replacement argument/resource before the next "
                                                     "major provider release removes it.",
                                      source=src))
            elif key not in pinned_keys:
                if d["severity"] == "error":
                    out.append(_check(cat, f"Breaks with azurerm {run['azurerm_version']}", loc, "ISSUE", "MEDIUM",
                                      message=f"{d['summary']}: {detail}",
                                      recommendation="Update this configuration before upgrading the azurerm pin.",
                                      latest=run["azurerm_version"], source=src))
                else:
                    out.append(_check(cat, f"New deprecation in azurerm {run['azurerm_version']}", loc, "ISSUE",
                                      "LOW", message=f"{d['summary']}: {detail}",
                                      recommendation="Plan migration as part of the azurerm upgrade.",
                                      latest=run["azurerm_version"], source=src))
    return out


# ---------------------------------------------------------------------------
# Pluto (Kubernetes API deprecations)
# ---------------------------------------------------------------------------

def run_pluto(repo_root: str, k8s_version: Optional[str]) -> Dict[str, Any]:
    pluto = shutil.which("pluto")
    if not pluto:
        return {"available": False, "reason": "pluto CLI not found on PATH", "items": []}
    vt = parse_version(k8s_version or "")
    target = f"v{vt[0]}.{vt[1] if len(vt) > 1 else 0}.0" if vt else None

    version = subprocess.run([pluto, "version"], capture_output=True, text=True, timeout=60)
    cmd = [pluto, "detect-files", "-d", repo_root, "-o", "json"]
    if target:
        cmd += ["--target-versions", f"k8s={target}"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    # Pluto exits 2/3 when deprecated/removed APIs are found.
    if proc.returncode not in (0, 2, 3):
        return {"available": True, "error": (proc.stderr or proc.stdout)[-2000:], "items": [], "target": target}

    items = []
    try:
        data = json.loads(proc.stdout)
        for it in data.get("items") or []:
            api = it.get("api") or {}
            items.append({
                "file": os.path.relpath(it.get("filePath", ""), repo_root).replace("\\", "/") if it.get("filePath") else "",
                "name": it.get("name", ""),
                "kind": api.get("kind", ""),
                "api_version": api.get("version", ""),
                "deprecated_in": api.get("deprecated-in", ""),
                "removed_in": api.get("removed-in", ""),
                "replacement": api.get("replacement-api", ""),
                "deprecated": bool(it.get("deprecated")),
                "removed": bool(it.get("removed")),
            })
    except json.JSONDecodeError:
        pass  # Pluto prints plain text when nothing is found
    return {"available": True, "version": (version.stdout or "").strip()[:80], "target": target, "items": items}


def pluto_checks(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    cat = "Kubernetes APIs"
    src = {"name": "Pluto (FairwindsOps)", "url": "https://pluto.docs.fairwinds.com/"}
    if not result.get("available"):
        return [_check(cat, "Pluto scan", "-", "UNVERIFIED", message=f"Skipped: {result.get('reason')}", source=src)]
    if result.get("error"):
        return [_check(cat, "Pluto scan", "-", "UNVERIFIED", message=f"Pluto failed: {result['error'][:400]}",
                       source=src)]
    target = result.get("target") or "latest"
    if not result["items"]:
        return [_check(cat, "Kubernetes manifests", "-", "OK",
                       message=f"No deprecated or removed Kubernetes APIs found (target {target})", source=src)]
    out = []
    for it in result["items"]:
        comp = f"{it['kind']} {it['name']} ({it['api_version']})"
        rec = f"Change apiVersion to {it['replacement']}." if it["replacement"] else "Migrate off this API."
        if it["removed"]:
            out.append(_check(cat, comp, it["file"], "ISSUE", "CRITICAL", current=it["api_version"],
                              latest=it["replacement"],
                              message=f"Removed in Kubernetes {it['removed_in']} (target {target})",
                              recommendation=rec, source=src))
        elif it["deprecated"]:
            out.append(_check(cat, comp, it["file"], "ISSUE", "MEDIUM", current=it["api_version"],
                              latest=it["replacement"],
                              message=f"Deprecated in {it['deprecated_in']}, removal planned in {it['removed_in'] or 'TBD'}",
                              recommendation=rec, source=src))
    return out
