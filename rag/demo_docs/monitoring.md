---
owner: SRE
updated_at: 2026-07-18
notice: Fictional. Harborlight is a made-up company; none of this describes a real system.
---
# Monitoring and alerting guide

## Dashboards
Every service has a dashboard with four panels: traffic, errors, latency and saturation. Teams own their dashboards and review them each quarter.
## Alert rules
Page a person only for symptoms that customers feel. Causes such as high CPU go to a ticket, not a page. Each alert links to a runbook.
## Noisy alerts
An alert that fires more than five times in a week without action must be fixed or deleted. Silences last 24 hours at most and need a reason.
## Log retention
Application logs are kept for 30 days and audit logs for 400 days. Never write tokens, passwords or customer content to logs.
## Queue lag
If the metric beacon_queue_lag_seconds stays above 300, scale the Beacon workers to eight replicas. If lag keeps growing, pause the bulk importer.
