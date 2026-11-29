# Eval suite — golden-dataset evaluation for the briefing engine

The briefing rules are the product (agent-rules.md): a wrong #1 or a
missed crunch day costs a grade. This suite pins the tricky behavior
so a future engine change that alters any of it fails loudly instead
of silently shipping.

## Layout

| File | What it is |
|---|---|
| `golden_cases.json` | 12 synthetic Canvas states: #1 picks, ordering, crunch warnings, briefing text, syllabus labels |
| `fetch_cases.json` | 2 fake Canvas API payloads: what `fetch_open_assignments` keeps vs drops |
| `e2e_cases.json` | 1 end-to-end case through `build_user_briefing` with the fetchers stubbed (no network, no token) |
| `../test_eval_suite.py` | The pytest runner. Loads the JSON, feeds each case through the real engine, asserts per case. |

Run: `cd app && .venv/bin/python -m pytest tests/test_eval_suite.py -q`
Full suite: `cd app && .venv/bin/python -m pytest tests/ -q`

All cases use `now` = Tue Nov 17, 2026, 08:30 PST so due-time math
is comparable. Due times are ISO Z strings; the engine converts them
to America/Los_Angeles. `points: null` means Canvas gave no point
value (the engine treats it as 0).

## Case index

| Case | Guards |
|---|---|
| `earliest-due-beats-most-points` | Rule 3: date dominates points in the #1 pick |
| `tie-same-time-most-points` | Same due minute: most points wins |
| `same-day-cluster-crunch` | 3-item cluster: crunch fires; nudge names the project, never the 0.5-pt fill-in |
| `crunch-by-count-small-items` | Crunch fires on count (3+) even at 3 total points |
| `crunch-by-points-two-items` | Crunch fires on points (100+) with only 2 items |
| `big-later-vs-small-soon` | A 100-pt project due later does not outrank a 1-pt item due sooner |
| `empty-week` | No items: "Nothing due", no crash, flags still carried |
| `far-crunch-no-nudge` | Crunch 9 days out, light biggest item: listed, no nudge |
| `far-heavy-project-nudge` | Same distance, 100-pt biggest item: nudge fires via the >=50-pt rule |
| `none-points-item` | Missing `points_possible` behaves as 0 |
| `exact-tie-identical` | Underspecified tie (see below) |
| `briefing-text-and-syllabus-label` | #1 line, push line, and the "from your syllabus — confirm" label |
| `filters-overdue-submitted-and-far` | Fetch keeps only open, in-window, unsubmitted items; exams tagged `kind=exam` |
| `all-dropped-empty` | A course with nothing open returns `[]` |
| `e2e-cluster-day` | Full pipeline: #1, grouping, and the rule-4 exam sitting-time flag |

## Failure modes this suite covers

These are the ways the engine can go wrong. Each is pinned by at
least one case above; a regression in any of them turns a test red.

1. **Wrong #1.** Date must dominate points; same-minute ties go to
   most points. A change to `pick_number_one`'s sort key breaks
   `earliest-due-beats-most-points` or `tie-same-time-most-points`.
2. **Missed crunch day.** A day with 3+ items OR 100+ points is a
   crunch day. Changing either threshold breaks the cluster cases.
3. **Nudge names the wrong item.** The early-start nudge must name
   the biggest *real work* (project/paper/problem set/exam), never a
   0.5-pt fill-in — `same-day-cluster-crunch` pins this.
4. **Nudge fires (or doesn't) at the wrong distance.** Nudge when the
   crunch is <=7 days out OR the biggest item is >=50 pts.
   `far-crunch-no-nudge` and `far-heavy-project-nudge` pin both arms.
5. **Syllabus dates presented as confirmed.** Any date from a
   syllabus must carry "from your syllabus — confirm" (rule 2).
   `briefing-text-and-syllabus-label` pins the label.
6. **Guessed exam sitting time.** An exam with only a due time and
   no syllabus coverage must be flagged, never given an invented
   time (rule 4). `e2e-cluster-day` pins the flag.
7. **Stale or submitted work leaking in.** Overdue, submitted,
   graded, pending-review, beyond-horizon, and undated assignments
   must be dropped at fetch time. The fetch cases pin all six.
8. **Missing point values crashing the math.** `points: null` must
   behave as 0 everywhere (ranking, crunch sums, nudge weight).

## Known behaviors (not bugs — do not "fix")

- **Exact tie, identical due + points** (`exact-tie-identical`):
  agent-rules.md ranks only by due date and points, so a perfect tie
  is underspecified. The engine deterministically picks the first item
  in list order. That is acceptable; changing it would need a new
  rule, not a code tweak.
- **Crunch nudge names a fill-in when no real work exists**
  (`crunch-by-count-small-items`): with three 1-pt fill-ins and no
  project/paper/problem set/exam on the day, "biggest" falls back to
  most points, i.e. the first fill-in. The nudge copy ("Start
  Fill-in #26 today") reads oddly for a 1-pt item, but the behavior
  follows the stated rule (nudge names the biggest item). If this
  ever reads wrong to a real student, the fix is a copy/rule change
  (e.g. suppress the nudge when the biggest item is under some
  point floor), decided by the founder — not an engine bug fix.
- **A lone 100-pt item is its own crunch day**
  (`big-later-vs-small-soon`, `briefing-text-and-syllabus-label`):
  the points threshold fires on a single item. That is by design — a
  100-pt project deserves an early-start nudge even alone.
- **`plan_day` assumes pre-filtered items.** Overdue/submitted
  filtering lives in `fetch_open_assignments`, not in `plan_day`.
  Feeding stale items straight into `plan_day` (as the golden cases
  do) is fine for ranking tests, but the fetch cases are the ones
  that prove stale work never reaches the briefing.

## Currently failing

None. 12/12 golden, 2/2 fetch, 1/1 end-to-end, plus the dataset
validity guard — 16 eval tests, all passing (full suite 243).

## Adding a case

1. Add a JSON object to the right file with a unique `id`, a `name`,
   a `description` stating which rule or failure mode it pins, and
   the `expected` block.
2. Run the suite. The case name shows up in the failure output, so
   keep `id` short and descriptive.
3. If the case fails and the engine is behaving per agent-rules.md,
   the case is wrong — fix the case here. Never change engine
   behavior to make a test pass.
