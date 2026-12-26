---
owner: Security
updated_at: 2026-08-21
notice: Fictional. Harborlight is a made-up company; none of this describes a real system.
---
# API key rotation runbook

## Schedule
Service API keys are rotated every 90 days. Keys that may have leaked are rotated at once, whatever their age.
## Before you start
Key rotation needs an approved ticket first. The ticket names the service, its owner and the time window. Do not rotate keys during the weekly release window on Tuesdays.
## Rotation steps
Create the new key in Keysmith and mark it as pending. Deploy the new key next to the old one so that both work. Wait until the old key shows no traffic for 24 hours. Then revoke the old key and close the ticket.
## Rolling back
If error code KS-4012 appears after a rotation, the service is still sending a revoked key. Restore the old key from Keysmith within the 72 hour recovery period, then redeploy.
## Leaked keys
Report a leaked secret in #security-urgent. Revoke it first and investigate second. Removing the commit from Git is not enough, because copies may already exist.
