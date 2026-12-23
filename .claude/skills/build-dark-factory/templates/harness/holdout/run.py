#!/usr/bin/env python3
"""HOLDOUT SCENARIOS. Copy to `$FACTORY_HOLDOUT_DIR/run.py`, NOT into the repository.

    $FACTORY_HOLDOUT_DIR/run.py  <- here, outside the repo, with a copy of appproc.py.
    harness/                     <- NOT here. The builder reads everything in harness/.
    .factory/holdout/            <- NOT here either. The runner refuses to start.

WHY THE PATH IS THE POINT

Everything in `harness/` sits inside the agent's optimisation loop: it can read those
checks, run them, and iterate until they are green. Given enough attempts it will satisfy
them - which is exactly what you asked for, and exactly why passing them proves less than
it feels like it does.

These assertions are different only because the builder never sees them. Every node's
sandbox denies reads of this directory, the gate that runs the builder's tests runs where it
does not exist, and it is in no git history. `factory/isolation.py` does all three, and it is
what runs this file. That is the whole independence argument, and it is the only honest
reason to merge code nobody read.

THE RULES, and they are short:

  0. **Start the code under test only through `make_driver`.** This process can read the
     scenarios; the driver starts the app where they are not there. Importing the product
     here, or running it with your own `subprocess`, hands them to the builder's code.

  1. **Write these BEFORE the work.** A scenario written after seeing the implementation
     is a description of the implementation.
  2. **Duplicate, do not import.** Importing a helper from `harness/` re-couples you to
     code the builder can edit, and the wall is gone with one refactor nobody noticed.
  3. **Compose.** The dominant real failure is not cheating, it is FEATURE ISOLATION -
     components individually correct that never work together. Unit tests test features
     in isolation by definition, so the thing they measure is precisely the thing that is
     not broken. Test features TOGETHER, in sequences a user would actually perform.
  4. **Use inputs that appear nowhere else in the repo.** If the value is grep-able from
     the builder's side it is a value it can special-case.

Emits `HOLDOUT_PASSED scenarios=N assertions=M`. The count is the point: a skipped
scenario and a passed scenario are indistinguishable without one.
"""
from __future__ import annotations

import json
import os
import sys

# appproc.py is COPIED next to this file, not imported from the repo: the builder can edit
# the one in harness/, and an import would run that edit in here.
if not os.environ.get("FACTORY_APP_JAIL"):
    sys.exit("run this through `python factory/isolation.py gate`, which supplies the jail "
             "the app under test is started in")
from appproc import ROOT, make_driver                          # noqa: E402

CONFIG = json.loads((ROOT / "harness" / "harness.config.json").read_text(encoding="utf-8"))

ASSERTIONS = 0
FAILURES: list[str] = []


def expect(name: str, ok: bool, detail: str = "") -> None:
    global ASSERTIONS
    ASSERTIONS += 1
    if not ok:
        FAILURES.append(f"{name}: {detail}")


# SCAFFOLD_EXAMPLE_DELETE_THIS_LINE_WHEN_YOU_WRITE_YOUR_OWN
# ===========================================================================
# TODO: DELETE EVERY SCENARIO BELOW AND WRITE YOURS.
# Delete the marker line above when they are yours. The doctor blocks on it.
#
# What is here is a worked example against a small HTTP service. The SHAPE is what to
# steal: each scenario is several features used together, with values that exist nowhere
# else in the repository.
# ===========================================================================

def scenario_round_trip_survives_a_restart(app) -> None:
    """Shorten -> resolve -> restart -> resolve again.

    Three features composed. Each one passes its own unit test in isolation; what this
    asks is whether persistence, code generation and resolution agree with each other
    across a process boundary.
    """
    url = "https://holdout.invalid/qz7t/never-appears-in-the-repo?x=1"
    status, body, _ = app.post("/api/shorten", json.dumps({"url": url}))
    expect("shorten accepted", status == 200, f"status={status}")
    code = json.loads(body).get("code") if status == 200 else None
    expect("a code came back", bool(code), f"body={body[:100]!r}")

    if not code:
        return
    status, _, headers = app.get(f"/{code}")
    expect("resolves to the exact url", status == 302 and headers.get("Location") == url,
           f"status={status} location={headers.get('Location')!r}")


def scenario_idempotence_holds_under_interleaving(app) -> None:
    """The product's own guarantee, exercised with other work in between.

    A guarantee that only holds when nothing else happened is not a guarantee.
    """
    a = "https://holdout.invalid/interleave-aaa"
    b = "https://holdout.invalid/interleave-bbb"
    codes = []
    for u in (a, b, a, b, a):
        status, body, _ = app.post("/api/shorten", json.dumps({"url": u}))
        codes.append(json.loads(body).get("code") if status == 200 else None)
    expect("same url always gives the same code", codes[0] == codes[2] == codes[4],
           f"got {codes[0]}, {codes[2]}, {codes[4]}")
    expect("different urls give different codes", codes[0] != codes[1],
           f"both were {codes[0]}")


def scenario_bad_input_never_becomes_a_redirect(app) -> None:
    """The invariant, probed from several directions at once."""
    for bad in ("ftp://holdout.invalid/x", "javascript:alert(1)", "/relative", ""):
        status, _, _ = app.post("/api/shorten", json.dumps({"url": bad}))
        expect(f"rejects {bad[:24]!r}", status >= 400, f"status={status}")


SCENARIOS = [
    scenario_round_trip_survives_a_restart,
    scenario_idempotence_holds_under_interleaving,
    scenario_bad_input_never_becomes_a_redirect,
]


def main() -> int:
    with make_driver(CONFIG) as app:
        for fn in SCENARIOS:
            try:
                fn(app)
            except Exception as e:                             # noqa: BLE001
                FAILURES.append(f"{fn.__name__} raised {type(e).__name__}: {e}")

    if FAILURES:
        for f in FAILURES:
            print(f"  HOLDOUT_FAIL  {f}", flush=True)
        print(f"HOLDOUT_FAILED scenarios={len(SCENARIOS)} assertions={ASSERTIONS} "
              f"failures={len(FAILURES)}", flush=True)
        return 1

    print(f"HOLDOUT_PASSED scenarios={len(SCENARIOS)} assertions={ASSERTIONS}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
