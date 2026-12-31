"""Lifecycle verdicts: compare the repository inventory against live data.

Each check is a plain dict:
    category, component, location, current, latest, support_end,
    status (OK | ISSUE | UNVERIFIED | SKIPPED), severity, message,
    recommendation, source {name, url, fetched_at}
"""

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from scanner import config
from scanner.inventory import effective_kubernetes_version
from scanner.live_sources import LiveSources, parse_version

SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]


def _cap(severity: str, cap: str) -> str:
    if severity not in SEVERITY_ORDER:
        return severity
    return SEVERITY_ORDER[max(SEVERITY_ORDER.index(severity), SEVERITY_ORDER.index(cap))]


def _check(category: str, component: str, location: str, **kw) -> Dict[str, Any]:
    return {
        "category": category,
        "component": component,
        "location": location,
        "current": kw.get("current", ""),
        "latest": kw.get("latest", ""),
        "support_end": kw.get("support_end", ""),
        "status": kw.get("status", "OK"),
        "severity": kw.get("severity", "") if kw.get("status") == "ISSUE" else "",
        "message": kw.get("message", ""),
        "recommendation": kw.get("recommendation", ""),
        "source": kw.get("source", {}),
    }


def _loc(item: Dict[str, Any]) -> str:
    return f"{item['file']}:{item['line']}"


# ---------------------------------------------------------------------------
# endoflife.date evaluation
# ---------------------------------------------------------------------------

class EolResult:
    def __init__(self):
        self.verified = False
        self.error = ""
        self.cycle: Optional[Dict[str, Any]] = None
        self.latest_cycle = ""
        self.latest_release = ""
        self.eol_display = ""
        self.severity = ""
        self.message = ""
        self.source: Dict[str, str] = {}


def _to_date(value: Any) -> Optional[date]:
    if isinstance(value, str):
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _severity_for_eol(eol: date, today: date) -> Tuple[str, str]:
    days = (eol - today).days
    if days < 0:
        sev = "CRITICAL" if -days > config.EOL_CRITICAL_AFTER_DAYS else "HIGH"
        return sev, f"reached end of life on {eol.isoformat()} ({-days} days ago)"
    for threshold, sev in config.EOL_UPCOMING_THRESHOLDS:
        if days <= threshold:
            return sev, f"reaches end of life on {eol.isoformat()} (in {days} days)"
    return "", f"supported until {eol.isoformat()} ({days} days left)"


def find_cycle(cycles: List[Dict[str, Any]], version: str) -> Optional[Dict[str, Any]]:
    """Match a version string to the most specific endoflife.date cycle (or codename)."""
    vt = parse_version(version)
    if vt is None:
        word = re.sub(r"[^a-z]", "", (version or "").lower())
        if word:
            for c in cycles:
                codename = str(c.get("codename") or "").lower()
                if codename and codename.split()[0] == word:
                    return c
        return None
    best, best_len = None, 0
    for c in cycles:
        ct = parse_version(str(c.get("cycle", "")))
        if ct and len(ct) <= len(vt) and vt[:len(ct)] == ct and len(ct) > best_len:
            best, best_len = c, len(ct)
    return best


def evaluate_eol(sources: LiveSources, product: str, version: str, today: date,
                 eol_field: str = "eol") -> EolResult:
    r = EolResult()
    url = sources.eol_api_url(product)
    cycles, err = sources.eol_cycles(product)
    r.source = {
        "name": f"endoflife.date ({product})",
        "url": config.EOL_PAGE_URL.format(product=product),
        "fetched_at": sources.fetched_at(url),
    }
    if cycles is None:
        r.error = f"Could not reach endoflife.date for '{product}': {err}"
        return r

    if cycles:
        today_iso = today.isoformat()
        lts = [c for c in cycles if c.get("lts") is True or (isinstance(c.get("lts"), str) and c["lts"] <= today_iso)]
        current = find_cycle(cycles, version)
        # Recommend the newest LTS line when the product has LTS releases and the current one is LTS.
        newest = lts[0] if lts and (current is None or current in lts) else cycles[0]
        r.latest_cycle = str(newest.get("cycle", ""))
        r.latest_release = str(newest.get("latest") or r.latest_cycle)

    cycle = find_cycle(cycles, version)
    if cycle is None:
        vt = parse_version(version)
        tracked = [parse_version(str(c.get("cycle", ""))) for c in cycles]
        tracked = [t for t in tracked if t]
        if vt and tracked and vt < min(tracked):
            r.verified = True
            r.severity = "HIGH"
            r.message = f"{version} is older than the oldest cycle tracked by endoflife.date, so it is end of life"
            return r
        if vt and tracked and vt > max(tracked):
            r.verified = True
            r.message = f"{version} is newer than the latest cycle tracked ({r.latest_cycle}); lifecycle not yet published"
            return r
        r.error = f"Version '{version}' not found in endoflife.date '{product}' cycles"
        return r

    r.verified = True
    r.cycle = cycle
    eol_value = cycle.get(eol_field, cycle.get("eol"))
    if eol_value is True:
        r.severity = "HIGH"
        r.eol_display = "ended (date not published)"
        r.message = f"cycle {cycle.get('cycle')} is end of life"
    elif eol_value is False or eol_value is None:
        r.eol_display = "not announced"
        r.message = f"cycle {cycle.get('cycle')} is supported (no end-of-life date announced)"
    else:
        eol = _to_date(eol_value)
        if eol is None:
            r.eol_display = str(eol_value)
            r.message = f"cycle {cycle.get('cycle')} end of life: {eol_value}"
        else:
            r.eol_display = eol.isoformat()
            r.severity, msg = _severity_for_eol(eol, today)
            r.message = f"cycle {cycle.get('cycle')} {msg}"
    return r


def _eol_check(category: str, component: str, location: str, current: str,
               res: EolResult, recommendation: str, cap: Optional[str] = None,
               extra_message: str = "") -> Dict[str, Any]:
    if not res.verified:
        return _check(category, component, location, current=current, status="UNVERIFIED",
                      message=res.error, source=res.source)
    latest = res.latest_release if res.latest_release and res.latest_release != res.latest_cycle else res.latest_cycle
    message = res.message + (f". {extra_message}" if extra_message else "")
    if res.severity:
        sev = _cap(res.severity, cap) if cap else res.severity
        return _check(category, component, location, current=current, latest=latest,
                      support_end=res.eol_display, status="ISSUE", severity=sev,
                      message=message, recommendation=recommendation, source=res.source)
    return _check(category, component, location, current=current, latest=latest,
                  support_end=res.eol_display, status="OK", message=message, source=res.source)


# ---------------------------------------------------------------------------
# Version lag (latest release comparison)
# ---------------------------------------------------------------------------

def _lag_severity(current: Tuple[int, ...], latest: Tuple[int, ...]) -> Tuple[str, str]:
    if latest[0] > current[0]:
        return config.MAJOR_BEHIND_SEVERITY, f"{latest[0] - current[0]} major version(s) behind"
    cur_minor = current[1] if len(current) > 1 else 0
    lat_minor = latest[1] if len(latest) > 1 else 0
    lag = lat_minor - cur_minor
    if lag >= config.MINOR_LAG_MEDIUM:
        return "MEDIUM", f"{lag} minor versions behind"
    if lag >= config.MINOR_LAG_LOW:
        return "LOW", f"{lag} minor versions behind"
    if lag > 0:
        return "", f"{lag} minor version(s) behind"
    return "", "up to date"


def _parse_constraint(constraint: str):
    """Return (operator, version tuple, raw version) for the first clause of a constraint."""
    first = constraint.split(",")[0].strip()
    m = re.match(r"(~>|>=|<=|!=|=|>|<)?\s*v?([\d.]+)", first)
    if not m:
        return None, None, ""
    return (m.group(1) or "="), parse_version(m.group(2)), m.group(2)


def _constraint_allows(op: str, base: Tuple[int, ...], raw: str, latest: Tuple[int, ...]) -> bool:
    if op in (">=", ">"):
        return True
    if op == "~>":
        parts = raw.split(".")
        if len(parts) <= 2:
            return latest[0] == base[0] and latest >= base
        return latest[:2] == base[:2] and latest >= base
    return latest == base


# ---------------------------------------------------------------------------
# Individual check groups
# ---------------------------------------------------------------------------

def _group_examples(items: List[Dict[str, Any]]):
    """Yield (representative item, location string, count); example files are grouped per version."""
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        if item["origin"] == "example":
            grouped.setdefault(item["version"], []).append(item)
        else:
            yield item, _loc(item), 1
    for _, group in grouped.items():
        locs = ", ".join(_loc(i) for i in group[:3]) + (f" (+{len(group) - 3} more)" if len(group) > 3 else "")
        yield group[0], locs, len(group)


_ORIGIN_LABEL = {"default": "repo default", "module_default": "module default (overridden by root)",
                 "example": "example tfvars", "tfvars_input": "deployment tfvars", "repo_tfvars": "repo tfvars"}


def check_kubernetes(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    for item, loc, count in _group_examples(inv["items"]["kubernetes_versions"]):
        res = evaluate_eol(sources, config.AKS_EOL_PRODUCT, item["version"], today)
        extra = ""
        if res.cycle and res.cycle.get("extendedSupport"):
            extra = f"AKS LTS (Premium tier) extends support to {res.cycle['extendedSupport']}"
        origin = _ORIGIN_LABEL.get(item["origin"], item["origin"])
        if count > 1:
            origin = f"{count} example tfvars files"
        out.append(_eol_check(
            "AKS / Kubernetes", f"AKS kubernetes_version ({origin})", loc, item["version"], res,
            f"Set kubernetes_version to a supported AKS minor (latest GA: {res.latest_cycle}) and plan the "
            f"cluster + node pool upgrade.",
            cap=config.EXAMPLES_MAX_SEVERITY if item["origin"] in ("example", "module_default") else None,
            extra_message=extra,
        ))
    return out


def check_postgres(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    for item, loc, count in _group_examples(inv["items"]["postgres_versions"]):
        res = evaluate_eol(sources, "postgresql", item["version"], today)
        origin = f"{count} example tfvars files" if count > 1 else _ORIGIN_LABEL.get(item["origin"], item["origin"])
        out.append(_eol_check(
            "Azure PostgreSQL", f"PostgreSQL server_version ({origin})", loc, item["version"], res,
            f"Plan a major version upgrade of Azure Database for PostgreSQL Flexible Server "
            f"(latest major: {res.latest_cycle}). Azure retires versions in line with community EOL "
            f"and may charge for extended support.",
            cap=config.EXAMPLES_MAX_SEVERITY if item["origin"] == "example" else None,
        ))
    return out


def check_vm_images(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    cycles, _ = sources.eol_cycles("ubuntu")
    seen = set()
    for item in inv["items"]["vm_images"]:
        version = item.get("version_hint")
        if not version and cycles:
            tokens = re.split(r"[-_]", item["value"].lower())
            for c in cycles:
                codename = str(c.get("codename") or "").lower().split(" ")[0]
                if codename and codename in tokens:
                    version = str(c.get("cycle"))
                    break
        pro = "pro" in item["value"].lower()
        if not version:
            out.append(_check("VM Images", "Ubuntu marketplace image", _loc(item), current=item["value"],
                              status="UNVERIFIED",
                              message="Could not map image offer/SKU to an Ubuntu release",
                              source={"name": "endoflife.date (ubuntu)", "url": "https://endoflife.date/ubuntu"}))
            continue
        key = (item["file"], version, pro)
        if key in seen:
            continue
        seen.add(key)
        res = evaluate_eol(sources, "ubuntu", version, today, eol_field="extendedSupport" if pro else "eol")
        support_kind = "Ubuntu Pro / ESM support" if pro else "standard support"
        out.append(_eol_check(
            "VM Images", f"Ubuntu {version} VM image ({support_kind})", _loc(item),
            f"{item['value']} (Ubuntu {version})", res,
            "Move jump/NFS VM images to a newer Ubuntu LTS offer/SKU before end of support "
            "(changing the image forces VM re-creation).",
        ))
    return out


def check_providers(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    for p in inv["items"]["providers"]:
        if "/" not in p["source"]:
            continue
        parts = p["source"].split("/")
        namespace, name = parts[-2], parts[-1]
        latest, err = sources.registry_latest(namespace, name)
        url = sources.registry_url(namespace, name)
        src = {"name": f"Terraform Registry ({namespace}/{name})",
               "url": f"https://registry.terraform.io/providers/{namespace}/{name}/latest",
               "fetched_at": sources.fetched_at(url)}
        comp = f"Terraform provider {namespace}/{name}"
        if not latest:
            out.append(_check("Terraform Providers", comp, _loc(p), current=p["constraint"],
                              status="UNVERIFIED", message=f"Registry lookup failed: {err}", source=src))
            continue
        op, base, raw = _parse_constraint(p["constraint"])
        lt = parse_version(latest)
        if not base or not lt:
            out.append(_check("Terraform Providers", comp, _loc(p), current=p["constraint"] or "(none)",
                              latest=latest, status="ISSUE", severity="LOW",
                              message="No version constraint; provider version is not pinned",
                              recommendation=f"Pin a version constraint (latest is {latest}).", source=src))
            continue
        if _constraint_allows(op, base, raw, lt):
            out.append(_check("Terraform Providers", comp, _loc(p), current=p["constraint"], latest=latest,
                              status="OK", message=f"Constraint allows the latest release {latest}", source=src))
            continue
        sev, lag_msg = _lag_severity(base, lt)
        msg = f"Constraint '{p['constraint']}' does not allow latest {latest} ({lag_msg})"
        rec = f"Review the upgrade path and update the constraint to include {latest}."
        if name == "azurerm":
            rec += " See the Terraform validate (latest azurerm) and azurerm CHANGELOG sections for impact."
        if sev:
            out.append(_check("Terraform Providers", comp, _loc(p), current=p["constraint"], latest=latest,
                              status="ISSUE", severity=sev, message=msg, recommendation=rec, source=src))
        else:
            out.append(_check("Terraform Providers", comp, _loc(p), current=p["constraint"], latest=latest,
                              status="OK", message=msg, source=src))
    return out


def check_terraform_core(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    for item in inv["items"]["terraform_required_version"]:
        op, base, raw = _parse_constraint(item["constraint"])
        if not base or op not in (">=", ">", "~>", "="):
            continue
        res = evaluate_eol(sources, "terraform", raw, today)
        out.append(_eol_check(
            "Terraform Core", "Terraform required_version (minimum allowed)", _loc(item), item["constraint"], res,
            f"Raise the minimum required_version to a supported Terraform release (latest: {res.latest_release}).",
            cap="LOW",
            extra_message="Constraint lower bound only; actual runtime version is checked in the Dockerfile section",
        ))
    return out


def _github_release_lag_check(category, component, location, current, repo, sources) -> Dict[str, Any]:
    tag, err, url = sources.github_latest_release(repo)
    src = {"name": f"GitHub Releases ({repo})", "url": f"https://github.com/{repo}/releases",
           "fetched_at": sources.fetched_at(url)}
    if not tag:
        return _check(category, component, location, current=current, status="UNVERIFIED",
                      message=f"Release lookup failed: {err}", source=src)
    ct, lt = parse_version(current), parse_version(tag)
    latest = ".".join(str(x) for x in lt) if lt else tag
    if not ct or not lt:
        return _check(category, component, location, current=current, latest=latest, status="UNVERIFIED",
                      message="Could not parse version numbers", source=src)
    sev, lag_msg = _lag_severity(ct, lt)
    if sev:
        return _check(category, component, location, current=current, latest=latest, status="ISSUE",
                      severity=sev, message=f"Pinned {current} is {lag_msg} (latest {latest})",
                      recommendation=f"Update to {latest} and rebuild/test the image.", source=src)
    return _check(category, component, location, current=current, latest=latest, status="OK",
                  message=f"Pinned {current}: {lag_msg} (latest {latest})", source=src)


def _image_product(image: str) -> str:
    name = re.sub(r"^(docker\.io/)?(library/)?", "", image.lower())
    return name


def check_containers(inv, sources, today, k8s_version: Optional[str]) -> List[Dict[str, Any]]:
    out = []
    seen = set()

    def add_eol(product, version, item, component):
        key = (product, version, item["file"])
        if key in seen:
            return
        seen.add(key)
        res = evaluate_eol(sources, product, version, today)
        rec = f"Update to a supported {product} release (latest: {res.latest_release or res.latest_cycle})."
        check = _eol_check("Container Tooling", component, _loc(item), version, res, rec)
        out.append(check)
        if product == "kubernetes" and k8s_version and check["status"] != "UNVERIFIED":
            kt, ct = parse_version(k8s_version), parse_version(version)
            if kt and ct and len(kt) > 1 and len(ct) > 1 and abs(kt[1] - ct[1]) > config.KUBECTL_MAX_SKEW:
                out.append(_check(
                    "Container Tooling", "kubectl / AKS version skew", _loc(item), current=version,
                    latest=k8s_version, status="ISSUE", severity="MEDIUM",
                    message=f"kubectl {version} is more than {config.KUBECTL_MAX_SKEW} minor version away from "
                            f"the cluster version {k8s_version} (unsupported skew)",
                    recommendation=f"Align KUBECTL_VERSION with the target AKS version {k8s_version} (+/- 1 minor).",
                    source={"name": "Kubernetes version skew policy",
                            "url": "https://kubernetes.io/releases/version-skew-policy/#kubectl"}))

    def add_release(repo, version, item, component):
        key = (repo, version, item["file"])
        if key in seen:
            return
        seen.add(key)
        out.append(_github_release_lag_check("Container Tooling", component, _loc(item), version, repo, sources))

    for arg in inv["items"]["dockerfile_args"]:
        name = arg["name"].upper()
        if name in config.ARG_TO_EOL_PRODUCT:
            product = config.ARG_TO_EOL_PRODUCT[name]
            add_eol(product, arg["version"], arg, f"{arg['name']} ({product})")
        elif name in config.ARG_TO_GITHUB_RELEASES:
            add_release(config.ARG_TO_GITHUB_RELEASES[name], arg["version"], arg, f"{arg['name']}")

    for img in inv["items"]["container_images"]:
        name = _image_product(img["image"])
        tag = img["tag"]
        component = f"Base image {img['image']}:{tag or '(no tag)'}"
        if not tag or tag == "latest" or "$" in tag:
            out.append(_check("Container Tooling", component, _loc(img), current=tag or "(none)",
                              status="ISSUE" if not ("$" in tag) else "UNVERIFIED",
                              severity="LOW",
                              message="Image tag is not pinned" if "$" not in tag else "Tag uses an unresolved ARG",
                              recommendation="Pin the base image to an explicit version tag."))
            continue
        if name in config.IMAGE_TO_EOL_PRODUCT:
            add_eol(config.IMAGE_TO_EOL_PRODUCT[name], tag.split("-")[0], img, component)
        elif name in config.IMAGE_TO_GITHUB_RELEASES:
            add_release(config.IMAGE_TO_GITHUB_RELEASES[name], tag, img, component)
        else:
            out.append(_check("Container Tooling", component, _loc(img), current=tag, status="SKIPPED",
                              message="No lifecycle source mapped for this image (add it to scanner/config.py)"))
    return out


def check_github_actions(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for a in inv["items"]["github_actions"]:
        groups.setdefault((a["action"], a["ref"]), []).append(a)

    for (action, ref), items in sorted(groups.items()):
        first = items[0]
        locs = ", ".join(_loc(i) for i in items[:3]) + (f" (+{len(items) - 3} more)" if len(items) > 3 else "")
        repo = first["repo"]
        component = f"{action}@{ref}"

        tag, err, url = sources.github_latest_release(repo)
        src = {"name": f"GitHub Releases ({repo})", "url": f"https://github.com/{repo}/releases",
               "fetched_at": sources.fetched_at(url)}
        if re.fullmatch(r"[0-9a-f]{40}", ref):
            out.append(_check("GitHub Actions", component, locs, current=ref[:12], latest=tag or "",
                              status="SKIPPED", message="Pinned to a commit SHA; version lag not evaluated",
                              source=src))
        elif not parse_version(ref):
            out.append(_check("GitHub Actions", component, locs, current=ref, latest=tag or "",
                              status="ISSUE", severity="LOW",
                              message=f"Action is pinned to branch '{ref}', so its behaviour can change without notice",
                              recommendation=f"Pin to a release tag (latest: {tag}) or a commit SHA.", source=src))
        elif not tag:
            out.append(_check("GitHub Actions", component, locs, current=ref, status="UNVERIFIED",
                              message=f"Release lookup failed: {err}", source=src))
        else:
            ct, lt = parse_version(ref), parse_version(tag)
            behind = (lt[0] - ct[0]) if (ct and lt) else 0
            sev = ""
            if behind >= config.ACTION_MAJOR_LAG_MEDIUM:
                sev = "MEDIUM"
            elif behind >= config.ACTION_MAJOR_LAG_LOW:
                sev = "LOW"
            if sev:
                out.append(_check("GitHub Actions", component, locs, current=ref, latest=tag, status="ISSUE",
                                  severity=sev, message=f"{behind} major version(s) behind latest {tag}",
                                  recommendation=f"Update to {action}@v{lt[0]} after reviewing its release notes.",
                                  source=src))
            else:
                out.append(_check("GitHub Actions", component, locs, current=ref, latest=tag, status="OK",
                                  message=f"Latest release is {tag}", source=src))

        runtime, rerr, rurl = sources.action_runtime(repo, first["subpath"], ref)
        rsrc = {"name": f"action.yml ({repo}@{ref})", "url": rurl, "fetched_at": sources.fetched_at(rurl)}
        rcomp = f"{component} runtime"
        if not runtime:
            out.append(_check("GitHub Actions", rcomp, locs, status="UNVERIFIED",
                              message=f"Could not read action runtime: {rerr}", source=rsrc))
        elif runtime.lower().startswith(config.NODE_RUNTIME_PREFIX):
            node_major = runtime[len(config.NODE_RUNTIME_PREFIX):]
            res = evaluate_eol(sources, "nodejs", node_major, today)
            check = _eol_check("GitHub Actions", rcomp, locs, runtime, res,
                               f"Update {action} to a release that runs on a supported Node.js runtime; "
                               f"GitHub forces deprecated runtimes onto newer Node versions.")
            check["message"] = f"Runs on {runtime}: Node.js {check['message']}"
            check["latest"] = ""
            out.append(check)
        else:
            out.append(_check("GitHub Actions", rcomp, locs, current=runtime, status="OK",
                              message=f"'{runtime}' action (no Node.js runtime dependency)", source=rsrc))
    return out


def check_runners(inv, sources, today) -> List[Dict[str, Any]]:
    out = []
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in inv["items"]["runners"]:
        groups.setdefault(r["label"], []).append(r)
    for label, items in sorted(groups.items()):
        locs = ", ".join(_loc(i) for i in items[:3]) + (f" (+{len(items) - 3} more)" if len(items) > 3 else "")
        m = re.match(r"ubuntu-(\d+\.\d+)$", label)
        if label.endswith("-latest"):
            out.append(_check("GitHub Actions", f"Runner {label}", locs, current=label, status="OK",
                              message="Floating label; GitHub moves it to the newest supported image"))
        elif m:
            res = evaluate_eol(sources, "ubuntu", m.group(1), today)
            out.append(_eol_check("GitHub Actions", f"Runner {label}", locs, label, res,
                                  "Move to ubuntu-latest or a newer pinned ubuntu runner; GitHub retires "
                                  "runner images before the OS end of life."))
        else:
            out.append(_check("GitHub Actions", f"Runner {label}", locs, current=label, status="SKIPPED",
                              message="No lifecycle source mapped for this runner label"))
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_lifecycle_checks(inventory: Dict[str, Any], sources: LiveSources,
                         today: Optional[date] = None) -> List[Dict[str, Any]]:
    today = today or date.today()
    k8s = effective_kubernetes_version(inventory)
    k8s_version = k8s["version"] if k8s else None

    checks: List[Dict[str, Any]] = []
    checks += check_kubernetes(inventory, sources, today)
    checks += check_postgres(inventory, sources, today)
    checks += check_vm_images(inventory, sources, today)
    checks += check_providers(inventory, sources, today)
    checks += check_terraform_core(inventory, sources, today)
    checks += check_containers(inventory, sources, today, k8s_version)
    checks += check_github_actions(inventory, sources, today)
    checks += check_runners(inventory, sources, today)
    return checks
