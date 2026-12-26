---
owner: Data Platform
updated_at: 2026-10-02
notice: Fictional. Harborlight is a made-up company; none of this describes a real system.
---
# Database access policy

## Access levels
There are three levels: read, write and admin. Read is enough for reporting and debugging. Admin is limited to the Data Platform team and is never given to individuals in other teams.
## Requesting production access
Production database access always needs approval from a person on the Data Platform team, even for read-only use. Open a ticket that states the database, the level and the reason. Access is granted for 30 days and then expires by itself.
## Staging access
Staging databases hold synthetic data only. Any engineer can have read or write access to staging without approval. A ticket is still created so that access can be audited.
## Connecting
Connect through the bastion host using a short-lived certificate from the hbr-auth tool. Direct connections from laptops are blocked. Certificates last eight hours.
## Break-glass access
During a SEV1 the incident commander can grant emergency access for four hours. Every break-glass session is recorded and reviewed the next working day.
