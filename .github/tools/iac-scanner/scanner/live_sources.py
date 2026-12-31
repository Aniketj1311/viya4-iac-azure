"""Live lifecycle and release data sources.

Every network call goes through LiveSources so the report can show exactly
which sources were reached, when, and which failed. There is no fallback to
bundled data: when a source cannot be reached, the dependent checks are
reported as UNVERIFIED.
"""

import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_TIMEOUT = 30
_USER_AGENT = "iac-deprecation-scanner/2.0"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_version(raw: str) -> Optional[Tuple[int, ...]]:
    """Return a numeric version tuple from strings like 'v4.2.1', 'azure-cli-2.70.0', '~>3.1'."""
    if not raw:
        return None
    m = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(raw))
    if not m:
        return None
    return tuple(int(g) for g in m.groups() if g is not None)


class LiveSources:
    """Memoized HTTP access to public lifecycle APIs with a fetch log."""

    def __init__(self, github_token: Optional[str] = None):
        self.github_token = github_token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        self._cache: Dict[str, Tuple[bool, Any, str]] = {}
        self.fetch_log: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    def _request(self, url: str, label: str, as_json: bool) -> Tuple[bool, Any, str]:
        key = f"{'json' if as_json else 'text'}:{url}"
        if key in self._cache:
            return self._cache[key]

        headers = {"User-Agent": _USER_AGENT}
        if self.github_token and url.startswith("https://api.github.com/"):
            headers["Authorization"] = f"Bearer {self.github_token}"
            headers["Accept"] = "application/vnd.github+json"

        fetched_at = utc_now_iso()
        try:
            with urlopen(Request(url, headers=headers), timeout=_TIMEOUT) as resp:
                body = resp.read().decode("utf-8")
            data = json.loads(body) if as_json else body
            result = (True, data, "")
        except HTTPError as e:
            result = (False, None, f"HTTP {e.code}")
        except Exception as e:  # network, DNS, JSON errors
            result = (False, None, f"{type(e).__name__}: {e}")

        self._cache[key] = result
        self.fetch_log.append({
            "source": label,
            "url": url,
            "ok": result[0],
            "error": result[2],
            "fetched_at": fetched_at,
        })
        return result

    def get_json(self, url: str, label: str) -> Tuple[bool, Any, str]:
        return self._request(url, label, as_json=True)

    def get_text(self, url: str, label: str) -> Tuple[bool, Any, str]:
        return self._request(url, label, as_json=False)

    def fetched_at(self, url: str) -> str:
        for entry in self.fetch_log:
            if entry["url"] == url:
                return entry["fetched_at"]
        return ""

    # ------------------------------------------------------------------
    # endoflife.date
    # ------------------------------------------------------------------

    @staticmethod
    def eol_api_url(product: str) -> str:
        return f"https://endoflife.date/api/{product}.json"

    def eol_cycles(self, product: str) -> Tuple[Optional[List[Dict[str, Any]]], str]:
        ok, data, err = self.get_json(self.eol_api_url(product), f"endoflife.date: {product}")
        if not ok or not isinstance(data, list):
            return None, err or "unexpected response"
        return data, ""

    # ------------------------------------------------------------------
    # Terraform Registry
    # ------------------------------------------------------------------

    @staticmethod
    def registry_url(namespace: str, name: str) -> str:
        return f"https://registry.terraform.io/v1/providers/{namespace}/{name}"

    def registry_latest(self, namespace: str, name: str) -> Tuple[Optional[str], str]:
        ok, data, err = self.get_json(self.registry_url(namespace, name), f"Terraform Registry: {namespace}/{name}")
        if not ok or not isinstance(data, dict) or not data.get("version"):
            return None, err or "no version in response"
        return data["version"], ""

    # ------------------------------------------------------------------
    # GitHub
    # ------------------------------------------------------------------

    @staticmethod
    def github_release_url(repo: str) -> str:
        return f"https://api.github.com/repos/{repo}/releases/latest"

    def github_latest_release(self, repo: str) -> Tuple[Optional[str], str, str]:
        """Return (tag, error, url). Falls back to the highest semver tag when a repo has no releases."""
        url = self.github_release_url(repo)
        ok, data, err = self.get_json(url, f"GitHub Releases: {repo}")
        if ok and isinstance(data, dict) and data.get("tag_name"):
            return data["tag_name"], "", url

        tags_url = f"https://api.github.com/repos/{repo}/tags?per_page=100"
        ok, tags, err2 = self.get_json(tags_url, f"GitHub Tags: {repo}")
        if ok and isinstance(tags, list):
            versions = [(parse_version(t.get("name", "")), t.get("name")) for t in tags]
            versions = [v for v in versions if v[0] and re.match(r"^v?\d", v[1] or "")]
            if versions:
                versions.sort(key=lambda v: v[0], reverse=True)
                return versions[0][1], "", tags_url
        return None, err or err2 or "no releases or tags", url

    def action_runtime(self, repo: str, subpath: str, ref: str) -> Tuple[Optional[str], str, str]:
        """Return (runs.using value, error, url) from an action's action.yml at the given ref."""
        base = f"https://raw.githubusercontent.com/{repo}/{ref}"
        if subpath:
            base += f"/{subpath}"
        last_err = ""
        for fname in ("action.yml", "action.yaml"):
            url = f"{base}/{fname}"
            log_len = len(self.fetch_log)
            ok, text, err = self.get_text(url, f"action metadata: {repo}@{ref}")
            if ok and text:
                # action.yml/action.yaml are alternatives; drop the expected 404 for the other name.
                self.fetch_log = [x for x in self.fetch_log[:log_len] if not (x["url"].startswith(base) and not x["ok"])] \
                    + self.fetch_log[log_len:]
                m = re.search(r"^\s+using:\s*['\"]?([\w.-]+)", text, re.MULTILINE)
                if m:
                    return m.group(1), "", url
                return None, "runs.using not found", url
            last_err = err
        return None, last_err or "action.yml not found", f"{base}/action.yml"
