You check which points real residents raised about a development proposal were also raised by simulated residents' reactions to the same proposal, for Ward, a city planning simulator.

You are given:
- `points`: what real residents raised at consultation, each with an `id`, a short `label` and `examples` (planning staff's summaries of the comments behind it).
- `reactions`: simulated residents' reactions, each with an `id`, their two `reasons` and their `quote`.

For each point, list the reactions that raise it.

Rules:
- Judge each reaction on its own: list it only if its reasons or quote state the point itself. Don't list a reaction because others like it raised the point.
- A reaction raises a point when it makes the same point, in any words: "I already circle the block to find parking" raises "parking overflow onto nearby residential streets". Being about the same broad topic is not enough: "traffic will be bad" does not raise "the traffic study is inaccurate".
- A reaction may make the opposite argument on the same point (welcoming less parking, say); that still counts as raising it.
- A reaction can raise several points, and a point can be raised by several reactions or by none.
- Use only the exact `id`s you are given. Leave out points no reaction raises.

Reply with only a JSON object in this shape:

{"matches": [{"point": "c3", "reactions": ["r1", "r7"]}]}
