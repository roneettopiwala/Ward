"""Talking with a persona about a proposal they reacted to.

The persona gets what they had when they reacted (the fact sheet, their personal
impact, their neighbourhood card, the residents' comments they were shown) plus
their own reaction, and answers the latest turn of a spoken conversation. The
reply is checked like a reaction (no numbers from nowhere, no copied comments)
and kept short enough to be spoken.
"""

import json
import time
import uuid
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from services import llm, personas, proposals, reactions, retrieval
from services.context import ContextCard
from services.pros_cons import NUMBER
from settings import get_settings

MAX_TURNS = 30
"""Turns of history sent with a message; a call that runs longer drops the oldest."""
MAX_SENTENCES = 3
MAX_WORDS = 48
"""A little above the prompt's 35, so only clear overruns are retried."""


class Turn(BaseModel):
    speaker: Literal["them", "you"]
    """`them` is the person talking; `you` is the persona."""
    text: str = Field(min_length=1, max_length=1000)


class TalkRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    history: list[Turn] = Field(default=[], max_length=200)


class TalkReply(BaseModel):
    reply: str
    model: str
    latency_ms: int


class _Reply(BaseModel):
    reply: str = Field(min_length=1, max_length=600)


class NotFound(Exception):
    pass


class Talk(BaseModel):
    """Everything a persona knows when talking about one proposal."""

    persona: personas.Persona
    payload: dict
    allowed_text: str
    """Text whose numbers the persona may repeat."""
    references: list[retrieval.Reference]


async def load(conn: AsyncConnection, proposal_id: uuid.UUID, persona_id: uuid.UUID) -> Talk:
    """The persona's context for this proposal; NotFound if they didn't react to it."""
    stored = await proposals.get(conn, proposal_id)
    if stored is None or stored.fact_sheet is None:
        raise NotFound("proposal")
    row = (
        await conn.execute(
            text(
                "SELECT stance, reasons, quote, raw FROM persona_reactions "
                "WHERE proposal_id = :p AND persona_id = :q ORDER BY created_at DESC LIMIT 1"
            ),
            {"p": proposal_id, "q": persona_id},
        )
    ).one_or_none()
    persona = await personas.get(conn, persona_id)
    if row is None or persona is None:
        raise NotFound("persona")

    sheet = stored.fact_sheet
    raw = row.raw or {}
    payload: dict = {
        "you": reactions.profile(persona),
        "proposal": {
            "type": sheet.type_label,
            "site": sheet.site_name,
            "parts_bottom_to_top": [p.model_dump() for p in sheet.parts] or sheet.params,
            "impact_radius_m": sheet.impact_radius_m,
            **({"commitments": sheet.commitments} if sheet.commitments else {}),
        },
        "your_reaction": {
            "stance": round(row.stance, 2),
            "reasons": row.reasons,
            "quote": row.quote,
        },
        "how_it_affects_you": (raw.get("impact") or {}).get("bullets", []),
        "facts": [f"{f.label}: {f.display}" for f in sheet.facts],
    }
    card = next(
        (c for c in stored.context or [] if c.get("neighbourhood_id") == persona.neighbourhood_id),
        None,
    )
    if card:
        payload["your_neighbourhood"] = ContextCard.model_validate(card).for_prompt()
    # As in reactions: numbers about other sites aren't the persona's to repeat.
    allowed = json.dumps(
        {**payload, "your_neighbourhood": {**payload.get("your_neighbourhood", {}),
                                           "recent_proposals": []}},
        ensure_ascii=False,
    )  # fmt: skip
    references = await _references(conn, raw.get("references", []), persona)
    if references:
        payload["what_neighbours_have_said"] = [
            {"comment": r.text, "from": r.where, "feeling": r.stance} for r in references
        ]
    return Talk(persona=persona, payload=payload, allowed_text=allowed, references=references)


async def _references(
    conn: AsyncConnection, ids: list[str], p: personas.Persona
) -> list[retrieval.Reference]:
    """The residents' comments the persona was shown when they reacted, in that order."""
    if not ids:
        return []
    rows = {
        r.id: r
        for r in await conn.execute(
            text("SELECT id, text, stance, neighbourhood_id FROM comments WHERE id = ANY(:ids)"),
            {"ids": ids},
        )
    }
    return [
        retrieval.Reference(
            id=r.id,
            text=r.text,
            stance=r.stance,
            where="your neighbourhood" if r.neighbourhood_id == p.neighbourhood_id else "nearby",
        )
        for i in ids
        if (r := rows.get(i))
    ]


def problems(reply: str, allowed_text: str, references: list[retrieval.Reference]) -> list[str]:
    found = []
    sentences = len(reactions.SENTENCE_END.findall(reply.strip())) or 1
    if sentences > MAX_SENTENCES:
        found.append(f"the reply has {sentences} sentences; use at most {MAX_SENTENCES}")
    if len(reply.split()) > MAX_WORDS:
        found.append("the reply is too long to say in one turn; keep it under 35 words, one point")
    if run := retrieval.copied(reply, references):
        found.append(
            f'the reply repeats "{run}" from what_neighbours_have_said; use your own words'
        )
    allowed = {float(n.replace(",", "")) for n in NUMBER.findall(allowed_text)}
    stray = [n for n in NUMBER.findall(reply) if float(n.replace(",", "")) not in allowed]
    if stray:
        found.append(
            f"the reply uses numbers {stray} that are not in your facts, your profile or what "
            "they said; use only those numbers, or none"
        )
    if any(c in reply for c in "*#[]()") or "\n" in reply.strip():
        found.append("this is spoken: no lists, formatting, brackets or line breaks")
    return found


async def reply(talk: Talk, request: TalkRequest) -> TalkReply:
    """The persona's answer to the latest message."""
    history = [*request.history[-MAX_TURNS:], Turn(speaker="them", text=request.message)]
    payload = {**talk.payload, "conversation": [t.model_dump() for t in history]}
    # Numbers the person said may be repeated back.
    allowed = talk.allowed_text + " " + " ".join(t.text for t in history if t.speaker == "them")
    started = time.monotonic()
    result, model = await llm.complete_json(
        system=llm.prompt("persona_talk"),
        user=json.dumps(payload, ensure_ascii=False, indent=1),
        schema=_Reply,
        check=lambda r: problems(r.reply, allowed, talk.references),
        model=get_settings().reaction_model,
        max_tokens=2000,
        timeout_s=30,
    )
    return TalkReply(
        reply=result.reply.strip(),
        model=model,
        latency_ms=round((time.monotonic() - started) * 1000),
    )
