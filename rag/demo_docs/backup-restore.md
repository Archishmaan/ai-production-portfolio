---
owner: Data Platform
updated_at: 2026-06-11
notice: Fictional. Harborlight is a made-up company; none of this describes a real system.
---
# Backup and restore runbook

## Backup schedule
Production databases have a full backup every night at 02:00 UTC and continuous log archiving. Backups are kept for 35 days in a second region.
## Recovery targets
The recovery point objective is 5 minutes, so at most five minutes of data can be lost. The recovery time objective is 2 hours.
## Restoring to a point in time
Never restore over the live database. Restore into a new instance, check the row counts, then switch the connection string. The command is hbr db restore with a target timestamp.
## Restore drills
A restore drill runs on the first Monday of each quarter. The team that owns the database checks the result and records how long it took.
