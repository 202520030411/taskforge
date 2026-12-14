import { useState } from "react";
import ReviewQueue from "./ReviewQueue";
import RunsList from "./RunsList";

type View = "runs" | "reviews";

// Two views and a bar to switch between them. No router: the current view is a piece of state.
export default function App() {
  const [view, setView] = useState<View>("reviews");
  return (
    <>
      <nav>
        <span className="brand">TaskForge</span>
        <button className={view === "runs" ? "tab active" : "tab"} onClick={() => setView("runs")}>
          Runs
        </button>
        <button className={view === "reviews" ? "tab active" : "tab"} onClick={() => setView("reviews")}>
          Reviews
        </button>
      </nav>
      <main>{view === "runs" ? <RunsList /> : <ReviewQueue />}</main>
    </>
  );
}
