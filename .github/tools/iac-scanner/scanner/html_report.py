"""In-depth HTML report and GitHub job summary for the integrated scan."""

import html
from typing import Any, Dict, List

SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
CATEGORY_ORDER = [
    "AKS / Kubernetes", "Azure PostgreSQL", "VM Images", "Terraform Providers", "Terraform Core",
    "Terraform Deprecations", "Kubernetes APIs", "Container Tooling", "GitHub Actions",
]


def e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _link(url: str, text: str) -> str:
    if not url:
        return e(text)
    return f'<a href="{e(url)}" target="_blank" rel="noopener">{e(text)}</a>'


def _badge(check: Dict[str, Any]) -> str:
    if check["status"] == "ISSUE":
        sev = check["severity"]
        return f'<span class="badge sev-{sev.lower()}">{e(sev)}</span>'
    cls = {"OK": "ok", "UNVERIFIED": "unverified", "SKIPPED": "skipped"}.get(check["status"], "skipped")
    return f'<span class="badge {cls}">{e(check["status"])}</span>'


def _source_cell(src: Dict[str, Any]) -> str:
    if not src:
        return ""
    out = _link(src.get("url", ""), src.get("name", "source"))
    if src.get("fetched_at"):
        out += f'<div class="muted">fetched {e(src["fetched_at"])}</div>'
    return out


def _check_rows(checks: List[Dict[str, Any]], show_category: bool = False) -> str:
    rows = []
    for c in checks:
        sev_attr = c["severity"] if c["status"] == "ISSUE" else c["status"]
        version = e(c["current"])
        if c.get("latest"):
            version += f' <span class="arrow">→</span> {e(c["latest"])}'
        rec = f'<div class="rec">💡 {e(c["recommendation"])}</div>' if c.get("recommendation") and c["status"] == "ISSUE" else ""
        cat = f"<td>{e(c['category'])}</td>" if show_category else ""
        rows.append(f"""
        <tr data-sev="{e(sev_attr)}">
          <td>{_badge(c)}</td>{cat}
          <td><strong>{e(c['component'])}</strong><div class="loc">{e(c['location'])}</div></td>
          <td class="ver">{version}</td>
          <td>{e(c.get('support_end') or '')}</td>
          <td>{e(c['message'])}{rec}</td>
          <td class="src">{_source_cell(c.get('source') or {})}</td>
        </tr>""")
    return "".join(rows)


def _check_table(checks: List[Dict[str, Any]], show_category: bool = False) -> str:
    if not checks:
        return '<p class="empty">Nothing to report.</p>'
    cat_head = "<th>Category</th>" if show_category else ""
    return f"""
    <table class="checks">
      <thead><tr><th>Status</th>{cat_head}<th>Component / Location</th><th>Current → Latest</th>
      <th>Support ends</th><th>Finding</th><th>Source</th></tr></thead>
      <tbody>{_check_rows(checks, show_category)}</tbody>
    </table>"""


def _sort_key(c):
    if c["status"] == "ISSUE":
        return (0, SEVERITIES.index(c["severity"]) if c["severity"] in SEVERITIES else 9)
    return ({"UNVERIFIED": 1, "OK": 2, "SKIPPED": 3}.get(c["status"], 4), 0)


def _manifest_section(m: Dict[str, Any]) -> str:
    if not m:
        return '<p class="empty">azurerm CHANGELOG analysis did not run.</p>'
    s = m.get("summary", {})
    status = s.get("status", "UNKNOWN")
    if status == "UNVERIFIED":
        return f'<p class="warn-box">⚠️ CHANGELOG analysis could not be completed: {e(s.get("error"))}</p>'
    guides = "".join(f"<li>{_link(u, u)}</li>" for u in m.get("references", {}).get("upgrade_guides", []))
    guides_html = f'<div class="note"><strong>Major upgrade guides:</strong><ul>{guides}</ul></div>' if guides else ""
    items = []
    for r in m.get("affected_resources", []):
        entries = "".join(
            f'<li><span class="tag tag-{e(x["severity"].lower())}">{e(x["severity"])}</span> '
            f'<code>{e(x["version"])}</code> <em>{e(x["section"] or "NOTES")}</em> — {e(x["text"].lstrip("* "))}</li>'
            for x in r.get("changelog_entries", [])
        )
        files = ", ".join(r.get("files", []))
        items.append(f"""
        <details class="res">
          <summary><span class="tag tag-{e(r['severity'].lower())}">{e(r['severity'])}</span>
            <code>{e(r['resource_type'])}</code> — {len(r.get('changelog_entries', []))} entries
            <span class="muted">({e(files)})</span></summary>
          <p class="muted">{e(r.get('lifecycle_note') or '')}</p>
          <ul class="entries">{entries}</ul>
        </details>""")
    return f"""
      <div class="kv">
        <div><span>Status</span><strong>{e(status)}</strong></div>
        <div><span>Pinned</span><strong>{e(s.get('current_version'))}</strong></div>
        <div><span>Latest</span><strong>{e(s.get('latest_version'))}</strong></div>
        <div><span>Releases in range</span><strong>{e(s.get('releases_in_range'))}</strong></div>
        <div><span>Breaking</span><strong class="c-critical">{e(s.get('breaking_count'))}</strong></div>
        <div><span>Deprecated</span><strong class="c-medium">{e(s.get('deprecated_count'))}</strong></div>
        <div><span>Changed</span><strong class="c-low">{e(s.get('changed_count'))}</strong></div>
      </div>
      {guides_html}
      {''.join(items) or '<p class="empty">None of the repository resource types appear in the CHANGELOG range.</p>'}
      <p class="muted">Source: {_link(m.get('references', {}).get('changelog', ''), 'azurerm CHANGELOG')}</p>"""


def _validate_section(tv: Dict[str, Any]) -> str:
    if not tv.get("available"):
        return f'<p class="warn-box">⚠️ terraform validate not run: {e(tv.get("reason"))}</p>'
    rows = []
    for r in tv.get("runs", []):
        rows.append(f"<tr><td>{e(r['label'])}</td><td>{e(r['azurerm_version'])}</td><td>{e(r.get('status'))}</td>"
                    f"<td>{e(r.get('error_count', '-'))}</td><td>{e(r.get('warning_count', '-'))}</td></tr>")
    return f"""
      <p>Terraform <code>{e(tv.get('terraform_version'))}</code>; pinned azurerm <code>{e(tv.get('pinned_azurerm'))}</code>,
      latest <code>{e(tv.get('latest_azurerm'))}</code>. Deprecation warnings come from the provider schema itself.</p>
      <table class="mini"><thead><tr><th>Run</th><th>azurerm</th><th>Status</th><th>Errors</th><th>Warnings</th></tr></thead>
      <tbody>{''.join(rows)}</tbody></table>"""


def _hygiene_section(findings: List[Dict[str, Any]]) -> str:
    if not findings:
        return '<p class="empty">✅ No hygiene findings.</p>'
    rows = "".join(
        f'<tr data-sev="{e(f["severity"])}"><td><span class="badge sev-{e(f["severity"].lower())}">{e(f["severity"])}</span></td>'
        f'<td><strong>{e(f["title"])}</strong><div class="loc">{e(f["file"])}:{e(f["line"])}</div></td>'
        f'<td>{e(f["description"])}<div class="rec">💡 {e(f["suggested_fix"])}</div></td>'
        f'<td><code>{e(f.get("rule_id"))}</code></td></tr>'
        for f in findings
    )
    return f"""<table class="checks"><thead><tr><th>Severity</th><th>Issue / Location</th><th>Details</th><th>Rule</th></tr></thead>
      <tbody>{rows}</tbody></table>"""


def _sources_section(log: List[Dict[str, Any]]) -> str:
    rows = "".join(
        f"<tr><td>{'✅' if x['ok'] else '❌'}</td><td>{e(x['source'])}</td><td class='loc'>{_link(x['url'], x['url'])}</td>"
        f"<td>{e(x['fetched_at'])}</td><td>{e(x['error'])}</td></tr>"
        for x in log
    )
    return f"""<table class="mini"><thead><tr><th></th><th>Source</th><th>URL</th><th>Fetched (UTC)</th><th>Error</th></tr></thead>
      <tbody>{rows}</tbody></table>"""


def _inventory_section(inv: Dict[str, Any]) -> str:
    parts = []
    for key, items in inv.get("items", {}).items():
        if not items:
            continue
        cols = list(items[0].keys())
        head = "".join(f"<th>{e(c)}</th>" for c in cols)
        body = "".join("<tr>" + "".join(f"<td>{e(i.get(c))}</td>" for c in cols) + "</tr>" for i in items)
        parts.append(f"<details><summary>{e(key)} ({len(items)})</summary>"
                     f"<table class='mini'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></details>")
    return "".join(parts)


CSS = """
:root{--critical:#c62828;--high:#ef6c00;--medium:#f9a825;--low:#1e88e5;--info:#78909c;--ok:#2e7d32;
--unv:#8e24aa;--bg:#f4f6fa;--card:#fff;--text:#1f2933;--muted:#6b7785;--border:#e3e8ef}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;
background:var(--bg);color:var(--text);line-height:1.5;font-size:14px}
header{background:linear-gradient(135deg,#1a237e,#4a148c);color:#fff;padding:28px 40px}
header h1{margin:0 0 6px;font-size:26px}header .meta{opacity:.9;font-size:13px}
header .meta span{margin-right:18px;white-space:nowrap}
main{max-width:1500px;margin:0 auto;padding:24px 32px 60px}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 20px}nav a{background:var(--card);border:1px solid var(--border);
padding:6px 12px;border-radius:20px;color:var(--text);text-decoration:none;font-size:12px}nav a:hover{border-color:#5c6bc0}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin-bottom:22px}
.card{background:var(--card);border-radius:10px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.08);border-top:4px solid var(--info);cursor:pointer}
.card .n{font-size:30px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.5px}
.card.critical{border-color:var(--critical)}.card.critical .n{color:var(--critical)}
.card.high{border-color:var(--high)}.card.high .n{color:var(--high)}
.card.medium{border-color:var(--medium)}.card.medium .n{color:#b28704}
.card.low{border-color:var(--low)}.card.low .n{color:var(--low)}
.card.ok{border-color:var(--ok)}.card.ok .n{color:var(--ok)}
.card.unverified{border-color:var(--unv)}.card.unverified .n{color:var(--unv)}
.card.active{outline:2px solid #3949ab}
section{background:var(--card);border-radius:10px;padding:20px 24px;margin-bottom:22px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
section h2{margin:0 0 14px;font-size:19px;border-bottom:2px solid var(--border);padding-bottom:8px}
section h3{font-size:15px;margin:18px 0 8px}
table{width:100%;border-collapse:collapse}th,td{padding:8px 10px;border-bottom:1px solid var(--border);text-align:left;vertical-align:top}
th{background:#f7f9fc;font-size:12px;text-transform:uppercase;letter-spacing:.4px;color:var(--muted)}
tr:hover td{background:#fafbfd}
.loc{font-family:Consolas,SFMono-Regular,monospace;font-size:12px;color:var(--muted);word-break:break-all}
.ver{font-family:Consolas,SFMono-Regular,monospace;font-size:12px;white-space:nowrap}.arrow{color:var(--muted)}
.rec{margin-top:6px;color:#1b5e20;font-size:13px}.src{font-size:12px}.muted{color:var(--muted);font-size:12px}
.badge,.tag{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:700;color:#fff;white-space:nowrap}
.sev-critical,.tag-breaking{background:var(--critical)}.sev-high{background:var(--high)}.sev-medium,.tag-deprecated{background:var(--medium);color:#3e2c00}
.sev-low,.tag-changed{background:var(--low)}.sev-info{background:var(--info)}.badge.ok{background:var(--ok)}.badge.unverified{background:var(--unv)}.badge.skipped{background:#b0bec5}
.kv{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:14px}.kv div{background:#f7f9fc;border-radius:8px;padding:10px 14px;min-width:120px}
.kv span{display:block;font-size:11px;color:var(--muted);text-transform:uppercase}.kv strong{font-size:18px}
.c-critical{color:var(--critical)}.c-medium{color:#b28704}.c-low{color:var(--low)}
details{border:1px solid var(--border);border-radius:8px;padding:8px 12px;margin:6px 0;background:#fcfdff}
details summary{cursor:pointer}ul.entries{font-size:13px;margin:8px 0 0 0;padding-left:18px}ul.entries li{margin:4px 0}
.empty{color:var(--muted);text-align:center;padding:18px;background:#f7f9fc;border-radius:8px}
.warn-box{background:#fff8e1;border:1px solid #ffe082;padding:12px;border-radius:8px}
.note{background:#e8eaf6;border-radius:8px;padding:10px 14px;margin:10px 0}
code{background:#eef1f6;padding:1px 5px;border-radius:4px;font-size:12px}
table.mini td,table.mini th{font-size:12px;padding:6px 8px}
footer{text-align:center;color:var(--muted);font-size:12px;margin-top:30px}
.filter-note{font-size:12px;color:var(--muted);margin:-12px 0 16px}
@media print{nav,.filter-note{display:none}section{box-shadow:none;border:1px solid var(--border)}details{display:block}}
"""

JS = """
document.querySelectorAll('.card[data-filter]').forEach(function(card){
  card.addEventListener('click',function(){
    var f=card.getAttribute('data-filter'),active=card.classList.contains('active');
    document.querySelectorAll('.card').forEach(function(c){c.classList.remove('active')});
    document.querySelectorAll('tr[data-sev]').forEach(function(r){
      r.style.display=(active||r.getAttribute('data-sev')===f)?'':'none';});
    if(!active){card.classList.add('active');}
  });
});
"""


def generate_html(report: Dict[str, Any]) -> str:
    checks = report["checks"]
    s = report["summary"]
    issues = sorted([c for c in checks if c["status"] == "ISSUE"], key=_sort_key)
    attention = [c for c in issues if c["severity"] in ("CRITICAL", "HIGH", "MEDIUM")]
    unverified = [c for c in checks if c["status"] in ("UNVERIFIED", "SKIPPED")]

    cats = [c for c in CATEGORY_ORDER if any(x["category"] == c for x in checks)]
    cats += sorted({x["category"] for x in checks} - set(cats))
    cat_sections = []
    for cat in cats:
        cat_checks = sorted([c for c in checks if c["category"] == cat], key=_sort_key)
        n_issue = sum(1 for c in cat_checks if c["status"] == "ISSUE")
        anchor = "cat-" + "".join(ch for ch in cat.lower() if ch.isalnum())
        cat_sections.append((anchor, cat, f"""
      <section id="{anchor}"><h2>{e(cat)} <span class="muted">({len(cat_checks)} checks, {n_issue} issues)</span></h2>
      {_check_table(cat_checks)}</section>"""))

    cards = "".join(
        f'<div class="card {k.lower()}" data-filter="{k}"><div class="n">{s["issues_by_severity"].get(k, 0)}</div>'
        f'<div class="l">{k.title()}</div></div>'
        for k in ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    )
    cards += (f'<div class="card ok" data-filter="OK"><div class="n">{s["ok"]}</div><div class="l">Passed</div></div>'
              f'<div class="card unverified" data-filter="UNVERIFIED"><div class="n">{s["unverified"]}</div>'
              f'<div class="l">Unverified</div></div>')

    nav = "".join(f'<a href="#{a}">{e(t)}</a>' for a, t, _ in cat_sections)
    nav = ('<a href="#attention">Needs attention</a>' + nav +
           '<a href="#validate">terraform validate</a><a href="#changelog">azurerm CHANGELOG</a>'
           '<a href="#hygiene">Hygiene</a><a href="#unverified">Unverified</a><a href="#sources">Data sources</a>'
           '<a href="#inventory">Inventory</a>')

    tfv = report.get("tfvars") or {}
    tfvars_meta = f"<span>tfvars: {e(tfv.get('display_path') or tfv.get('path'))}</span>" if tfv else "<span>tfvars: none (repo defaults)</span>"
    policy = report.get("policy", {})
    policy_items = "".join(f"<li><code>{e(k)}</code> = {e(v)}</li>" for k, v in policy.items())

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IaC Deprecation Report — {e(report.get('target_ref'))}</title><style>{CSS}</style></head>
<body>
<header>
  <h1>🔍 IaC Deprecation &amp; Lifecycle Report</h1>
  <div class="meta"><span>Repository: {e(report.get('repository_name'))}</span><span>Branch: {e(report.get('target_ref'))}</span>
  {tfvars_meta}<span>Generated: {e(report.get('generated_at'))} UTC</span><span>Checks: {s['total_checks']}</span></div>
</header>
<main>
  <div class="cards">{cards}</div>
  <p class="filter-note">Click a card to filter all tables by that status; click again to clear.</p>
  <nav>{nav}</nav>

  <section id="attention"><h2>🚨 Needs attention (Critical / High / Medium)</h2>
  {_check_table(attention, show_category=True) if attention else '<p class="empty">✅ No critical, high or medium issues.</p>'}
  </section>

  {''.join(html_ for _, _, html_ in cat_sections)}

  <section id="validate"><h2>🧪 terraform validate</h2>{_validate_section(report.get('terraform_validate', {}))}</section>
  <section id="changelog"><h2>📋 azurerm CHANGELOG (pinned → latest)</h2>{_manifest_section(report.get('manifest_scanner'))}</section>
  <section id="hygiene"><h2>🧹 Hygiene &amp; security (static rules)</h2>{_hygiene_section(report.get('hygiene_findings', []))}</section>
  <section id="unverified"><h2>❔ Unverified / skipped checks</h2>
  <p class="muted">These checks could not be decided from a live source. Treat them as unknown, not as passed.</p>
  {_check_table(unverified, show_category=True) if unverified else '<p class="empty">All checks were verified against live sources.</p>'}
  </section>
  <section id="sources"><h2>🌐 Data sources used in this run</h2>{_sources_section(report.get('data_sources', []))}</section>
  <section id="inventory"><h2>📦 Detected inventory</h2>{_inventory_section(report.get('inventory', {}))}
  <h3>Severity policy</h3><ul class="muted">{policy_items}</ul></section>
  <footer>Generated by IaC Deprecation Scanner v2 — verdicts are based on live data fetched at scan time.</footer>
</main>
<script>{JS}</script>
</body></html>"""


def generate_job_summary(report: Dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "## 🔍 IaC Deprecation Scan",
        f"**Branch:** `{report.get('target_ref')}` &nbsp; **tfvars:** "
        f"`{(report.get('tfvars') or {}).get('display_path') or 'none'}` &nbsp; **Generated:** {report.get('generated_at')} UTC",
        "",
        "| Critical | High | Medium | Low | Passed | Unverified |",
        "|---|---|---|---|---|---|",
        f"| {s['issues_by_severity'].get('CRITICAL', 0)} | {s['issues_by_severity'].get('HIGH', 0)} | "
        f"{s['issues_by_severity'].get('MEDIUM', 0)} | {s['issues_by_severity'].get('LOW', 0)} | {s['ok']} | {s['unverified']} |",
        "",
    ]
    top = sorted([c for c in report["checks"] if c["status"] == "ISSUE" and c["severity"] in ("CRITICAL", "HIGH")],
                 key=_sort_key)
    if top:
        lines += ["### Critical / High", "", "| Severity | Component | Location | Finding |", "|---|---|---|---|"]
        for c in top[:25]:
            msg = c["message"].replace("|", "\\|")
            lines.append(f"| {c['severity']} | {c['component']} | `{c['location']}` | {msg} |")
    lines += ["", "Download the **iac-deprecation-reports** artifact for the full HTML reports."]
    return "\n".join(lines) + "\n"
