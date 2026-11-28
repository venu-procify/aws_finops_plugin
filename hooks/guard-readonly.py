#!/usr/bin/env python3
"""PreToolUse guard: keep the AWS cost auditor strictly read-only.

The AWS MCP "run script" tool executes arbitrary boto3 code, so a read-only IAM
profile is the real boundary and this hook is a second layer: it refuses any
call whose script/command contains a mutating AWS API call or a way to hide one.

Reads the hook JSON on stdin. Exit 0 = allow, exit 2 = block (stderr is shown
to Claude). Fails open on malformed input so it never wedges a session, but
never on a match.
"""
import json
import re
import sys

MUTATING_VERBS = (
    "create|delete|put|update|modify|terminate|stop|start|run|attach|detach|"
    "tag|untag|associate|disassociate|revoke|authorize|reboot|release|allocate|"
    "enable|disable|register|deregister|cancel|purge|reset|restore|import|send|"
    "publish|remove|replace|rotate|schedule|execute|apply|accept|reject|deploy|"
    "launch|provision|subscribe|unsubscribe|upload|empty|set|invoke|change|"
    "copy|move|admin"
)

# boto3 client/resource method call: something.create_thing(
BOTO_MUTATION = re.compile(r"\.\s*(?:%s)_[a-z0-9_]+\s*\(" % MUTATING_VERBS)
# Lambda-style bare .invoke(
BOTO_INVOKE = re.compile(r"\.\s*invoke\s*\(")
# Read-only exceptions that happen to start with a mutating verb.
ALLOWED_EXCEPTIONS = re.compile(r"\.\s*start_query\s*\(")
# Ways to build a mutating call dynamically or leave the boto3 sandbox.
ESCAPES = re.compile(
    r"(?<![\w.])(?:exec|eval|compile|__import__|getattr)\s*\("
    r"|\b(?:subprocess|os\.system|os\.popen)\b"
)

# aws CLI: aws [global opts] <service> <verb>-... (Bash tool)
CLI_MUTATION = re.compile(
    r"\baws\b(?:\s+--?\S+(?:\s+(?!-)\S+)?)*\s+[a-z0-9-]+\s+(?:%s)-[a-z0-9-]+"
    % MUTATING_VERBS
)
# aws s3 write-style subcommands have no verb-noun form
S3_WRITE = re.compile(r"\baws\b[^\n;|&]*\bs3\s+(?:rm|mv|cp|sync|rb|mb)\b")


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from strings(v)


def check(tool_name, tool_input):
    text = "\n".join(strings(tool_input))
    if tool_name == "Bash":
        if re.search(r"\baws\b", text) and (
            CLI_MUTATION.search(text) or S3_WRITE.search(text)
        ):
            return "mutating `aws` CLI command"
        return None

    cleaned = ALLOWED_EXCEPTIONS.sub(".read_only_call(", text)
    m = BOTO_MUTATION.search(cleaned) or BOTO_INVOKE.search(cleaned)
    if m:
        return "mutating AWS API call `%s`" % m.group(0).strip()
    m = ESCAPES.search(text)
    if m:
        return "dynamic/escape construct `%s` (could hide a mutating call)" % m.group(0).strip()
    return None


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    reason = check(event.get("tool_name", ""), event.get("tool_input", {}))
    if reason:
        sys.stderr.write(
            "BLOCKED by aws-cost-auditor read-only guard: %s.\n"
            "This plugin only reads from AWS (Describe*/List*/Get*). Rewrite the "
            "call to use read-only APIs, or tell the user the action must be done "
            "outside this audit.\n" % reason
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
