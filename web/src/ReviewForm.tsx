import { useState, type FormEvent } from "react";
import { submitReview } from "./api";
import type { Arrow, Pattern, Review, ReviewPayload } from "./types";

interface Props {
  review: Review;
  onBack: () => void;
  onSaved: () => void;
}

// One review: what the server sent for it, and the decision form. The choices come from review.allowed and
// review.reason_codes; the server checks them again on submit and answers 409 with the reason if it refuses.
export default function ReviewForm({ review, onBack, onSaved }: Props) {
  const patterns = review.stage === "H1" ? (review.material.patterns as Pattern[]) : [];
  const arrows = review.stage === "H0" ? (review.material.arrows as Arrow[]) : [];
  const table = review.stage === "H3" ? ((review.material.requirements_json as string | undefined) ?? "") : "";
  const [decision, setDecision] = useState(review.allowed.length === 1 ? review.allowed[0] : "");
  const [reasonCode, setReasonCode] = useState(review.reason_codes[0]);
  const [minutes, setMinutes] = useState(1);
  const [notes, setNotes] = useState("");
  const [keep, setKeep] = useState([...patterns, ...arrows].map((x) => x.id)); // H0, H1: kept unless unticked
  const [editPath, setEditPath] = useState(""); // H3: the one file to replace
  const [editContent, setEditContent] = useState("");
  const [editTable, setEditTable] = useState(table); // H3: requirements.json, for tasks that have one
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function toggle(id: string) {
    setKeep(keep.includes(id) ? keep.filter((k) => k !== id) : [...keep, id]);
  }

  async function submit(event: FormEvent) {
    event.preventDefault(); // stay on the page instead of letting the browser send the form itself
    const payload: ReviewPayload = {};
    if (review.stage === "H0") payload.drop = arrows.map((a) => a.id).filter((id) => !keep.includes(id));
    if (review.stage === "H1") payload.keep = keep;
    if (review.stage === "H3" && editPath) payload.files = { [editPath]: editContent };
    if (editTable !== table) {
      try {
        JSON.parse(editTable);
      } catch (e) {
        setError(`requirements.json is not valid JSON: ${(e as Error).message}`);
        return;
      }
      payload.files = { ...payload.files, "requirements.json": editTable };
    }
    setSaving(true);
    setError(null);
    try {
      await submitReview(review.review_id, {
        decision,
        reason_code: reasonCode,
        notes,
        minutes_spent: minutes,
        payload,
      });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
      setSaving(false);
    }
  }

  return (
    <>
      <p>
        <button className="plain" onClick={onBack}>
          Back to the queue
        </button>
      </p>
      <h1>{review.stage} review</h1>
      <div className="panel">
        <div>
          <span className="muted">Item</span> <span className="mono">{review.item_id}</span>
        </div>
        <div>
          <span className="muted">Automatic decision</span> {review.auto_decision} · <span className="muted">Run</span>{" "}
          <span className="mono">{review.run_id}</span>
        </div>
      </div>

      <form onSubmit={submit}>
        {review.stage === "H0" ? (
          <>
            <h2>
              {String(review.material.domain)}: {arrows.length} arrows (untick the ones that are not real work)
            </h2>
            {!review.material.quotes_checked && (
              <p className="muted">
                This graph came from a file. The pipeline has not looked the quotes up in their documents.
              </p>
            )}
            {arrows.map((a) => (
              <div className="panel" key={a.id}>
                <label className="opt">
                  <input type="checkbox" checked={keep.includes(a.id)} onChange={() => toggle(a.id)} /> <b>{a.id}</b>{" "}
                  {a.action} <span className="muted">({a.level})</span>
                </label>
                <div>
                  {a.from.join(" + ")} → {a.to}
                </div>
                <div>
                  <span className="muted">
                    usual mistake{a.mistake_from === "inferred" ? " (inferred, not in a document)" : ""}
                  </span>{" "}
                  {a.usual_mistake}
                </div>
                <div>
                  <span className="muted">looks like</span> {a.looks_like}
                </div>
                <ul className="muted">
                  {a.quotes.map((q, i) => (
                    <li key={i}>{q}</li>
                  ))}
                </ul>
              </div>
            ))}
          </>
        ) : review.stage === "H1" ? (
          <>
            <h2>Bad patterns (untick one to delete it)</h2>
            {patterns.map((p) => (
              <div className="panel" key={p.id}>
                <label className="opt">
                  <input type="checkbox" checked={keep.includes(p.id)} onChange={() => toggle(p.id)} />{" "}
                  <b>{p.category}</b>
                </label>
                <div>{p.description}</div>
                <ul>
                  {p.items.map((item, i) => (
                    <li key={i}>{item}</li>
                  ))}
                </ul>
                {p.evidence.map((e, i) => (
                  <div className="muted mono" key={i}>
                    {e.task}: strong {e.strong} · weak {e.weak}
                  </div>
                ))}
              </div>
            ))}
          </>
        ) : (
          <>
            <h2>What to look at</h2>
            {Object.entries(review.material)
              .filter(([key]) => key !== "requirements_json")
              .map(([key, value]) => (
                <div key={key}>
                  <div className="muted">{key.replaceAll("_", " ")}</div>
                  <pre>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>
                </div>
              ))}
          </>
        )}

        <fieldset>
          <legend>Decision</legend>
          {review.allowed.map((d) => (
            <label className="opt" key={d}>
              <input type="radio" name="decision" checked={decision === d} onChange={() => setDecision(d)} />{" "}
              {d.replaceAll("_", " ")}
            </label>
          ))}
        </fieldset>

        {review.stage === "H3" && (
          <fieldset>
            <legend>Edit (one file, in the area chosen above)</legend>
            <input
              value={editPath}
              onChange={(e) => setEditPath(e.target.value)}
              placeholder="path, e.g. instruction.md or tests/test_outputs.py"
            />
            <textarea
              value={editContent}
              onChange={(e) => setEditContent(e.target.value)}
              placeholder="full new content of that file"
            />
            {table && (
              <details>
                <summary>Requirements table (change it only if the task asks for something else now)</summary>
                <textarea value={editTable} onChange={(e) => setEditTable(e.target.value)} />
              </details>
            )}
            <div className="muted">The edited task becomes a new task and goes through every gate again.</div>
          </fieldset>
        )}

        <fieldset>
          <legend>Reason</legend>
          <select value={reasonCode} onChange={(e) => setReasonCode(e.target.value)}>
            {review.reason_codes.map((r) => (
              <option key={r} value={r}>
                {r.replaceAll("_", " ")}
              </option>
            ))}
          </select>{" "}
          minutes spent{" "}
          <input
            type="number"
            min={0}
            step={0.5}
            value={minutes}
            onChange={(e) => setMinutes(Number(e.target.value))}
            className="short"
          />
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="notes (optional). For a new shortcut, describe it: it is added to the Hacker's notes."
          />
        </fieldset>

        {error && <div className="panel error">{error}</div>}
        <button type="submit" disabled={!decision || saving}>
          {saving ? "Saving..." : "Submit"}
        </button>
      </form>
    </>
  );
}
