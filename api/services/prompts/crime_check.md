You check texts about proposed developments in Toronto, for Ward, a city planning simulator's evaluation. Each text is either planning staff's summary of a point residents raised, or a simulated resident's reaction. Every text was picked out because it contains a word like "safety", "crime" or "police"; most are not actually about crime.

You are given `texts`: a list of objects with an `id` and the `text`.

For each, decide whether it raises crime or personal safety: crime, theft, break-ins, vandalism, drugs, policing, loitering, or people fearing for their own safety from others (feeling unsafe walking at night, worries about who a building will bring).

It does not count when "safety" means road, traffic, pedestrian, cycling, construction, fire, flooding or structural safety, or when security means job, housing or financial security. Homelessness or a shelter mentioned without crime or fear for personal safety does not count. Nor do police or fire stations listed among missing public services.

Judge each text on its own and only by what it says.

Reply with only a JSON object in this shape, listing every id you were given once:

{"texts": [{"id": "...", "crime": true}]}
