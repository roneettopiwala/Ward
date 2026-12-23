# Phase 11: Town hall

## Goal
Run a moderated town hall about a proposal: the user asks the room a
question, personas answer and respond to each other over a few rounds, and
the user watches who shifts, why, and what compromise emerges, then can apply
that compromise as a new variant of the proposal.

## In scope
- Start a town hall from a finished analysis ("Town hall" in the results
  panel). The room is the personas who reacted to that proposal; a town hall
  belongs to one proposal.
- Rounds (3 by default). Each round:
  - The user, as moderator, asks a question ("Ask the room"), or lets the
    room keep debating among themselves without one ("Next round")
  - About 5 people speak in turn. Personas decide who talks to whom:
    - Raise your hand: after each turn, every persona says whether they want
      to respond and to whom, with how strongly; the next speaker comes from
      the raised hands
    - Direct replies: anyone named or challenged gets the next turn to answer
    - Code keeps the chair: if no hands go up it picks from the most
      affected, every stance and people who haven't spoken yet, and no one
      speaks twice in a row
  - Each speaker sees the question, the discussion so far and their own
    reaction, and can reply to a named person ("replying to Marcus")
  - Everyone in the room, speakers or not, then gives an updated stance with
    a one-line reason, each persona on their own (no shared call, so they
    don't simply agree with each other)
- Room state after each round:
  - Overall sentiment, and the change since the session started
  - Stance shifts per persona since the start, with the reason for the
    latest shift
  - An emerging compromise: a short summary of what the room could agree on,
    written only from what was said (or "no common ground yet")
- Apply as variant: turn the compromise into changes to the proposal
  through the existing refine flow (a child proposal, labelled as a variant
  A, B, C...), then analyze it as usual
- Town hall screen, from the design in docs/design/Ward.pdf: moderator
  question box, a reply thread with stances and "replying to" labels, round
  counter, Next round / Ask the room / Pause / End session, and a side panel
  with Room overall, Stance shifts and Emerging compromise. Speakers' pins on
  the map. Back to results returns to the panel.
- Stream turns to the browser as they're written (server-sent events, as for
  analyses)
- Save town halls and their turns in Postgres, tied to the proposal, and
  reopen them from the saved session
- A check script: run a scripted town hall on a couple of proposals and
  print the thread, the shifts and the compromise, with the checks in Notes

## Out of scope
- Voiced town halls (the persona voices from the voice call feature could
  speak the thread later)
- More than one human in the room
- Personas from outside the proposal's reaction set joining mid-session

## Notes
- This is where Ward becomes truly multi-agent: personas respond to each
  other and can change their minds. Guard against the usual failure modes:
  - Herding: everyone drifting to the same view. Stance changes need a
    reason tied to something specific that was said; check that the room's
    stance spread doesn't collapse after a few rounds.
  - Agreeing with the moderator: the user's question is not an argument.
  - Shifts out of character: stubbornness and openness from the persona's
    profile limit how far they move in one round.
- Same content rules as reactions and calls: facts and numbers only from the
  fact sheet, the persona's impact and what was said in the room; replies are
  1 to 3 sentences; no reputation labels; personas say they are fictional if
  asked.
- The compromise must not invent commitments nobody made. Each point in it
  should trace back to a turn in the thread.
- Cost: a round is about 5 replies plus a stance update per persona (about
  15 small calls) plus one summary. Use the reaction model for replies and
  a faster model for stance updates, and cap rounds per session.

## Done when
On a real proposal, a 3-round town hall produces a readable debate where
personas reply to each other by name, at least one persona shifts stance for
a reason they can point to, the room doesn't collapse to one view, and the
emerging compromise can be applied as a variant that runs through the
normal analysis.
