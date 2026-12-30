Steps of real work in one field were taken from several documents, one document at a time. Each step is an arrow between two points, and the same point often has different names. Join them into one graph.

FIELD: $domain

POINTS (id -> name)
$points

ARROWS
$arrows

1. points: group the points that mean the same state of the work. Two points belong together only if a person who has reached one can go on with every arrow that starts from the other. When in doubt, keep them apart: a wrong group joins work that nobody does in a row. Give each group one precise name.
2. same_arrows: lists of arrows that describe the same action between the same points.
3. ends: the ids of points at which something can be handed over to somebody: a decision, a conclusion, a finished model, a report.
4. only_if (optional): when a point can be reached in different situations and an arrow only makes sense in one of them, mark the arrow that sets the situation with "set:NAME" and the arrow that needs it with "need:NAME" or "need:NAME|OTHER".

Reply with only a JSON object:
{"points": [{"name": "...", "members": ["p1", "p7"]}], "same_arrows": [["a1", "a5"]], "ends": ["p4"], "only_if": {"a3": "set:training"}}
