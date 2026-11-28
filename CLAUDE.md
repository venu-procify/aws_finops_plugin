# AWS Cost Auditor: project rules

This repo is a Claude Code **plugin** that audits AWS costs through the AWS
MCP server (`aws-mcp`, registered in `.mcp.json`) and writes one complete
HTML report. Skills live in `skills/`, the entry command in
`commands/cost-audit.md`, and the read-only guard in `hooks/`.

## Hard rules

1. **Read-only, always.** Only `get_*`, `list_*`, `describe_*`, `batch_get_*`
   style calls. Never create, modify, delete, tag, start, stop or invoke
   anything. `hooks/guard-readonly.py` blocks mutating boto3 calls and `aws`
   CLI verbs; do not work around it, and do not add exceptions without
   review.
2. **Verify identity first.** Every audit starts with
   `sts.get_caller_identity()` (skill `aws-auth-setup`). Never hard-code an
   account ID or profile in a skill: the audited account is whatever
   `AWS_AUDIT_PROFILE` resolves to.
3. **Warn before Cost Explorer fan-outs.** Each `ce:Get*` call costs $0.01.
   If a run will issue more than ~10 CE calls, state the estimate and ask.
   Hourly granularity costs extra: always confirm.
4. **Cite the call.** Every reported number names the API call (and
   parameters) that produced it so the user can reproduce it.
5. **Don't invent dollar amounts.** Use Cost Explorer figures or AWS list
   prices labelled "list price, excluding any discount". If something can't
   be priced, say "not estimated".
6. **Skills hold the logic.** Put queries and interpretation in the
   relevant `skills/<name>/SKILL.md`. There are no local scripts or `aws`
   CLI calls; AWS access is through the `aws-mcp` tool only.

## Profile handling

`.mcp.json` uses `${AWS_AUDIT_PROFILE:-Procify-org-Reader}`. To audit a
different account set `AWS_AUDIT_PROFILE` (SSO profiles need
`aws sso login --profile <name>` first) and restart the session.

## Report output

Reports go to `reports/YYYY-MM-DD-aws-cost-audit.html` (+ `.json`), from the
template in `skills/aws-cost-audit/references/report-template.html`. The
directory is gitignored (it contains account IDs and spend).

## Adding or changing a skill

- `skills/<name>/SKILL.md` with YAML frontmatter: `name`, `description`,
  `license`, `metadata`. The description must say what the skill covers and
  when to use it, because it drives auto-invocation.
- Put runnable boto3 snippets in the SKILL.md and keep them read-only,
  paginated, and free of `getattr`/`exec`/`eval` (the guard blocks these).
- Reference material goes in `skills/<name>/references/`.
- Hook changes: re-run the guard against a mutating and a read-only sample
  before committing.

## Licence

MIT, originally by Ar9av (https://github.com/Ar9av/aws-cost-auditor). Keep
the copyright notice in `LICENSE`.
