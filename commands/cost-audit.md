---
description: Run a complete AWS cost audit through the AWS MCP server and write one HTML report
argument-hint: "[focus areas or required tag keys, optional]"
---

Run the `aws-cost-audit` skill now.

1. Use the `aws-mcp` MCP server only (read-only). If it is not connected,
   follow the troubleshooting steps in `aws-auth-setup` and stop.
2. Confirm the audited account from `sts.get_caller_identity` and show it to
   me before spending anything on Cost Explorer.
3. Show the plan and estimated Cost Explorer charges, then ask me to confirm.
4. Run all stages (snapshot, deep dive, waste, optimizer, data transfer,
   tagging, anomalies) unless my arguments narrow the scope.
5. Write the complete HTML report and the JSON data to `reports/` and give
   me the path and a short headline.

Arguments from me: $ARGUMENTS
