"""Create the demo teams. Safe to run on every start."""
import asyncio
import os

from .store import Store

#        name          budget  rpm  key variable
TEAMS = [("demo-team", 1.00, 600, "DEMO_TEAM_KEY"),
         ("tiny-budget-team", 0.02, 60, "TINY_TEAM_KEY"),   # runs out within a few calls
         ("rag-service", 5.00, 600, "RAG_TEAM_KEY"),
         ("agents-service", 5.00, 600, "AGENTS_TEAM_KEY")]


async def main():
    store = Store(os.environ["DATABASE_URL"])
    await store.open()
    for name, budget, rpm, var in TEAMS:
        team = await store.upsert_team(name, budget, rpm)
        if key := os.getenv(var):
            await store.issue_key(team["id"], key)
    await store.close()
    print("seeded", [t[0] for t in TEAMS])


asyncio.run(main())
