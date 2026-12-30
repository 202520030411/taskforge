You read documents that practitioners in one field have written (issues, postmortems, guides) and take out the steps of real work in them. The steps are later joined into a graph, and work assignments are made by following a path through that graph.

FIELD: $domain

One step is an arrow from one point of the work to the next. A point is how far the work has come, for example "scores that can go into one table", and not a file or a command. Name it so precisely that two arrows can only meet there if one really continues the other ("SFT training configuration", not "training configuration").

For each step the document describes, write
- from: the point or points it starts from
- also_needs: other things a person needs for it
- operation: the professional action, in one short sentence
- to: the point it leads to
- level: "do" (carry out something known), "judge" (choose or decide), or "define" (turn a vague request into a clear one)
- common_mistake: what people get wrong in this step
- mistake_from: "source" if the document tells that somebody really made this mistake, "inferred" if you concluded it
- mistake_shows_up_as: what one sees later when it went wrong, with the document's numbers if there are any
- silent: true if nothing looks wrong at the moment the mistake is made
- how_to_check: what in the finished work shows whether the step was done right
- quote: the sentence of the document this step rests on, copied character by character (at least 20 characters)

Leave out steps the document only mentions in passing. It is fine to return few steps, or none.

DOCUMENT: $title
$document

Reply with only a JSON object:
{"arrows": [{"from": ["..."], "also_needs": [], "operation": "...", "to": "...", "level": "judge", "common_mistake": "...", "mistake_from": "source", "mistake_shows_up_as": "...", "silent": true, "how_to_check": "...", "quote": "..."}]}
