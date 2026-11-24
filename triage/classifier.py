"""Deterministic failure classifier for AAP job output.

Runs before any LLM call so every report carries a reproducible category,
evidence lines and a first-response runbook, and so the Glean query is
specific ("UNREACHABLE ssh timeout rhel9 prod") rather than a raw log dump.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: str           # high | medium | low
    owner: str              # team most likely to own the fix
    patterns: tuple
    likely_cause: str
    remediation: tuple
    glean_terms: str
    transient: bool = False  # safe-to-retry candidate (recommendation only)


RULES: List[Rule] = [
    Rule("ee_image_pull", "Execution environment image pull failure", "high", "Platform",
         (r"ImagePullBackOff", r"ErrImagePull", r"Failed to pull image", r"manifest unknown",
          r"unauthorized: authentication required", r"pull access denied"),
         "The container group / execution node could not pull the EE image (registry auth, tag missing, or network).",
         ("Check the EE image tag exists in Private Automation Hub or registry.redhat.io.",
          "Verify the EE pull credential and the image pull secret in the AAP namespace.",
          "On OpenShift: oc get events -n <aap-ns> --field-selector reason=Failed."),
         "execution environment image pull failed ImagePullBackOff AAP"),
    Rule("pod_or_capacity", "Job pod could not be scheduled or was evicted", "high", "Platform",
         (r"Insufficient (cpu|memory)", r"FailedScheduling", r"OOMKilled", r"pod .* (evicted|deleted)",
          r"Receptor detail", r"Job terminated due to error", r"Error creating pod"),
         "Container group pod failed to schedule, was OOM-killed, or receptor lost the work unit.",
         ("Check namespace quotas and node capacity for the container group.",
          "Raise pod spec memory limits for the instance group if OOMKilled.",
          "Review receptor/automation-job pod events in the AAP namespace."),
         "AAP container group pod OOMKilled FailedScheduling receptor", True),
    Rule("timeout", "Job or task timeout", "medium", "App team",
         (r"Job terminated due to timeout", r"timed out waiting", r"Timeout \(\d+s\) waiting for privilege escalation",
          r"async task did not complete within", r"command timed out"),
         "A job-template timeout, async limit or remote command exceeded its time budget.",
         ("Compare runtime with previous successful runs of this template.",
          "Increase the job template timeout only after confirming the host is healthy.",
          "Use async/poll for long-running tasks."),
         "ansible job timeout privilege escalation async", True),
    Rule("unreachable", "Host unreachable (SSH / WinRM connectivity)", "high", "Infrastructure",
         (r"UNREACHABLE!", r"Failed to connect to the host via ssh", r"Connection timed out during banner exchange",
          r"No route to host", r"Connection refused", r"ntlm: .*connection", r"winrm.*(timed out|refused)"),
         "The control node could not open a connection to the managed host (host down, firewall, DNS, or SSH daemon).",
         ("Confirm the host is up and reachable from the execution node on port 22/5986.",
          "Check recent firewall or security group changes.",
          "Retry only the failed hosts with --limit once connectivity is restored."),
         "ansible UNREACHABLE failed to connect via ssh host", True),
    Rule("auth", "Authentication failure to managed host", "high", "Security / IAM",
         (r"Permission denied \(publickey", r"Authentication failure", r"Invalid/incorrect password",
          r"Host key verification failed", r"kerberos.*(error|failed)", r"401 Unauthorized"),
         "Machine credential rejected (wrong key/password, rotated secret, expired Kerberos ticket, or host key changed).",
         ("Verify the machine credential attached to the template and when it was last rotated.",
          "Check the account is not locked or expired on the target.",
          "For host key changes, confirm the rebuild was expected before updating known_hosts."),
         "machine credential permission denied publickey rotated"),
    Rule("become", "Privilege escalation (become/sudo) failure", "medium", "Infrastructure",
         (r"Missing sudo password", r"sudo: a password is required", r"Incorrect sudo password",
          r"is not in the sudoers file", r"privilege escalation", r"become.*failed"),
         "become is enabled but the account lacks sudo rights or the become password is missing/wrong.",
         ("Check the sudoers entry for the automation account on the failed hosts.",
          "Confirm the credential provides a become password if NOPASSWD is not configured."),
         "ansible become sudo password missing sudoers automation account"),
    Rule("missing_content", "Missing collection, role or module", "medium", "Automation content",
         (r"couldn't resolve module/action", r"the role '.*' was not found", r"ERROR! no action detected",
          r"unable to find .* collection", r"ModuleNotFoundError", r"No module named",
          r"Failed to import the required Python library"),
         "The EE or project is missing a collection, role or Python dependency the playbook uses.",
         ("Check collections/requirements.yml in the project and the last project sync.",
          "Confirm the EE includes the collection and Python deps (ansible-navigator images --details).",
          "Rebuild the EE with ansible-builder if a dependency was added."),
         "ansible couldn't resolve module collection execution environment requirements"),
    Rule("syntax_vars", "Playbook syntax or undefined variable", "medium", "App team",
         (r"is undefined", r"AnsibleUndefinedVariable", r"Syntax Error while loading YAML",
          r"ERROR! .* is not a valid attribute", r"template error while templating string",
          r"conflicting action statements", r"The conditional check .* failed"),
         "A variable is missing from inventory/survey/extra_vars, or a recent commit introduced invalid YAML/Jinja.",
         ("Diff the project revision used by this job against the last successful run (scm_revision).",
          "Check survey answers and inventory group_vars for the missing variable.",
          "Run ansible-lint / --syntax-check in CI before merge."),
         "ansible variable is undefined template error playbook"),
    Rule("vault", "Ansible Vault decryption failure", "medium", "Automation content",
         (r"Decryption failed", r"Attempting to decrypt but no vault secrets found", r"vault password"),
         "Vault-encrypted content was used without a matching Vault credential on the template.",
         ("Attach the correct Vault credential (matching vault-id) to the job template.",),
         "ansible vault decryption failed vault credential job template"),
    Rule("python_interpreter", "Python interpreter problem on target", "low", "Infrastructure",
         (r"/usr/bin/python: not found", r"No such file or directory: b?'?/usr/bin/python",
          r"interpreter discovery", r"MODULE FAILURE.*python", r"SyntaxError: invalid syntax"),
         "The target has no compatible Python or ansible_python_interpreter points to the wrong path.",
         ("Set ansible_python_interpreter (for example /usr/bin/python3) for the affected group.",
          "Confirm python3 is installed on the image used to build the host."),
         "ansible_python_interpreter not found module failure python3"),
    Rule("disk_full", "Disk full on target or execution node", "medium", "Infrastructure",
         (r"No space left on device", r"Disk quota exceeded", r"\[Errno 28\]"),
         "A filesystem on the target (often /tmp or /var) or on the execution node is full.",
         ("Check df -h on the failed hosts and the execution node.",
          "Clean /tmp/.ansible and old job artifacts; extend the volume if recurring."),
         "no space left on device ansible tmp"),
    Rule("network_dns", "Network, proxy or DNS failure from the task", "medium", "Network",
         (r"Name or service not known", r"Temporary failure in name resolution", r"Could not resolve host",
          r"certificate verify failed", r"SSL: CERTIFICATE_VERIFY_FAILED", r"Proxy Error", r"Connection reset by peer",
          r"Status code was -1"),
         "A task calling a repo, API or URL failed on DNS, TLS trust or proxy.",
         ("Check DNS and proxy settings in the EE and on the target.",
          "For TLS, confirm the CA bundle in the EE includes the internal CA."),
         "ansible name resolution certificate verify failed proxy uri", True),
    Rule("permission", "File or API permission denied on target", "low", "App team",
         (r"Permission denied(?! \(publickey)", r"Operation not permitted", r"403 Forbidden", r"AccessDenied"),
         "The task ran but the account lacks permission on a file, service or remote API.",
         ("Check ownership/SELinux context of the path, or the API role of the service account.",)
         , "ansible permission denied operation not permitted"),
    Rule("module_failure", "Task / module returned failed", "low", "App team",
         (r"fatal: \[.*\]: FAILED!", r"\"failed\": true", r"non-zero return code", r"MODULE FAILURE"),
         "A task failed with a module-specific error; see evidence for the message.",
         ("Read the module msg/stderr in the evidence and reproduce with -vvv in a non-prod inventory.",),
         "ansible task failed non-zero return code"),
]

_COMPILED = [(r, [re.compile(p, re.I) for p in r.patterns]) for r in RULES]


@dataclass
class Classification:
    rule: Optional[Rule]
    score: int
    evidence: List[str] = field(default_factory=list)
    secondary: List[str] = field(default_factory=list)

    @property
    def category(self) -> str:
        return self.rule.id if self.rule else "unknown"

    @property
    def title(self) -> str:
        return self.rule.title if self.rule else "Unclassified failure"

    @property
    def confidence(self) -> str:
        if not self.rule:
            return "low"
        if self.rule.id == "module_failure":
            return "low"
        return "high" if self.score >= 3 else "medium" if self.score >= 2 else "low"


def classify(text: str, max_evidence: int = 6) -> Classification:
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    scored = []
    for rule, pats in _COMPILED:
        hits: List[str] = []
        score = 0
        for pat in pats:
            matched = [ln for ln in lines if pat.search(ln)]
            if matched:
                score += 1 + min(len(matched), 3) // 2
                for ln in matched:
                    if ln not in hits:
                        hits.append(ln[:400])
        if score:
            scored.append((score, rule, hits))
    if not scored:
        return Classification(None, 0, lines[-max_evidence:])
    # Specific rules outrank the generic module_failure catch-all on ties.
    order = {r.id: i for i, r in enumerate(RULES)}
    scored.sort(key=lambda s: (-(s[0] if s[1].id != "module_failure" else s[0] - 2), order[s[1].id]))
    best_score, best, hits = scored[0]
    return Classification(best, best_score, hits[:max_evidence],
                          [r.id for _, r, _ in scored[1:4]])
