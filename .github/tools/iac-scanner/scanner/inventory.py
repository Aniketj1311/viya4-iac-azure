"""Repository inventory: detect where versions live in the IaC code.

This module never decides whether something is outdated. It only records
what is used and where (file + line), so lifecycle.py can judge it against
live data.
"""

import os
import re
from typing import Any, Dict, List, Optional

SKIP_DIRS = {
    ".git", ".terraform", ".terragrunt-cache", "node_modules", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
    "target", "vendor",
}


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _rel(path: str, root: str) -> str:
    return os.path.relpath(path, root).replace("\\", "/")


def iter_repo_files(repo_root: str):
    for root, dirs, files in os.walk(repo_root):
        rel_root = _rel(root, repo_root)
        if rel_root.startswith(".github/tools"):
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield os.path.join(root, name)


def _find_block(text: str, start: int) -> str:
    """Return the text of a brace block whose opening '{' is at/after start."""
    open_pos = text.find("{", start)
    if open_pos < 0:
        return ""
    depth = 0
    for i in range(open_pos, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_pos + 1:i]
    return text[open_pos + 1:]


# ---------------------------------------------------------------------------
# Terraform
# ---------------------------------------------------------------------------

def _terraform_items(rel: str, text: str, inv: Dict[str, List[Dict[str, Any]]]) -> None:
    for m in re.finditer(r"required_providers\s*\{", text):
        block_start = m.end() - 1
        block = _find_block(text, block_start)
        for e in re.finditer(r"(\w+)\s*=\s*\{([^{}]*)\}", block):
            body = e.group(2)
            src = re.search(r'source\s*=\s*"([^"]+)"', body)
            ver = re.search(r'version\s*=\s*"([^"]+)"', body)
            if not src:
                continue
            pos = block_start + 1 + e.start()
            inv["providers"].append({
                "name": e.group(1),
                "source": src.group(1),
                "constraint": ver.group(1) if ver else "",
                "file": rel,
                "line": _line_of(text, pos),
            })

    for m in re.finditer(r'required_version\s*=\s*"([^"]+)"', text):
        inv["terraform_required_version"].append({
            "constraint": m.group(1), "file": rel, "line": _line_of(text, m.start()),
        })

    for m in re.finditer(r'variable\s+"kubernetes_version"\s*\{', text):
        block = _find_block(text, m.end() - 1)
        d = re.search(r'default\s*=\s*"([^"]+)"', block)
        if d:
            pos = m.end() + block.find(d.group(0))
            inv["kubernetes_versions"].append({
                "version": d.group(1), "file": rel, "line": _line_of(text, pos),
                "origin": "default" if "/" not in rel else "module_default",
            })

    for m in re.finditer(r'\bserver_version\s*=\s*"?(\d+(?:\.\d+)?)"?', text):
        inv["postgres_versions"].append({
            "version": m.group(1), "file": rel, "line": _line_of(text, m.start()),
            "origin": "default",
        })

    # Ubuntu VM marketplace images (offer names carry the codename, SKUs carry the version)
    current_var = ""
    for lineno, line in enumerate(text.splitlines(), start=1):
        vm = re.match(r'\s*variable\s+"([^"]+)"', line)
        if vm:
            current_var = vm.group(1)
        for s in re.findall(r'"([^"$]+)"', line):
            low = s.lower()
            if re.match(r"^(0001-com-ubuntu|ubuntu-server|ubuntu-\d)", low):
                inv["vm_images"].append({
                    "value": s, "kind": "offer", "file": rel, "line": lineno,
                    "version_hint": _ubuntu_version_from_sku(s),
                })
            elif ("sku" in line.lower() or "sku" in current_var.lower()) and re.search(r"\d\d_\d\d", s):
                inv["vm_images"].append({
                    "value": s, "kind": "sku", "file": rel, "line": lineno,
                    "version_hint": _ubuntu_version_from_sku(s),
                })


def _ubuntu_version_from_sku(value: str) -> Optional[str]:
    m = re.search(r"(\d\d)[_.](\d\d)", value)
    return f"{m.group(1)}.{m.group(2)}" if m else None


def _tfvars_items(rel: str, text: str, inv: Dict[str, List[Dict[str, Any]]], origin: str) -> None:
    for m in re.finditer(r'^\s*kubernetes_version\s*=\s*"([^"]+)"', text, re.MULTILINE):
        inv["kubernetes_versions"].append({
            "version": m.group(1), "file": rel, "line": _line_of(text, m.start()), "origin": origin,
        })
    for m in re.finditer(r'\bserver_version\s*=\s*"?(\d+(?:\.\d+)?)"?', text):
        inv["postgres_versions"].append({
            "version": m.group(1), "file": rel, "line": _line_of(text, m.start()), "origin": origin,
        })


# ---------------------------------------------------------------------------
# Dockerfiles
# ---------------------------------------------------------------------------

def _split_image(ref: str):
    ref = ref.split("@", 1)[0]
    last_slash = ref.rfind("/")
    colon = ref.rfind(":")
    if colon > last_slash:
        return ref[:colon], ref[colon + 1:]
    return ref, ""


def _dockerfile_items(rel: str, text: str, inv: Dict[str, List[Dict[str, Any]]]) -> None:
    args: Dict[str, str] = {}
    aliases = set()
    for lineno, line in enumerate(text.splitlines(), start=1):
        a = re.match(r"\s*ARG\s+(\w+)(?:=(\S+))?", line, re.IGNORECASE)
        if a:
            name, default = a.group(1), (a.group(2) or "").strip("\"'")
            if default:
                args[name] = default
                inv["dockerfile_args"].append({"name": name, "version": default, "file": rel, "line": lineno})
            continue
        f = re.match(r"\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line, re.IGNORECASE)
        if f:
            raw = f.group(1)
            resolved = re.sub(r"\$\{?(\w+)\}?", lambda m: args.get(m.group(1), m.group(0)), raw)
            if f.group(2):
                aliases.add(f.group(2).lower())
            if resolved.lower() in aliases or resolved.lower() == "scratch":
                continue
            image, tag = _split_image(resolved)
            inv["container_images"].append({
                "image": image, "tag": tag, "raw": raw, "file": rel, "line": lineno,
            })


# ---------------------------------------------------------------------------
# GitHub Actions
# ---------------------------------------------------------------------------

def _workflow_items(rel: str, text: str, inv: Dict[str, List[Dict[str, Any]]]) -> None:
    for m in re.finditer(r'^\s*-?\s*uses:\s*["\']?([^\s"\'#]+)', text, re.MULTILINE):
        ref = m.group(1)
        if ref.startswith("./") or ref.startswith("docker://") or "@" not in ref:
            continue
        path, version = ref.rsplit("@", 1)
        parts = path.split("/")
        if len(parts) < 2:
            continue
        inv["github_actions"].append({
            "action": path,
            "repo": "/".join(parts[:2]),
            "subpath": "/".join(parts[2:]),
            "ref": version,
            "file": rel,
            "line": _line_of(text, m.start(1)),
        })
    for m in re.finditer(r'^\s*runs-on:\s*["\']?([\w.-]+)', text, re.MULTILINE):
        inv["runners"].append({"label": m.group(1), "file": rel, "line": _line_of(text, m.start(1))})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_inventory(repo_root: str, tfvars_path: Optional[str] = None) -> Dict[str, Any]:
    inv: Dict[str, List[Dict[str, Any]]] = {
        "providers": [],
        "terraform_required_version": [],
        "kubernetes_versions": [],
        "postgres_versions": [],
        "vm_images": [],
        "dockerfile_args": [],
        "container_images": [],
        "github_actions": [],
        "runners": [],
    }

    for path in iter_repo_files(repo_root):
        rel = _rel(path, repo_root)
        name = os.path.basename(path)
        try:
            if name.endswith(".tf"):
                _terraform_items(rel, _read(path), inv)
            elif name.endswith(".tfvars"):
                origin = "example" if rel.startswith("examples/") else "repo_tfvars"
                _tfvars_items(rel, _read(path), inv, origin)
            elif name.startswith("Dockerfile") or name.lower().endswith(".dockerfile"):
                _dockerfile_items(rel, _read(path), inv)
            elif rel.startswith(".github/") and name.endswith((".yml", ".yaml")):
                _workflow_items(rel, _read(path), inv)
        except OSError:
            continue

    tfvars_info = None
    if tfvars_path:
        text = _read(tfvars_path)
        label = f"[tfvars input] {os.path.basename(tfvars_path)}"
        before_k8s = len(inv["kubernetes_versions"])
        before_pg = len(inv["postgres_versions"])
        _tfvars_items(label, text, inv, "tfvars_input")
        tfvars_info = {
            "path": tfvars_path,
            "kubernetes_version_found": len(inv["kubernetes_versions"]) > before_k8s,
            "postgres_version_found": len(inv["postgres_versions"]) > before_pg,
        }

    return {"items": inv, "tfvars": tfvars_info}


def effective_kubernetes_version(inventory: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """tfvars input value wins over the repo default."""
    versions = inventory["items"]["kubernetes_versions"]
    for origin in ("tfvars_input", "default"):
        for v in versions:
            if v["origin"] == origin:
                return v
    return None
