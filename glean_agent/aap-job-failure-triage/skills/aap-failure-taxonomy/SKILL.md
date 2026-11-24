---
name: aap-failure-taxonomy
description: Classifies failed Ansible Automation Platform job output into one of 13 failure categories with severity, likely owner, first-response steps and search keywords. Use after reading job events and stdout, before searching company knowledge.
---

# AAP failure taxonomy

Match the evidence (failed events, `job_explanation`, `result_traceback`, stdout tail) against the signals below. When several match, prefer the most specific category; `module_failure` is the catch-all.

| Category | Signals | Severity | Likely owner | Retry safe? |
|---|---|---|---|---|
| ee_image_pull | ImagePullBackOff, ErrImagePull, Failed to pull image, manifest unknown | high | Platform | After image/credential fixed |
| pod_or_capacity | Insufficient cpu/memory, FailedScheduling, OOMKilled, Receptor detail, Error creating pod | high | Platform | Yes, once capacity is available |
| timeout | Job terminated due to timeout, Timeout waiting for privilege escalation, async did not complete | medium | App team | Yes, if host is healthy |
| unreachable | UNREACHABLE!, Failed to connect to the host via ssh, No route to host, Connection refused | high | Infrastructure | Yes, on failed hosts only after connectivity restored |
| auth | Permission denied (publickey), Authentication failure, Host key verification failed | high | Security / IAM | No, until credential fixed |
| become | Missing sudo password, not in the sudoers file, Incorrect sudo password | medium | Infrastructure | No, until sudo fixed |
| missing_content | couldn't resolve module/action, role was not found, No module named | medium | Automation content | No, rebuild EE or fix requirements |
| syntax_vars | is undefined, AnsibleUndefinedVariable, Syntax Error while loading YAML, template error | medium | App team | No, fix code or vars |
| vault | Decryption failed, no vault secrets found | medium | Automation content | No, attach Vault credential |
| python_interpreter | /usr/bin/python: not found, interpreter discovery, MODULE FAILURE with python | low | Infrastructure | No, set ansible_python_interpreter |
| disk_full | No space left on device, Errno 28, Disk quota exceeded | medium | Infrastructure | After cleanup |
| network_dns | Name or service not known, Could not resolve host, CERTIFICATE_VERIFY_FAILED, Proxy Error | medium | Network | Yes, once resolved |
| permission | Permission denied (not publickey), Operation not permitted, 403 Forbidden | low | App team | No |
| module_failure | FAILED!, non-zero return code, MODULE FAILURE | low | App team | Depends on msg |

Confidence: high when three or more distinct signals match, medium for two, low for one or for `module_failure`.

Search keywords per category: use the category name in plain words plus the template name, for example "ssh unreachable Prod - Patch RHEL9 runbook".
