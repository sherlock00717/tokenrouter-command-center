# Animation Relationship Map

Verified 2027-01-02 against the live dashboard node graph. The graph is implemented in
`frontend/src/components/dashboard/LiveFlowGraph.tsx` and mounted by
`frontend/src/pages/DashboardPage.tsx` (`<LiveFlowGraph state={state} nowMs={nowMs} />`).
The reusable recipes are `.cursor/skills/flow-animation/SKILL.md` and
`.cursor/skills/fault-animation/SKILL.md`.

## Core notation
`Node A → Connection AB → Node B → Connection BC → Node C`

Live graph topology is data-derived per dashboard state:
`Request → request edge → Account → account edge → Route → route edge → Upstream`.
Groups fan out/fan in; each edge owns its source/target positions and its rendered wires.

## Existing components (verified in code)

| Component | Current implementation | Role / relationship |
| --- | --- | --- |
| Node model | `GraphNodeSpec {id,x,y,width,height,title,subtitle,color,rows,bad}` and `GraphNode` renderer | Owns visual state, labels, rows and error styling; nodes are positioned in a fixed world coordinate space. |
| Connection data | `FlowEdge {id,x1,y1,x2,y2,color,bad,phase}` built in `edges` useMemo | Each edge links one source node to one target node; `bad` propagates from request failure/account error/rate-limit status. |
| Edge builder | `edges` useMemo: request→account (`req-*`), account→route (`acct-*`), route→upstream (`route-*`) | Direction is left→right data flow; dangling endpoints are skipped during construction (`continue`). |
| Renderer | `FlowWires` Canvas 2D overlay behind DOM `GraphNode` cards | Draws three cubic Bezier lanes per edge, progressive dashed reveal, glowing particles, fault recolouring. |
| Color/state mapping | `accountVisual`, `requestColor`, `ROUTE_COLORS` | Success green; rate-limit/amber warning; failure/hard-stop red `bad`; unknown/inactive muted. |
| Live triggers | `useLiveFlowData` polls `monitoringApi.get()` and `historyApi.list({limit:6})` every 2 s | Refreshes nodes/edges/error list; dashboard SSE `state` updates arrive through `LiveFlowGraph` props. |
| Motion controls | `usePrefersReducedMotion` + `matchMedia` listener | Reduced motion freezes particles at mid-path and skips the rAF loop; CSS keyframes also collapse (global rule in `index.css`). |
| Layout | `wrapRef` `ResizeObserver` computes container width, scale (`max(0.58, wrapWidth/1120)`) and world height | Keeps wires aligned with node positions while scaling the fixed 1120-wide world. |
| Recipe data | Each recipe skill has one `<!-- animation-graph-data -->` JSON block; `scripts/verify_animation_recipes.py` validates skills + frontend contract | Static demo graph for recipe contract; not parsed by the live dashboard. |

## Target relationship model (recipes)
- **Node ownership**: a node owns its state (`inactive|activating|active|completed|faulted|recovering`)
  and its outgoing/incoming connection ids. Node state changes are the only trigger for its edges.
- **Connection ownership**: a connection is owned by the `from → to` edge; it has direction,
  path (three cubic lanes), particle config and visual state. It never changes endpoint state.
- **Particle flow**: particles belong to one connection; origin/destination are that edge's
  anchors; progress runs only while the edge is active and not `bad`; deactivation fades/removes.
- **Scheduler/events**: timed transitions (activation, hop delay, fault propagation, recovery)
  use revisioned events; stale revisions are ignored; duplicate fault/recovery ids are idempotent.
- **Diagnostics**: missing/dangling endpoint, reversed direction, duplicate ids, activation before
  dependency, stuck state, particles on invalid path, leaked RAF/listeners all produce the
  six-field report (what/where/connected/affected/why/fix) without rewriting unrelated parts.

## Flow relationship examples
- **Healthy**: `Request n → req-n → Account a → acct-a → Route r → route-r → Upstream p`.
  Edge active = `bad === false`; FlowWires shows three strands in the Fusion palette
  (`#d6ff8a` / `#ff7d9c` / `#7fe3ff`), progressive reveal over 1100 ms, then moving particles
  (center larger + two side lanes, staggered phase). Node rows update from live stats.
- **Fault**: a failed request or account with `bad: true` recolours its path red `#ff3b30` with
  orange `#ffb020` jittering particles; route/upstream edges with a bad account are also marked
  bad; `GraphNode` adds the pulse/red glow; error lines in the lower panel list recent failures.
  Unaffected branches keep their normal palette and flow.
- **Reduced motion**: static full-length strands and a mid-path particle marker; no rAF updates;
  `prefers-reduced-motion` listener updates live.

## Recovery / dependency notes
- Live fault state is derived from dashboard/account data each poll: when an account/error clears,
  its edges stop being `bad` and normal palette/flow resumes on reconvergence. There is no
  persisted recovery queue or historical fault chain in the UI today.
- For future interactive fault demos, `frontend/src/lib/animationGraph.ts` provides a pure
  `AnimationGraphRuntime` with dependency-checked activation, BFS fault origin/secondary/hop
  recording, multiple independent faults, and idempotent topological recovery (10 tests passing);
  it is not yet wired into `LiveFlowGraph`.
