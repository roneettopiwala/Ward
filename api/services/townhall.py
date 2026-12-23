"""Town halls: a moderated discussion about one proposal among the personas who
reacted to it.

A round is a few turns. In each turn one persona speaks (the reaction model),
then everyone else listens, each on their own (a fast model): they update
their stance, say who moved them, and raise a hand to respond, possibly to
someone in particular. The next speaker comes from those hands, and anyone
named by the last speaker gets to answer first; code only chairs (no one
speaks twice in a row, and quiet rooms fall back to the most affected and a
mix of views).

Guards against the usual multi-agent failures: a stance shift over
SHIFT_NEEDS_A_NAME must name the person whose point caused it, and how far a
persona can move in one round is capped by their openness and stubbornness, so
rooms don't drift into agreement with each other or with the moderator.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from services import llm, parse, personas, proposals, reactions, talk
from services.catalog import Part
from settings import get_settings

log = logging.getLogger(__name__)

TURNS_PER_ROUND = 5
MAX_ROUNDS = 6
LISTEN_PARALLEL = 8
DISCUSSION_SHOWN = 24
"""Turns a speaker sees; older ones drop off in long town halls."""
RECENT_SHOWN = 6
"""Turns a listener sees."""
SHIFT_NEEDS_A_NAME = 0.1
MAX_TURNS_EACH = 2
"""Turns one persona can take in a round."""
MAX_EXCHANGE = 2
"""Back-and-forth turns between the same two people before others get the floor."""
HAND_SCORE = {"high": 2.0, "low": 1.0, "none": 0.0}


class NotFound(Exception):
    pass


class RoundError(Exception):
    pass


# ---------------------------------------------------------------- state


class Seat(BaseModel):
    """One persona's place in the room and where they stand now."""

    persona_id: str
    name: str
    age: int
    role: str
    tagline: str
    distance_m: float
    start_stance: float
    stance: float
    reason: str


class RoomEntry(BaseModel):
    stance: float
    reason: str
    moved_by: str | None = None
    """Persona id of whoever moved them this turn."""
    hand: Literal["high", "low", "none"] = "none"
    to: str | None = None
    """Persona id they want to answer."""


class TurnOut(BaseModel):
    round: int
    seq: int
    kind: Literal["question", "reply"]
    persona_id: str | None = None
    reply_to: str | None = None
    text: str
    room: dict[str, RoomEntry] | None = None


class Share(BaseModel):
    support: float
    oppose: float
    neutral: float


class Shift(BaseModel):
    persona_id: str
    name: str
    start: float
    now: float
    change: float
    reason: str
    """Why they stand where they do now."""
    moved_by: str | None = None
    """Persona id of whoever moved them most recently."""


class RoomState(BaseModel):
    """Where the room stands, computed in code from the saved stances."""

    start: Share
    now: Share
    shifts: list[Shift]
    """Everyone, biggest change first."""


class Point(BaseModel):
    text: str = Field(min_length=3, max_length=200)
    from_: list[int] = Field(alias="from", min_length=1)
    """Turn seqs it comes from."""
    speakers: list[str] = []
    """Persona ids behind it, filled in code."""

    model_config = {"populate_by_name": True, "serialize_by_alias": True}


class Compromise(BaseModel):
    round: int = 0
    points: list[Point] = Field(default=[], max_length=4)
    still_split: list[str] = Field(default=[], max_length=3)


class TownHall(BaseModel):
    id: str
    proposal_id: str
    seats: list[Seat]
    turns: list[TurnOut]
    rounds: int
    max_rounds: int = MAX_ROUNDS
    room: RoomState
    compromise: Compromise | None = None


async def create(conn: AsyncConnection, proposal_id: uuid.UUID) -> uuid.UUID:
    """A town hall for a proposal; the room is everyone who reacted, nearest first."""
    rows = (await _reactions(conn, proposal_id)).keys()
    if not rows:
        raise NotFound("proposal")
    townhall_id = uuid.uuid4()
    await conn.execute(
        text("INSERT INTO townhalls (id, proposal_id, persona_ids) VALUES (:id, :p, :ids)"),
        {"id": townhall_id, "p": proposal_id, "ids": [uuid.UUID(r) for r in rows]},
    )
    await conn.commit()
    return townhall_id


async def _reactions(conn: AsyncConnection, proposal_id: uuid.UUID) -> dict[str, Any]:
    rows = await conn.execute(
        text(
            """
            SELECT DISTINCT ON (persona_id) persona_id, stance, reasons,
                   coalesce((raw->'card'->>'distance_m')::float, 0) AS distance_m
            FROM persona_reactions WHERE proposal_id = :p
            ORDER BY persona_id, created_at DESC
            """
        ),
        {"p": proposal_id},
    )
    return {str(r.persona_id): r for r in sorted(rows, key=lambda r: r.distance_m)}


async def load(conn: AsyncConnection, townhall_id: uuid.UUID) -> TownHall:
    head = (
        await conn.execute(
            text("SELECT proposal_id, persona_ids FROM townhalls WHERE id = :id"),
            {"id": townhall_id},
        )
    ).one_or_none()
    if head is None:
        raise NotFound("townhall")
    reacted = await _reactions(conn, head.proposal_id)
    turns = [
        TurnOut(
            round=r.round,
            seq=r.seq,
            kind=r.kind,
            persona_id=str(r.persona_id) if r.persona_id else None,
            reply_to=str(r.reply_to) if r.reply_to else None,
            text=r.text,
            room={k: RoomEntry.model_validate(v) for k, v in r.room.items()} if r.room else None,
        )
        for r in await conn.execute(
            text(
                "SELECT round, seq, kind, persona_id, reply_to, text, room "
                "FROM townhall_turns WHERE townhall_id = :id ORDER BY seq"
            ),
            {"id": townhall_id},
        )
    ]
    latest = next((t.room for t in reversed(turns) if t.room), {})
    seats = []
    for pid in map(str, head.persona_ids):
        p = await _persona(conn, pid)
        r = reacted.get(pid)
        if p is None or r is None:
            continue
        now = latest.get(pid)
        seats.append(
            Seat(
                persona_id=pid,
                name=p.name,
                age=p.age,
                role=p.role,
                tagline=p.traits.get("tagline", p.occupation),
                distance_m=r.distance_m,
                start_stance=r.stance,
                stance=now.stance if now else r.stance,
                reason=now.reason if now else "; ".join(r.reasons or []),
            )
        )
    saved = (
        await conn.execute(
            text(
                "SELECT round, compromise FROM townhall_rounds WHERE townhall_id = :id "
                "ORDER BY round DESC LIMIT 1"
            ),
            {"id": townhall_id},
        )
    ).one_or_none()
    return TownHall(
        id=str(townhall_id),
        proposal_id=str(head.proposal_id),
        seats=seats,
        turns=turns,
        rounds=max((t.round for t in turns), default=0),
        room=room_state(seats, turns),
        compromise=Compromise.model_validate({**saved.compromise, "round": saved.round})
        if saved
        else None,
    )


def _share(stances: list[float]) -> Share:
    n = max(1, len(stances))
    labels = [reactions.stance_label(x) for x in stances]
    return Share(
        support=round(labels.count("supports") / n, 3),
        oppose=round(labels.count("opposes") / n, 3),
        neutral=round(labels.count("neutral") / n, 3),
    )


def room_state(seats: list[Seat], turns: list[TurnOut]) -> RoomState:
    moved_by: dict[str, str] = {}
    for t in turns:
        for pid, entry in (t.room or {}).items():
            if entry.moved_by:
                moved_by[pid] = entry.moved_by
    shifts = [
        Shift(
            persona_id=s.persona_id,
            name=s.name,
            start=s.start_stance,
            now=s.stance,
            change=round(s.stance - s.start_stance, 3),
            reason=s.reason,
            moved_by=moved_by.get(s.persona_id),
        )
        for s in seats
    ]
    shifts.sort(key=lambda x: -abs(x.change))
    return RoomState(
        start=_share([s.start_stance for s in seats]),
        now=_share([s.stance for s in seats]),
        shifts=shifts,
    )


async def _persona(conn: AsyncConnection, pid: str) -> Any:
    return await personas.get(conn, uuid.UUID(pid))


# ---------------------------------------------------------------- one round


class _Speech(BaseModel):
    reply_to: str | None = None
    text: str = Field(min_length=1, max_length=600)


class _Listen(BaseModel):
    stance: float = Field(ge=-1, le=1)
    reason: str = Field(min_length=3, max_length=300)
    moved_by: str | None = None
    hand: Literal["high", "low", "none"]
    to: str | None = None


class Room:
    """A town hall in progress: its seats, contexts and discussion."""

    def __init__(self, hall: TownHall, contexts: dict[str, talk.Talk]) -> None:
        self.hall = hall
        self.contexts = contexts
        self.seats = {s.persona_id: s for s in hall.seats if s.persona_id in contexts}
        self.turns = list(hall.turns)
        self.hands: dict[str, RoomEntry] = {}
        # Where everyone stood when this round began: how far anyone can move is
        # capped per round, so many small nudges can't add up to a landslide.
        self.round_start = {pid: seat.stance for pid, seat in self.seats.items()}
        self.spoken: dict[str, int] = {}
        for t in self.turns:
            if t.kind == "reply" and t.persona_id:
                self.spoken[t.persona_id] = self.spoken.get(t.persona_id, 0) + 1

    # names <-> ids

    def by_name(self, name: str | None, exclude: str | None = None) -> str | None:
        if not name:
            return None
        name = name.strip().lower()
        for pid, s in self.seats.items():
            if pid != exclude and (s.name.lower() == name or s.name.split()[0].lower() == name):
                return pid
        return None

    def name(self, pid: str | None) -> str | None:
        return self.seats[pid].name if pid in self.seats else None

    def discussion(self, last: int) -> list[dict[str, Any]]:
        out = []
        for t in self.turns[-last:]:
            entry: dict[str, Any] = {
                "speaker": "Moderator" if t.kind == "question" else self.name(t.persona_id),
                "text": t.text,
            }
            if t.reply_to:
                entry["replying_to"] = self.name(t.reply_to)
            out.append(entry)
        return out

    def said(self) -> str:
        return " ".join(t.text for t in self.turns)

    # choosing who speaks

    def next_speaker(self, round_: int, named: str | None) -> str:
        replies = [t for t in self.turns if t.kind == "reply"]
        last = replies[-1].persona_id if replies else None
        this_round = [t.persona_id for t in replies if t.round == round_]
        # Nobody speaks more than MAX_TURNS_EACH times a round, or twice in a row.
        candidates = [
            pid for pid in self.seats if pid != last and this_round.count(pid) < MAX_TURNS_EACH
        ] or [pid for pid in self.seats if pid != last]
        # Someone named or asked answers next, unless the two of them have already
        # gone back and forth: then others get the floor.
        if named in candidates and _exchange(replies, named, last) < MAX_EXCHANGE:
            return named
        last_stance = self.seats[last].stance if last in self.seats else 0.0
        order = list(self.seats)  # nearest first

        def score(pid: str) -> float:
            seat = self.seats[pid]
            hand = self.hands.get(pid)
            s = HAND_SCORE[hand.hand] if hand else 0.0
            if hand and hand.to and hand.to == last:
                s += 0.5  # they want to answer what was just said
            if pid not in this_round:
                s += 0.6
            if not self.spoken.get(pid):
                s += 0.6  # not heard from yet at all
            if last and (seat.stance > 0) != (last_stance > 0):
                s += 0.4  # keep both sides heard
            s -= 0.3 * self.spoken.get(pid, 0)
            s += 0.3 * (1 - order.index(pid) / max(1, len(order)))  # most affected
            return s

        return max(candidates, key=score)

    # speaking and listening

    async def speak(
        self, pid: str, round_: int, question: str | None, asked_by: str | None
    ) -> TurnOut:
        ctx = self.contexts[pid]
        seat = self.seats[pid]
        payload = {
            **ctx.payload,
            "your_stance_now": {"stance": round(seat.stance, 2), "why": seat.reason},
            "room": [
                {
                    "name": s.name,
                    "age": s.age,
                    "who": s.tagline,
                    "stance": reactions.stance_label(s.stance),
                }
                for p, s in self.seats.items()
                if p != pid
            ],
            "question": question,
            "discussion": self.discussion(DISCUSSION_SHOWN),
        }
        if asked_by:
            payload["you_were_asked_by"] = self.name(asked_by)
        allowed = ctx.allowed_text + " " + self.said()

        def check(r: _Speech) -> list[str]:
            found = talk.problems(r.text, allowed, ctx.references)
            if r.reply_to and not self.by_name(r.reply_to, exclude=pid):
                found.append(
                    f'reply_to "{r.reply_to}" is not someone else in the room; use a name '
                    "from room, or null"
                )
            return found

        speech, model = await llm.complete_json(
            system=llm.prompt("townhall_speak"),
            user=json.dumps(payload, ensure_ascii=False, indent=1),
            schema=_Speech,
            check=check,
            model=get_settings().reaction_model,
            max_tokens=2000,
            timeout_s=45,
        )
        return TurnOut(
            round=round_,
            seq=len(self.turns),
            kind="reply",
            persona_id=pid,
            reply_to=self.by_name(speech.reply_to, exclude=pid),
            text=speech.text.strip(),
        )

    async def listen(self, pid: str, question: str | None) -> RoomEntry:
        ctx = self.contexts[pid]
        seat = self.seats[pid]
        p = ctx.persona
        openness = float(p.traits.get("openness") or 0.5)
        speakers = {t.persona_id for t in self.turns[-RECENT_SHOWN:] if t.persona_id}
        payload = {
            "you": {**reactions.profile(p), "stubbornness": p.stubbornness},
            "how_it_affects_you": ctx.payload.get("how_it_affects_you", []),
            "your_reaction": ctx.payload["your_reaction"],
            "your_stance_now": {"stance": round(seat.stance, 2), "why": seat.reason},
            "question": question,
            "recent_discussion": self.discussion(RECENT_SHOWN),
        }
        allowed = ctx.allowed_text + " " + self.said()

        def check(r: _Listen) -> list[str]:
            found = talk.problems(r.reason, allowed, ctx.references)
            moved = self.by_name(r.moved_by, exclude=pid)
            if abs(r.stance - seat.stance) > SHIFT_NEEDS_A_NAME and moved not in speakers:
                found.append(
                    "your stance moved by more than 0.1: set moved_by to the name of the "
                    "person in recent_discussion whose point moved you, or keep your stance"
                )
            if r.to and not self.by_name(r.to, exclude=pid):
                found.append(f'"to": "{r.to}" is not someone else in the room; use a name or null')
            return found

        heard, _ = await llm.complete_json(
            system=llm.prompt("townhall_listen"),
            user=json.dumps(payload, ensure_ascii=False, indent=1),
            schema=_Listen,
            check=check,
            model=get_settings().parse_model,
            max_tokens=2000,
            timeout_s=30,
        )
        # How far one round can move someone follows their openness and stubbornness.
        cap = 0.1 + 0.4 * openness * (1 - p.stubbornness)
        base = self.round_start[pid]
        stance = max(base - cap, min(base + cap, heard.stance))
        moved = self.by_name(heard.moved_by, exclude=pid)
        return RoomEntry(
            stance=round(stance, 3),
            reason=heard.reason.strip(),
            moved_by=moved if abs(stance - seat.stance) > SHIFT_NEEDS_A_NAME else None,
            hand=heard.hand,
            to=self.by_name(heard.to, exclude=pid),
        )

    async def listen_all(self, speaker: str, question: str | None) -> dict[str, RoomEntry]:
        gate = asyncio.Semaphore(LISTEN_PARALLEL)

        async def one(pid: str) -> tuple[str, RoomEntry]:
            seat = self.seats[pid]
            same = RoomEntry(stance=seat.stance, reason=seat.reason)
            if pid == speaker:
                return pid, same
            async with gate:
                try:
                    return pid, await self.listen(pid, question)
                except llm.LLMError:
                    log.warning("town hall: %s didn't give a valid update", seat.name)
                    return pid, same

        return dict(await asyncio.gather(*(one(pid) for pid in self.seats)))


async def run_round(
    engine: AsyncEngine, townhall_id: uuid.UUID, question: str | None
) -> AsyncIterator[dict[str, Any]]:
    """Run one round, yielding events: question, speaking, turn, room, round_done."""
    async with engine.connect() as conn:
        hall = await load(conn, townhall_id)
        if hall.rounds >= MAX_ROUNDS:
            raise RoundError(f"A town hall has at most {MAX_ROUNDS} rounds.")
        contexts = {}
        for seat in hall.seats:
            try:
                contexts[seat.persona_id] = await talk.load(
                    conn, uuid.UUID(hall.proposal_id), uuid.UUID(seat.persona_id)
                )
            except talk.NotFound:
                continue
    room = Room(hall, contexts)
    if len(room.seats) < 2:
        raise RoundError("A town hall needs at least two people in the room.")
    round_ = hall.rounds + 1
    question = (question or "").strip() or None
    named: str | None = None

    if question:
        turn = TurnOut(round=round_, seq=len(room.turns), kind="question", text=question)
        await _save(engine, townhall_id, turn, None)
        room.turns.append(turn)
        yield {"event": "question", "data": turn.model_dump()}
        named = next(
            (pid for pid, s in room.seats.items() if s.name.split()[0].lower() in question.lower()),
            None,
        )

    for _ in range(TURNS_PER_ROUND):
        pid = room.next_speaker(round_, named)
        yield {"event": "speaking", "data": {"persona_id": pid}}
        try:
            turn = await room.speak(pid, round_, question, asked_by=_asker(room, pid))
        except llm.LLMError:
            log.warning("town hall: %s couldn't speak", room.seats[pid].name)
            room.spoken[pid] = room.spoken.get(pid, 0) + 1
            named = None
            continue
        room.turns.append(turn)
        room.spoken[pid] = room.spoken.get(pid, 0) + 1
        heard = await room.listen_all(pid, question)
        for p, entry in heard.items():
            room.seats[p].stance = entry.stance
            room.seats[p].reason = entry.reason
        room.hands = heard
        turn.room = heard
        await _save(engine, townhall_id, turn, get_settings().reaction_model)
        named = turn.reply_to
        yield {"event": "turn", "data": turn.model_dump()}

    async with engine.connect() as conn:
        hall = await load(conn, townhall_id)
    try:
        compromise = await find_compromise(room, hall, round_)
        await _save_compromise(engine, townhall_id, compromise)
        hall.compromise = compromise
    except llm.LLMError:
        log.warning("town hall: no compromise summary for round %d", round_)
    yield {
        "event": "room",
        "data": {
            "room": hall.room.model_dump(),
            "compromise": hall.compromise.model_dump() if hall.compromise else None,
        },
    }
    yield {"event": "round_done", "data": {"round": round_}}


class _Compromise(BaseModel):
    points: list[Point] = Field(default=[], max_length=4)
    still_split: list[str] = Field(default=[], max_length=3)


async def find_compromise(room: Room, hall: TownHall, round_: int) -> Compromise:
    """What the room could agree on: each point traced to turns by 2+ speakers."""
    replies = {t.seq: t for t in room.turns if t.kind == "reply"}
    thread = [
        {
            "seq": t.seq,
            "speaker": "Moderator" if t.kind == "question" else room.name(t.persona_id),
            **({"replying_to": room.name(t.reply_to)} if t.reply_to else {}),
            "text": t.text,
        }
        for t in room.turns
    ]
    any_ctx = next(iter(room.contexts.values()))
    payload: dict[str, Any] = {
        "proposal": any_ctx.payload.get("proposal"),
        "room": [
            {"name": s.name, "stance": round(s.stance, 2), "why": s.reason}
            for s in room.seats.values()
        ],
        "thread": thread,
    }
    if hall.compromise:
        payload["previous"] = hall.compromise.model_dump(exclude={"round"})
    said = " ".join(t.text for t in room.turns)
    allowed = {float(n.replace(",", "")) for n in talk.NUMBER.findall(said)}

    def check(r: _Compromise) -> list[str]:
        found = []
        for p in r.points:
            bad = [n for n in p.from_ if n not in replies]
            if bad:
                found.append(f'"{p.text}": from {bad} are not seq numbers of replies in thread')
                continue
            if len({replies[n].persona_id for n in p.from_}) < 2:
                found.append(
                    f'"{p.text}" comes from only one speaker; a point needs two or more, '
                    "or leave it out"
                )
            stray = [
                n for n in talk.NUMBER.findall(p.text) if float(n.replace(",", "")) not in allowed
            ]
            if stray:
                found.append(f'"{p.text}" uses numbers {stray} nobody said; leave them out')
        return found

    result, _ = await llm.complete_json(
        system=llm.prompt("townhall_compromise"),
        user=json.dumps(payload, ensure_ascii=False, indent=1),
        schema=_Compromise,
        check=check,
        model=get_settings().reaction_model,
        max_tokens=2000,
        timeout_s=60,
    )
    for p in result.points:
        p.speakers = list(dict.fromkeys(replies[n].persona_id for n in p.from_))
    return Compromise(round=round_, points=result.points, still_split=result.still_split)


async def _save_compromise(engine: AsyncEngine, townhall_id: uuid.UUID, c: Compromise) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO townhall_rounds (townhall_id, round, compromise, model)
                VALUES (:th, :round, CAST(:c AS jsonb), :model)
                ON CONFLICT (townhall_id, round) DO UPDATE SET compromise = excluded.compromise
                """
            ),
            {
                "th": townhall_id,
                "round": c.round,
                "c": json.dumps(c.model_dump(exclude={"round"})),
                "model": get_settings().reaction_model,
            },
        )


def _exchange(replies: list[TurnOut], a: str | None, b: str | None) -> int:
    """How many of the latest replies went back and forth between a and b."""
    n = 0
    for t in reversed(replies):
        if t.persona_id not in (a, b):
            break
        n += 1
    return n


def _asker(room: Room, pid: str) -> str | None:
    """Who addressed this persona in the last reply, if anyone."""
    last = next((t for t in reversed(room.turns) if t.kind == "reply"), None)
    return last.persona_id if last and last.reply_to == pid else None


async def _save(engine: AsyncEngine, townhall_id: uuid.UUID, t: TurnOut, model: str | None) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO townhall_turns
                    (townhall_id, round, seq, kind, persona_id, reply_to, text, room, model)
                VALUES (:th, :round, :seq, :kind, :persona, :reply_to, :text,
                        CAST(:room AS jsonb), :model)
                """
            ),
            {
                "th": townhall_id,
                "round": t.round,
                "seq": t.seq,
                "kind": t.kind,
                "persona": uuid.UUID(t.persona_id) if t.persona_id else None,
                "reply_to": uuid.UUID(t.reply_to) if t.reply_to else None,
                "text": t.text,
                "room": json.dumps({k: v.model_dump() for k, v in t.room.items()})
                if t.room
                else None,
                "model": model,
            },
        )


# ---------------------------------------------------------------- apply as variant


class Variant(BaseModel):
    """A revised proposal from the room's compromise, ready to preview and analyze."""

    parts: list[Part]
    commitments: list[str]
    build_change: str | None
    """What was asked of the parts, in words; null when only commitments changed."""
    assumptions: list[str] = []
    note: str | None = None
    """Why a build change couldn't be applied, if it couldn't."""


class _Commitment(BaseModel):
    text: str = Field(min_length=3, max_length=200)
    point: int


class _Variant(BaseModel):
    build_change: str | None = Field(default=None, max_length=300)
    commitments: list[_Commitment] = Field(default=[], max_length=6)


async def variant(conn: AsyncConnection, townhall_id: uuid.UUID) -> Variant:
    hall = await load(conn, townhall_id)
    if not hall.compromise or not hall.compromise.points:
        raise RoundError("The room hasn't agreed on anything yet.")
    stored = await proposals.get(conn, uuid.UUID(hall.proposal_id))
    if stored is None:
        raise NotFound("proposal")
    parts = stored.proposal.parts()
    existing = stored.proposal.commitments
    points = [p.text for p in hall.compromise.points]
    payload: dict[str, Any] = {
        "current_proposal": [p.model_dump() for p in parts],
        "compromise": [{"point": i, "text": t} for i, t in enumerate(points)],
    }
    if existing:
        payload["existing_commitments"] = existing
    allowed = json.dumps(payload, ensure_ascii=False)
    allowed_numbers = {float(n.replace(",", "")) for n in talk.NUMBER.findall(allowed)}

    def check(r: _Variant) -> list[str]:
        found = []
        for c in r.commitments:
            if not 0 <= c.point < len(points):
                found.append(f'"{c.text}": point {c.point} is not a compromise point number')
            stray = [
                n
                for n in talk.NUMBER.findall(c.text)
                if float(n.replace(",", "")) not in allowed_numbers
            ]
            if stray:
                found.append(f'"{c.text}" uses numbers {stray} that are not in the compromise')
        return found

    result, _ = await llm.complete_json(
        system=llm.prompt("townhall_variant"),
        user=json.dumps(payload, ensure_ascii=False, indent=1),
        schema=_Variant,
        check=check,
        model=get_settings().reaction_model,
        max_tokens=2000,
        timeout_s=60,
    )
    commitments = list(dict.fromkeys(c.text.strip() for c in result.commitments))[:6]
    out = Variant(parts=parts, commitments=commitments, build_change=result.build_change)
    if result.build_change:
        try:
            parsed = await parse.parse(
                parse.ParseRequest(
                    prompt=result.build_change[:500],
                    geometry_type=stored.proposal.geometry.get("type", "Polygon"),
                    current=parts,
                )
            )
        except llm.LLMError:
            parsed = None
        if parsed and parsed.parts:
            out.parts = parsed.parts
            out.assumptions = parsed.assumptions
        else:
            out.note = (
                parsed.clarification
                if parsed and parsed.clarification
                else "Couldn't apply the building change; edit the parts to add it."
            )
    return out
