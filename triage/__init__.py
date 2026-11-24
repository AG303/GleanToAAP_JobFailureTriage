"""AAP 2.6 job failure triage agent: AAP MCP server + Glean.

Read-only by design. The bridge only calls read tools on the AAP MCP server
and rejects any tool approval request a Glean agent raises unless the tool is
on an explicit read-only allowlist.
"""

__version__ = "0.1.0"
