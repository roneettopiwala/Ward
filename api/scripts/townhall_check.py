"""Run a scripted town hall and print the debate, the stance shifts and checks.

    cd api && .venv/bin/python -m scripts.townhall_check [--proposal <id>]

Uses the latest proposal with a full room of reactions unless given one. Three
rounds: a moderator question, a round where the room debates on its own, and a
second question. Prints every turn with who it answered and everyone who
shifted because of it, then a table of stances start -> end. Fails if no one
replies to anyone by name, no one shifts for a named reason, or the room's
spread of views collapses (herding). Costs roughly 15 Sonnet and 200 Haiku
calls.
"""

import argparse
import asyncio
import logging
import statistics
import sys
import uuid

from sqlalchemy import text

from db import create_engine
from services import townhall

QUESTIONS = [
    "What would make this proposal work for you, or what would you change?",
    None,
    "What's one thing someone here said that you hadn't thought about?",
]
MIN_SPREAD_KEPT = 0.6
"""The room's stance spread at the end must be at least this share of the start."""


async def main(proposal: uuid.UUID | None) -> int:
    logging.basicConfig(level=logging.WARNING)
    engine = create_engine()
    async with engine.connect() as conn:
        if proposal is None:
            proposal = (
                await conn.execute(
                    text(
                        "SELECT proposal_id FROM persona_reactions GROUP BY proposal_id "
                        "HAVING count(*) >= 10 ORDER BY max(created_at) DESC LIMIT 1"
                    )
                )
            ).scalar_one()
        hall_id = await townhall.create(conn, proposal)
        hall = await townhall.load(conn, hall_id)
    names = {s.persona_id: s.name for s in hall.seats}
    start = {s.persona_id: s.start_stance for s in hall.seats}
    print(f"proposal {proposal}\ntown hall {hall_id}, {len(hall.seats)} in the room\n")

    replies = named = 0
    shifts: list[tuple[str, str, float]] = []
    last: dict[str, float] = dict(start)
    compromises: list[dict] = []
    for n, question in enumerate(QUESTIONS, 1):
        if question is None:
            print(f"\n== Round {n} · no question, the room debates on its own")
        async for e in townhall.run_round(engine, hall_id, question):
            data = e["data"]
            if e["event"] == "question":
                print(f"\n== Round {data['round']} · Moderator: {data['text']}")
            elif e["event"] == "room":
                share = data["room"]["now"]
                print(f"\n  -- room: {share['support']:.0%} support, {share['oppose']:.0%} oppose")
                c = data["compromise"] or {"points": [], "still_split": []}
                for p in c["points"]:
                    who = ", ".join(names[x] for x in p["speakers"])
                    print(f"  -- could agree: {p['text']}  ({who}; turns {p['from']})")
                for split in c["still_split"]:
                    print(f"  -- still split: {split}")
                compromises.append(c)
            elif e["event"] == "turn":
                replies += 1
                who = names[data["persona_id"]]
                to = f" → {names[data['reply_to']]}" if data["reply_to"] else ""
                named += bool(data["reply_to"])
                print(f"\n  {who}{to} [{data['round']}]: {data['text']}")
                for pid, entry in data["room"].items():
                    delta = entry["stance"] - last[pid]
                    if entry["moved_by"]:
                        shifts.append((names[pid], names[entry["moved_by"]], delta))
                        print(
                            f"      {names[pid]} {delta:+.2f} (moved by "
                            f"{names[entry['moved_by']]}): {entry['reason']}"
                        )
                    last[pid] = entry["stance"]

    print("\nStances, start -> end:")
    for pid, name in names.items():
        print(f"  {name:28} {start[pid]:+.2f} -> {last[pid]:+.2f}  ({last[pid] - start[pid]:+.2f})")
    spread = (statistics.pstdev(start.values()), statistics.pstdev(last.values()))
    print(f"\nreplies {replies}, naming someone {named}; shifts with a named cause {len(shifts)}")
    print(f"stance spread {spread[0]:.2f} -> {spread[1]:.2f}")

    problems = []
    if not named:
        problems.append("no one replied to anyone by name")
    if not shifts:
        problems.append("no one shifted for a named reason")
    if not compromises:
        problems.append("no room summary was written")
    if spread[1] < MIN_SPREAD_KEPT * spread[0]:
        problems.append("the room's views collapsed together (herding)")
    await engine.dispose()
    print("town hall passed" if not problems else "FAILED: " + "; ".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--proposal", type=uuid.UUID)
    sys.exit(asyncio.run(main(parser.parse_args().proposal)))
