// The JSON of the api (taskforge/api/app.py), field for field.

export type StepStatus = "PENDING" | "RUNNING" | "WAITING" | "SUCCEEDED" | "FAILED" | "CANCELLED";

// One item of GET /api/runs (engine.summary), newest run first.
export interface RunSummary {
  run_id: string;
  status: "ACTIVE" | "PAUSED_BUDGET" | "CANCELLED";
  finished: boolean;
  counts: Partial<Record<StepStatus, number>>; // how many steps are in each state
  waiting_on_signals: string[]; // one per step waiting for a signal, e.g. "review:H2-3f9a0c1b2d4e"
  blocked_paid_steps: number; // steps that call a model and wait for the run's paid approval
  spent_usd: number;
  budget_usd: number;
}

// The review points of DESIGN.md section 10.
export type Stage = "H0" | "H1" | "H2" | "H3" | "H4" | "H5" | "H6" | "H7";

// One item of GET /api/reviews: a review still waiting for a decision.
export interface Review {
  review_id: string;
  run_id: string;
  stage: Stage;
  item_id: string;
  auto_decision: string;
  allowed: string[]; // the decisions the server accepts for this item
  reason_codes: string[];
  material: Record<string, unknown>; // what the reviewer looks at; its fields depend on the stage
}

// One bad pattern in the material of an H1 review (material.patterns).
export interface Pattern {
  id: string;
  category: string;
  description: string;
  items: string[]; // rubric items
  evidence: { task: string; strong: string; weak: string }[]; // record ids of the two runs
}

// One arrow of the workflow graph in the material of an H0 review (material.arrows).
export interface Arrow {
  id: string;
  from: string[]; // the points it starts from
  action: string;
  to: string;
  level: string; // do | judge | define
  usual_mistake: string;
  mistake_from: "source" | "inferred";
  looks_like: string; // what one sees later when the mistake was made
  quotes: string[]; // "quote [url]"
}

// Extra data some decisions carry.
export interface ReviewPayload {
  drop?: string[]; // H0: ids of the arrows to strike out of the graph
  keep?: string[]; // H1: ids of the patterns to keep; the others are deleted
  files?: Record<string, string>; // H3: path -> new content of the edited file
}

// The body of POST /api/reviews/{review_id}.
export interface Decision {
  decision: string;
  reason_code: string;
  notes: string;
  minutes_spent: number;
  payload: ReviewPayload;
  reviewer?: string; // the server uses "owner" when it is left out
}

// The answer to POST /api/reviews/{review_id}: the id of the stored decision record.
export interface DecisionSaved {
  record_id: string;
}
