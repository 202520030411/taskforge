import { useEffect, useState } from "react";
import { listReviews } from "./api";
import ReviewForm from "./ReviewForm";
import type { Review } from "./types";

// GET /api/reviews grouped by review point (H1 ... H7). Opening one shows ReviewForm in place of the list.
export default function ReviewQueue() {
  const [reviews, setReviews] = useState<Review[] | null>(null); // null until the first answer
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);

  function load() {
    setError(null);
    listReviews()
      .then(setReviews)
      .catch((e: Error) => setError(e.message));
  }

  useEffect(load, []); // once, when the view opens

  if (error) {
    return (
      <div className="panel error">
        Could not load reviews: {error} <button onClick={load}>Retry</button>
      </div>
    );
  }
  if (reviews === null) return <p className="muted">Loading reviews...</p>;

  const open = reviews.find((r) => r.review_id === openId);
  if (open) {
    const saved = () => {
      setOpenId(null);
      load(); // the decision may have let the run go on to the next review point
    };
    return <ReviewForm review={open} onBack={() => setOpenId(null)} onSaved={saved} />;
  }

  const byStage: Record<string, Review[]> = {};
  for (const review of reviews) {
    if (!byStage[review.stage]) byStage[review.stage] = [];
    byStage[review.stage].push(review);
  }
  const stages = Object.keys(byStage).sort();

  return (
    <>
      <h1>Reviews</h1>
      <p className="lead">Items waiting for a person. Anything an executed gate rejected never appears here.</p>
      {stages.length === 0 && <div className="panel muted">Nothing is waiting.</div>}
      {stages.map((stage) => (
        <section key={stage}>
          <h2>
            {stage} <span className="muted">· {byStage[stage].length} waiting</span>
          </h2>
          <table>
            <thead>
              <tr>
                <th>Item</th>
                <th>Automatic decision</th>
                <th>Run</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {byStage[stage].map((review) => (
                <tr key={review.review_id}>
                  <td className="mono">{review.item_id}</td>
                  <td>{review.auto_decision}</td>
                  <td className="mono">{review.run_id}</td>
                  <td className="num">
                    <button onClick={() => setOpenId(review.review_id)}>Review</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
      <p>
        <button className="plain" onClick={load}>
          Refresh
        </button>
      </p>
    </>
  );
}
