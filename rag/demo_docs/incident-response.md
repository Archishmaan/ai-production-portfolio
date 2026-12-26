---
owner: SRE
updated_at: 2026-09-14
notice: Fictional. Harborlight is a made-up company; none of this describes a real system.
---
# Incident response runbook

## Severity levels
SEV1 means customers cannot use the product or data is at risk. SEV2 means a major feature is degraded for many customers. SEV3 means a minor fault with a workaround. When in doubt, pick the higher severity and lower it later.
## Declaring an incident
Anyone can declare an incident by typing /incident in the #ops-bridge channel. The bot opens a call and pages the on-call engineer. SEV1 pages must be acknowledged within 5 minutes, SEV2 pages within 15 minutes.
## Roles
The incident commander makes decisions and does not debug. The scribe keeps the timeline. The communications lead posts to the status page every 30 minutes during a SEV1.
## Closing an incident
An incident is closed when the service has been stable for one hour. A blameless review document is due within five working days. Every action item needs an owner and a date.
## Last week's incidents
INC-311 was a SEV2: Beacon search returned stale results for 42 minutes after an index job stalled. INC-312 was a SEV3: the nightly export ran twice and sent duplicate emails to 18 internal users. INC-313 was a SEV3: a staging certificate expired and blocked deploys for two hours.
