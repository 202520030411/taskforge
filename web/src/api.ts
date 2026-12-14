import type { Decision, DecisionSaved, Review, RunSummary } from "./types";

// Calls go to the server that served the page; in development Vite passes /api on to the api.
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    // FastAPI puts the reason in "detail", e.g. "H2: 'maybe' is not allowed here; allowed: ('keep', 'drop')"
    const detail = body?.detail ?? response.statusText;
    throw new Error(`${response.status}: ${typeof detail === "string" ? detail : JSON.stringify(detail)}`);
  }
  return body as T;
}

export function listRuns(): Promise<RunSummary[]> {
  return request<RunSummary[]>("/api/runs");
}

export function listReviews(): Promise<Review[]> {
  return request<Review[]>("/api/reviews");
}

export function submitReview(reviewId: string, decision: Decision): Promise<DecisionSaved> {
  return request<DecisionSaved>(`/api/reviews/${encodeURIComponent(reviewId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(decision),
  });
}
