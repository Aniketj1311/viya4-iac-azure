"""
Static hygiene rules for the IaC Scanner.

Only rules whose verdict cannot go stale live here (insecure flags, hardcoded
credentials, permanently end-of-life interpreters/OS references). Version and
lifecycle verdicts are decided from live data in scanner/lifecycle.py and
scanner/tool_checks.py.
"""

import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Pattern

from scanner.findings import Severity


@dataclass
class Rule:
    """
    A deprecation detection rule.
    
    Attributes:
        id: Unique identifier for the rule
        category: Category (terraform, kubernetes, docker, github-actions, shell)
        title: Short title for findings
        description: Detailed description of the deprecation
        severity: Severity level of matches
        pattern: Compiled regex pattern to match
        file_patterns: List of file glob patterns this rule applies to
        resource_type: Type of resource this rule detects
        current_version: The deprecated version being detected (for context)
        recommended_version: Recommended version to upgrade to
        suggested_fix: How to fix the issue
        documentation_url: URL to documentation
        enabled: Whether the rule is enabled
        extract_version: Optional function to extract version from match
    """
    
    id: str
    category: str
    title: str
    description: str
    severity: Severity
    pattern: Pattern
    file_patterns: List[str] = field(default_factory=list)
    resource_type: str = ""
    current_version: Optional[str] = None
    recommended_version: Optional[str] = None
    suggested_fix: str = ""
    documentation_url: Optional[str] = None
    enabled: bool = True
    extract_version: Optional[Callable[[re.Match], Optional[str]]] = None
    
    def matches(self, content: str) -> List[re.Match]:
        """Find all matches in the content."""
        return list(self.pattern.finditer(content))


def _build_rules() -> List[Rule]:
    """Build and return all deprecation rules."""
    rules: List[Rule] = []
    
    # =========================================================================
    # SHELL SCRIPT RULES
    # =========================================================================
    
    rules.append(Rule(
        id="SHELL001",
        category="shell",
        title="Deprecated apt-key usage",
        description="apt-key is deprecated. Use signed-by option in sources.list instead.",
        severity=Severity.MEDIUM,
        pattern=re.compile(
            r'\bapt-key\s+(?:add|adv|del|export|finger|list|net-update|update)\b',
            re.IGNORECASE
        ),
        file_patterns=["*.sh", "Dockerfile", "*.dockerfile"],
        resource_type="shell_command",
        suggested_fix="Download keys to /usr/share/keyrings/ and use signed-by option in apt sources.",
        documentation_url="https://wiki.debian.org/DebianRepository/UseThirdParty",
    ))
    
    rules.append(Rule(
        id="SHELL002",
        category="shell",
        title="Python 2 interpreter reference",
        description="Python 2 is end-of-life since January 2020.",
        severity=Severity.HIGH,
        pattern=re.compile(
            r'(?:^|\s|/)python2(?:\.7)?(?:\s|$|\'|")',
            re.MULTILINE
        ),
        file_patterns=["*.sh", "Dockerfile", "*.dockerfile", "*.py"],
        resource_type="python_version",
        current_version="python2",
        recommended_version="python3",
        suggested_fix="Migrate to Python 3. Update shebang to #!/usr/bin/env python3.",
        documentation_url="https://www.python.org/doc/sunset-python-2/",
    ))
    
    rules.append(Rule(
        id="SHELL003",
        category="shell",
        title="Python 2 shebang",
        description="Scripts using #!/usr/bin/python2 shebang reference end-of-life Python 2.",
        severity=Severity.HIGH,
        pattern=re.compile(
            r'^#!\s*/usr/bin/(?:env\s+)?python2',
            re.MULTILINE
        ),
        file_patterns=["*.sh", "*.py"],
        resource_type="python_version",
        current_version="python2",
        recommended_version="python3",
        suggested_fix="Update shebang to #!/usr/bin/env python3.",
        documentation_url="https://www.python.org/doc/sunset-python-2/",
    ))
    
    rules.append(Rule(
        id="SHELL004",
        category="shell",
        title="curl with insecure flag",
        description="Using curl -k or --insecure disables certificate verification.",
        severity=Severity.MEDIUM,
        pattern=re.compile(
            r'\bcurl\s+[^|&;]*(?:-k|--insecure)\b',
            re.IGNORECASE
        ),
        file_patterns=["*.sh", "Dockerfile", "*.dockerfile"],
        resource_type="shell_command",
        suggested_fix="Remove -k/--insecure flag and ensure proper certificate verification.",
    ))
    
    rules.append(Rule(
        id="SHELL005",
        category="shell",
        title="wget with no-check-certificate",
        description="Using wget --no-check-certificate disables certificate verification.",
        severity=Severity.MEDIUM,
        pattern=re.compile(
            r'\bwget\s+[^|&;]*--no-check-certificate\b',
            re.IGNORECASE
        ),
        file_patterns=["*.sh", "Dockerfile", "*.dockerfile"],
        resource_type="shell_command",
        suggested_fix="Remove --no-check-certificate flag and ensure proper certificate verification.",
    ))
    
    rules.append(Rule(
        id="SHELL010",
        category="shell",
        title="Reference to CentOS 6 or 7",
        description="CentOS 6 and 7 are end-of-life.",
        severity=Severity.MEDIUM,
        pattern=re.compile(
            r'\bcentos[:\s-]?[67]\b',
            re.IGNORECASE
        ),
        file_patterns=["*.sh", "Dockerfile", "*.dockerfile", "*.yaml", "*.yml"],
        resource_type="os_reference",
        suggested_fix="Migrate to Rocky Linux 9, AlmaLinux 9, or another supported distribution.",
    ))
    
    rules.append(Rule(
        id="SHELL011",
        category="shell",
        title="Reference to Ubuntu 14.04 or 16.04",
        description="Ubuntu 14.04 and 16.04 are end-of-life or approaching EOL.",
        severity=Severity.MEDIUM,
        pattern=re.compile(
            r'\bubuntu[:\s-]?(?:14\.04|16\.04|trusty|xenial)\b',
            re.IGNORECASE
        ),
        file_patterns=["*.sh", "Dockerfile", "*.dockerfile", "*.yaml", "*.yml"],
        resource_type="os_reference",
        suggested_fix="Migrate to Ubuntu 22.04 (Jammy) or Ubuntu 24.04 (Noble).",
    ))
    
    # =========================================================================
    # GENERAL / MISCELLANEOUS RULES
    # =========================================================================
    
    rules.append(Rule(
        id="GEN001",
        category="general",
        title="Hardcoded credentials pattern",
        description="Potential hardcoded password or API key detected.",
        severity=Severity.HIGH,
        pattern=re.compile(
            r'(?:password|api_key|apikey|secret|token)\s*[=:]\s*["\'](?!\s*(?:\$\{\{|\$\{|\$[A-Za-z_]|[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z0-9_.-]+))[^\n"\']{8,}["\']',
            re.IGNORECASE
        ),
        file_patterns=["*.tf", "*.tfvars", "*.yaml", "*.yml", "*.sh", "*.env"],
        resource_type="credentials",
        suggested_fix="Use environment variables, secret management, or Terraform variables for sensitive values.",
    ))
    
    rules.append(Rule(
        id="GEN002",
        category="general",
        title="HTTP URL (not HTTPS)",
        description="Using HTTP instead of HTTPS for downloading resources.",
        severity=Severity.LOW,
        pattern=re.compile(
            r'http://(?!localhost|127\.0\.0\.1|0\.0\.0\.0)',
            re.IGNORECASE
        ),
        file_patterns=["*.tf", "*.yaml", "*.yml", "*.sh", "Dockerfile"],
        resource_type="url",
        suggested_fix="Use HTTPS for secure communication.",
    ))
    
    return rules


# Module-level rule catalog
DEPRECATION_RULES: List[Rule] = _build_rules()


def get_rules_for_category(category: str) -> List[Rule]:
    """Get all rules for a specific category."""
    return [r for r in DEPRECATION_RULES if r.category == category and r.enabled]


def get_rules_for_file(filename: str) -> List[Rule]:
    """Get all rules that apply to a specific filename."""
    import fnmatch
    
    applicable = []
    for rule in DEPRECATION_RULES:
        if not rule.enabled:
            continue
        for pattern in rule.file_patterns:
            if fnmatch.fnmatch(filename, pattern) or fnmatch.fnmatch(filename.lower(), pattern.lower()):
                applicable.append(rule)
                break
    return applicable


def get_rule_by_id(rule_id: str) -> Optional[Rule]:
    """Get a specific rule by its ID."""
    for rule in DEPRECATION_RULES:
        if rule.id == rule_id:
            return rule
    return None
