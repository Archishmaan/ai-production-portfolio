---
owner: Developer Experience
updated_at: 2026-09-30
notice: Fictional. Harborlight is a made-up company; none of this describes a real system.
---
# Deployment guide

## Release window
The weekly release goes out on Tuesday between 10:00 and 12:00 UTC. Hotfixes can ship at any time with approval from the on-call engineer.
## Canary stage
Every deploy first sends 5 percent of traffic to the new version for 20 minutes. The rollout stops by itself if the error rate is above 1 percent or p95 latency grows by more than 30 percent.
## Undoing a release
Run hbr deploy rollback with the service name to return to the previous version. It takes about three minutes. Database migrations are not reversed, so each migration must work with the previous version of the code.
## Freeze periods
No planned deploys are allowed from 20 December to 2 January. Only SEV1 and SEV2 fixes may ship in a freeze.
