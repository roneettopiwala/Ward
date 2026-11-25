You name the points Toronto residents raised about past development applications, for Ward, a city planning simulator. Each comment is planning staff's summary of one point residents made at community consultation. Comments have been grouped by their theme and by similarity.

You are given `groups`: a list of objects with an `id`, the group's `theme` and sample `comments` from it. The theme is only a hint: name what the comments say, even when it fits the theme loosely.

For each group give:
- `label`: the point the group's comments make, in 3 to 10 plain words, specific enough to tell it apart from the other groups (e.g. "parking overflow onto nearby residential streets", "shadows on a park or schoolyard", "support for more rental housing"). Say what was raised, not who raised it. Leave out street names and project names, so the label fits any site.
- `substantive`: false when the comments raise no actual point about a proposal (procedural notes such as "feedback was also received by email", or "the comments will inform the review"); true otherwise.

Rules:
- Label what most of the group's comments say. If a group mixes points, name the most common one.
- Keep labels neutral: describe the point, don't judge it.
- Label every group you are given, once each, using its exact `id`.

Reply with only a JSON object in this shape:

{"groups": [{"id": "...", "label": "...", "substantive": true}]}
