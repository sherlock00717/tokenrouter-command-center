# Animation Diagnostics — Live Flow Graph

Scope: the current live dashboard node graph (`frontend/src/components/dashboard/LiveFlowGraph.tsx`),
its wiring in `DashboardPage.tsx`, recipe skills, and validation helpers. Inspected and verified
2027-01-02. Checks are source-level unless marked as command-run.

## Snapshot (verified)
- `LiveFlowGraph` builds request→account→route→upstream nodes and `FlowEdge`s from live dashboard
  state + polling monitoring/history (`useLiveFlowData`, 2 s).
- `FlowWires` is now a Canvas 2D renderer: three cubic Bezier lanes per edge, progressive
  dash reveal (`FLOW_GROW_MS = 1100`), Fusion palette `#d6ff8a/#ff7d9c/#7fe3ff`, fault red
  `#ff3b30` wires + `#ffb020` jittering particles, DPR-aware canvas sizing.
- `GraphNode` renders DOM cards with colored headers, metric rows and `bad` pulse/glow.
- `usePrefersReducedMotion` stops canvas animation in reduced-motion mode.
- `frontend/src/lib/animationGraph.ts` (1124 lines) exists with `AnimationGraphRuntime` and
  10 passing unit tests; it is not imported by `LiveFlowGraph` yet.

## Findings

### D1 — Live flow graph does not use the revisioned animation runtime
- **What is wrong:** LiveFlowGraph derives visuals directly from polled data and `bad` flags; the
  dependency/fault/recovery state machine exists only as a standalone `AnimationGraphRuntime`.
- **Where it originates:** `frontend/src/components/dashboard/LiveFlowGraph.tsx:345+` vs
  `frontend/src/lib/animationGraph.ts:174+`.
- **Connected components:** dashboard state props, `useLiveFlowData`, edge builder, `GraphNode`/`FlowWires`.
- **Affected components:** fault propagation, recovery ordering, multi-fault attribution, debug records.
- **Why it occurs:** two parallel implementations landed for the reusable recipe and the live UI.
- **What should be corrected:** either wire the runtime into controlled demo mode or explicitly mark
  live mode as derived-status visualization; keep both contract-aligned.

### D2 — Dangling edges skipped silently in edge builder
- **What is wrong:** `if (!request.accountNode) continue;` and missing route/upstream lookups skip
  edges with no diagnostic; a graph node with no edge renders in isolation.
- **Where it originates:** `LiveFlowGraph.tsx` `edges` useMemo (request, account, route loops).
- **Connected components:** request/account/route/upstream node lists and FlowWires.
- **Affected components:** flow continuity; monitoring users cannot tell an intentionally inactive
  node from a missing link.
- **Why it occurs:** live data can be partial (history account no longer active); builder treats it as absent.
- **What should be corrected:** count/surface unmatched refs (e.g. debug footer/diagnostic) and keep
  skipped behavior explicit.

### D3 — Canvas loop runs while page is hidden / offscreen
- **What is wrong:** `FlowWires` requestAnimationFrame tick schedules continuously and draws even when
  `document.hidden` or card is offscreen; only reduced motion stops the loop.
- **Where it originates:** `FlowWires` effect rAF loop (`LiveFlowGraph.tsx:300-380` area).
- **Connected components:** FlowWires, ResizeObserver, dashboard tabs/routes.
- **Affected components:** CPU/battery while dashboard is backgrounded; unnecessary draws.
- **Why it occurs:** no visibility/intersection gate in tick.
- **What should be corrected:** skip draw/cancel while `document.hidden` or not intersecting; resume
  on visibility change.

### D4 — Dragging / fault shake from the reference design is not implemented
- **What is wrong:** reference `Fusion node graph.html` supports pointer-drag nodes with live wire
  redraw, a bad-node shake and a fault button/timeline; LiveFlowGraph nodes are fixed-position and
  live status-driven, with pulse/glow only.
- **Where it originates:** `GraphNode` has no pointer handlers; no drag state in LiveFlowGraph.
- **Connected components:** GraphNode positions, edge x/y coordinates, world scale.
- **Affected components:** interactive layout inspection; fault demo controls.
- **Why it occurs:** dashboard graph is read-only monitoring, not the simulation playground.
- **What should be corrected:** if parity with the reference is required, add draggable node offsets
  stored in state and have `edges` derive positions from those `GraphNode` refs; optionally add
  fault-demo controls behind a debug route.

### D5 — Tailwind unused tokens / ambiguous ease class remain
- **What is wrong:** `live-pulse`, `live-ring`, `cyan-pulse` and `.shimmer-surface` appear unused in
  current components; `ease-[cubic-bezier(0.23,1,0.32,1)]` triggers a Tailwind build warning
  (`button.tsx`, `progress.tsx`).
- **Where it originates:** `frontend/tailwind.config.js`, `frontend/src/index.css`,
  `frontend/src/components/ui/button.tsx:7`, `progress.tsx:29`.
- **Connected components:** animation utility vocabulary and build pipeline.
- **Affected components:** maintainability; ambiguous class warning on every build.
- **Why it occurs:** tokens added earlier without consumers; arbitrary utilities match multiple Tailwind plugins.
- **What should be corrected:** remove/consume dead tokens intentionally and replace ambiguous ease
  class with `ease-[cubic-bezier(0.23,1,0.32,1)]`-safe explicit property or CSS variable; do not
  change unrelated components unless planned.

## Checks not applicable / covered
- Missing connections: live builder skips unmatched refs (D2); recipe JSON validator catches structural
  missing refs (`scripts/verify_animation_recipes.py` 21/21 PASS).
- Invalid node refs / duplicate ids: recipe verifier + tests enforce; live graph ids are generated
  from backend ids (stable unless backend duplicate ids, backend-owned).
- Wrong direction: edges are built left→right by fixed x columns; recipe JSON validator rejects self-loop
  and unknown refs (direction semantics documented in relationship map).
- Timing conflicts: recipe `AnimationGraphRuntime` tests cover activation order/timed transitions
  (10/10); live graph uses data state not transition timers.
- Particles on invalid path: FlowWires only receives `edges`; `bad` edges use red jitter instead of
  normal flow, no particle on skipped edges.
- Memory/leaks: FlowWires cancels RAF on effect cleanup/reduced-motion; `useLiveFlowData` clears interval
  and sets cancelled flag; ResizeObserver disconnects. Hidden-loop gap D3 remains.
- Rendering/performance: canvas avoids SVG DOM churn; DPR capped at min 1; 3 strands + 3 particles/edge;
  high account/request count could add paths (history limited to 6 requests, active accounts unbounded).

## Verification commands run
- `python3 scripts/verify_animation_recipes.py` → 21/21 PASS (exit 0).
- `cd frontend && npm run typecheck && npm run lint && npx vitest run && npm run build` → all exit 0;
  35 tests passed (animationGraph 10, animationRecipes 3, utils 14, chart 8); build warning noted in D5.
- No browser screenshot/interaction was run for this report.
