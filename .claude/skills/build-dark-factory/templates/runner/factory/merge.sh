#!/usr/bin/env bash
# The merge. The second of the two decisions made by code rather than by a model.
#
#   bash factory/merge.sh <pr-target>        # gh:pr:<n>, or .factory/prs/<id>.md
#
# This script re-checks what it can in seconds ITSELF before touching a branch: the holds, the
# protected paths and the size, and that the branch contains the base. It does not trust that
# factory/gate.sh already did. The test suite, the end-to-end run and the mutations are NOT run
# again here: for those it relies on the state being `passed`, and the commit it writes says so.
# The reason is ordering: gate.sh runs the checks and then calls this, so if anything ever
# calls this directly -- a retry, a human, a future workflow, a bug -- the merge still
# cannot happen against an unchecked branch.
#
# Re-checking costs seconds. Merging an unchecked branch costs a debugging session that
# starts with "but the gate was green".
#
# WHAT THE MOVE TO GITHUB DID NOT CHANGE. FACTORY_RULES.md 11 said branch protection plus
# required checks would replace this script, so that "the gate stops being a script the
# agent could in principle edit". It does not, on this repo, for a reason worth writing
# down: the factory authenticates as a user who administers the repository. An account
# that can edit a ruleset can bypass a ruleset. Branch protection is a good second lock
# and a bad only lock, and it becomes a real wall only when the token that merges belongs
# to a principal that cannot change the rules. Until then this script is still the gate,
# and it still re-checks the above itself.

set -euo pipefail

PR_FILE="${1:?a PR target: gh:pr:<n> or .factory/prs/<id>.md}"
# shellcheck source=factory/git.sh
. "$(dirname "${BASH_SOURCE[0]}")/git.sh"        # ROOT, and `git` through factory/safegit.py
cd "$ROOT"

# ONE MERGE AT A TIME, and everything below is read with the lock held. Two merges at once shared this
# checkout's index: one was refused, and its file was on main all the same, in the other one's commit. On
# GitHub both could pass the base check. And two of the same PR counted one requeue twice.
#
# The lock is the kernel's, on an open file that this shell inherits, so it ends with this process however
# that ends: there is no stale one to reap. The file stays, and means nothing by itself; do not delete it.
# It is in the git directory, where a node cannot write and no branch can bring one. The pid says that THIS
# process holds it: a variable that was only inherited does not count. It covers this checkout and no other.
#
# A node can read the git directory, and reading is enough to lock the file. So a wait that runs out says
# nothing about this PR: it stays `passed` and in the queue (75), the next tick asks again, and you are told once.
if [ "${MERGE_GAVE_UP:-}" = "$$" ]; then
  echo "MERGE_REFUSED: $MERGE_GAVE_UP_WHY"
  tell_once merge-lock "$MERGE_GAVE_UP_WHY" "nothing is merged"
  exit 75
fi
if [ "${MERGE_LOCKED_BY:-}" != "$$" ]; then
  # gate.sh and the dispatcher have read config.sh and exported it. By hand nobody has, and what it says of these did
  # not count. In a subshell, because it sets more than these. A variable that you set for this command still wins.
  # An empty one counts as not set, as it does in config.sh.
  MERGE_SETTINGS="$(. factory/config.sh >/dev/null 2>&1 || exit 0
    all="# all"
    for v in FACTORY_BACKEND FACTORY_MAX_PARALLEL FACTORY_MERGE_WAIT_SECONDS FACTORY_SIZE_CAP FACTORY_FILE_CAP FACTORY_BINARY_CAP_KB; do
      if [ -n "${!v:-}" ]; then printf '[ -n "${%s:-}" ] || export %s=%q\n' "$v" "$v" "${!v}"
      elif [ "$v" != FACTORY_BACKEND ]; then all=""; fi        # that one is empty as shipped
    done
    echo "$all")" || true
  eval "$MERGE_SETTINGS"
  case "$MERGE_SETTINGS" in *"# all") ;; *) echo "MERGE_NOTE: factory/config.sh ended early or with an error, or does not set FACTORY_MAX_PARALLEL, FACTORY_MERGE_WAIT_SECONDS and the three size caps; a default may apply" ;; esac
  MERGE_LOCK="$(git rev-parse --path-format=absolute --git-common-dir)/factory-merge.lock" \
    || { echo "MERGE_REFUSED: cannot find the git directory of $ROOT"; exit 1; }
  MERGE_LOCKED_BY=$$ exec python -I -c '
import fcntl, os, signal, sys, time
path, wait, *cmd = sys.argv[1:]
wait = int(wait) if wait.isdecimal() else 600
try:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + wait
    said = why = ""
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            by = os.pread(fd, 40, 0).decode("ascii", "replace").strip() or "unknown"
            if time.monotonic() >= end:
                why = (f"another merge (pid {by}) has held {path} for {wait}s. If that process hangs, end it: the lock "
                       f"goes with it. If it is gone, a node has locked the file: end that lap")
                break
            if not said:
                said = f"MERGE_WAITING for another merge (pid {by}), up to {wait}s"
                print(said, flush=True)
            time.sleep(0.2)
    if why:
        os.environ.update(MERGE_GAVE_UP=str(os.getpid()), MERGE_GAVE_UP_WHY=why)
    else:
        os.ftruncate(fd, 0)
        os.pwrite(fd, b"%d\n" % os.getpid(), 0)
        os.dup2(fd, 9)
        os.set_inheritable(9, True)                   # dup2 leaves it off when `fd` is 9 already
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)     # Python ignores it, and an ignored signal stays ignored
    os.execvp(cmd[0], cmd)
except OSError as e:
    sys.exit(print(f"MERGE_REFUSED: cannot lock {path}: {e}") or 1)
' "$MERGE_LOCK" "${FACTORY_MERGE_WAIT_SECONDS:-600}" bash "$ROOT/factory/merge.sh" "$PR_FILE"
fi
# `gh` starts git, and git may start a credential cache that lives on for minutes. It must not keep the lock.
gh() { command gh "$@" 9>&-; }

case "$PR_FILE" in
  gh:*) GH=1; PR_NUM="${PR_FILE##*:}" ;;
  *)    GH=0; PR_NUM="" ;;
esac

# Read once, and a missing field is empty: a `grep` that finds nothing would end the script here
# with no refusal printed.
PR_META="$(python factory/state.py get "$PR_FILE")" || { echo "MERGE_REFUSED: cannot read $PR_FILE"; exit 1; }
read_fm() { printf '%s\n' "$PR_META" | grep "^$1=" | head -1 | cut -d= -f2- || true; }

BRANCH="$(read_fm branch)"
ISSUE="$(read_fm issue)"
STATE="$(read_fm state)"
# What a PR the factory did not open says it closes. Good enough to look up a hold and to name in
# the commit, not to change that issue's state.
CLAIMED="$(read_fm claims-issue)"

[ -n "$BRANCH" ] || { echo "MERGE_REFUSED: no branch on $PR_FILE"; exit 1; }
# Another merge may have had this PR while this one waited, or just before. What it did stands: a PR it
# merged is not a failed merge, and one it sent back is in the queue and not a case for a human.
case "$STATE" in
  passed) ;;
  merged) echo "MERGE_ALREADY_DONE: $PR_FILE is merged"; exit 0 ;;
  open|validating|failed)
    echo "MERGE_REFUSED: state is '$STATE', not 'passed'; it is in the queue and stays there"; exit 75 ;;
  *) echo "MERGE_REFUSED: state is '$STATE', not 'passed'"; exit 1 ;;
esac

# --- a hold stops the merge, whoever calls this ------------------------------
# gate.sh refuses the AUTO-merge of a PR and records that PR `passed`. `state.py next` answers
# `merge` for every `passed` PR, so at level 3 the orchestrator called this script on it one tick
# later and the hold lasted exactly one tick (coleam00-skills#29). So the hold is a file, and it
# is re-checked here like every other gate. The assumptions are looked up again as well: one may
# have been recorded since, and a PR can be labelled `passed` by hand.
#
# shellcheck source=factory/holds.sh
. "$ROOT/factory/holds.sh"
HOLD="$(hold_file "$PR_FILE")"
find_assumptions "$PR_FILE" "$BRANCH" "${ISSUE:-$CLAIMED}"
if [ -e "$HOLD" ] || [ -n "$ASSUMPTION_FILES" ]; then
  if [ "$ASSUMPTIONS_UNMAPPED" -eq 1 ]; then
    echo "MERGE_REFUSED: $PR_FILE names no issue that can be found while .factory/assumptions/ is not empty, so a recorded assumption cannot be ruled out"
  elif [ -n "$ASSUMPTION_FILES" ]; then
    echo "MERGE_REFUSED: held for a recorded assumption; a human decides"
  else
    echo "MERGE_REFUSED: held by the gate: $(head -c 300 "$HOLD" 2>/dev/null || echo "cannot read $HOLD")"
  fi
  echo "  Merge the PR by hand. Or, to let the factory merge it, delete what holds it:"
  if [ -e "$HOLD" ]; then echo "    rm $HOLD"; fi
  printf '%s' "$ASSUMPTION_FILES" | sed 's/^/    rm /'
  echo "  and, if the PR is at needs-human by then, set it back to 'passed' yourself."
  exit 1
fi

if [ "$GH" -eq 1 ]; then
  git fetch --quiet origin main "$BRANCH" || { echo "MERGE_REFUSED: cannot fetch from origin"; exit 1; }
  BASE="origin/main"
  HEAD_REF="origin/$BRANCH"
else
  # `|| true` is load-bearing: with no remote configured, symbolic-ref exits non-zero and
  # `set -e` would kill the script here with no output at all.
  BASE="$(git symbolic-ref --quiet refs/remotes/origin/HEAD 2>/dev/null | sed 's@.*/@@' || true)"
  BASE="${BASE:-main}"
  HEAD_REF="$BRANCH"
fi

echo "MERGE_START branch=$BRANCH base=$BASE issue=${ISSUE:-$CLAIMED}"

# What tell_once keeps about files that are in the way of this PR's merge, and of no other's.
TOLD_FILES="merge-files-$(basename "${PR_FILE%.md}" | tr ':' '-')"

# Exit 75 is "in the queue": the callers must not park a PR that the next tick validates or merges.
# 75 and not a small number, because `set -e` passes on whatever a command in here exits with, and
# `gh` says "not signed in" with 4. state.py counts the requeues and refuses one too many.
requeue() {             # requeue [stay]     stay: it remains `passed`, and only the merge is tried again
  [ "${1:-}" = stay ] || told_over "$TOLD_FILES"
  if OUT="$(python factory/state.py requeue "$PR_FILE" "$@" 2>&1)"; then
    if [ "${1:-}" = stay ]; then
      echo "MERGE_POSTPONED: $PR_FILE stays 'passed'; the next tick tries the merge again, with no new validation"
    else
      echo "MERGE_REQUEUED: $PR_FILE is back to 'open'; the validator will rebase it if needed and judge that tree"
    fi
    exit 75
  fi
  told_over "$TOLD_FILES"
  echo "MERGE_REFUSED: not requeued, $PR_FILE needs a human: $OUT"
  exit 1
}

# --- re-check, independently -------------------------------------------------
python factory/guard.py --base "$BASE" --head "$HEAD_REF" \
  || { echo "MERGE_REFUSED: protected-path guard failed on re-check"; exit 1; }

git rev-parse --verify --quiet "$HEAD_REF" >/dev/null \
  || { echo "MERGE_REFUSED: $HEAD_REF does not exist"; exit 1; }

# The branch must actually contain the base, or the squash silently drops work that
# landed while this branch was in flight.
git merge-base --is-ancestor "$BASE" "$HEAD_REF" \
  || {
       # REQUEUE, do not park. Refusing is right - squashing a stale branch silently drops
       # whatever landed while it was in flight - but the refusal used to be terminal: the
       # PR sat at `passed`, which nothing dispatches, and every later tick reprinted this
       # line forever. Indistinguishable from an idle factory.
       #
       # The remedy the message already recommends is exactly what validate-pr does on its
       # own, so send it back rather than telling a human to do it by hand. `passed -> open`
       # is legal for this reason; validate-pr rebases before validating, so the requeued
       # PR is judged on the tree that will actually merge.
       echo "MERGE_REFUSED: $BRANCH is behind $BASE - squashing it now would silently drop whatever landed while it was in flight"
       requeue; }

# And it must be the commit that was validated, not one pushed since. gate.sh writes the record when it
# approves, and a validation that starts removes the old one. So no record means that nothing approved
# this PR since, whoever marked it `passed`, and it goes back to the validator.
HEAD_SHA="$(git rev-parse "$HEAD_REF^{commit}")"
VALIDATED="$(cat "$(validated_file "$PR_FILE")" 2>/dev/null || true)"
[ "$VALIDATED" = "$HEAD_SHA" ] \
  || { echo "MERGE_REFUSED: $BRANCH is at $HEAD_SHA, but what was validated is ${VALIDATED:-not recorded}"
       requeue; }

# --- merge -------------------------------------------------------------------
if [ "$GH" -eq 1 ]; then
  # GitHub works out `mergeable` and `mergeStateStatus` only when somebody asks, and says UNKNOWN until it has.
  # So asking is what helps: a few times here, and at the next ticks, counted.
  for ASKED in 1 2 3 4 5 6; do
    PR_JSON="$(gh pr view "$PR_NUM" --json state,mergeable,isDraft,baseRefName,mergeStateStatus,isCrossRepository,headRefOid)" \
      || { echo "MERGE_REFUSED: cannot read PR #$PR_NUM from GitHub"; exit 1; }
    PR_MERGEABLE="$(python -c "import json,sys;print(json.loads(sys.argv[1])['mergeable'])" "$PR_JSON")"
    PR_MERGE_STATE="$(python -c "import json,sys;print(json.loads(sys.argv[1]).get('mergeStateStatus') or 'UNKNOWN')" "$PR_JSON")"
    PR_STATE="$(python -c "import json,sys;print(json.loads(sys.argv[1])['state'])" "$PR_JSON")"
    case "$PR_STATE/$PR_MERGEABLE/$PR_MERGE_STATE" in OPEN/*UNKNOWN*) ;; *) break ;; esac    # of a closed one it never knows
    if [ "$ASKED" -lt 6 ]; then sleep 5; fi
  done

  # GitHub's own view of the PR, re-read here rather than taken from the labels. A label
  # says what the factory believes; `state` and `mergeable` say what GitHub will actually
  # do, and a PR closed or made conflicting since validation must not be squashed anyway.
  PR_DRAFT="$(python -c "import json,sys;print(json.loads(sys.argv[1])['isDraft'])" "$PR_JSON")"
  PR_BASE="$(python -c "import json,sys;print(json.loads(sys.argv[1])['baseRefName'])" "$PR_JSON")"

  PR_FORK="$(python -c "import json,sys;print(json.loads(sys.argv[1]).get('isCrossRepository'))" "$PR_JSON")"
  PR_HEAD="$(python -c "import json,sys;print(json.loads(sys.argv[1]).get('headRefOid'))" "$PR_JSON")"

  # GitHub merges the PR by its number, and everything here was checked on origin's branch of the
  # same name. For a fork that is somebody else's branch, so the two must be one commit.
  [ "$PR_FORK" = "False" ]      || { echo "MERGE_REFUSED: PR #$PR_NUM comes from a fork; the factory checks only branches of this repository"; exit 1; }
  [ "$PR_HEAD" = "$HEAD_SHA" ]  || { echo "MERGE_REFUSED: PR #$PR_NUM is at $PR_HEAD, but what was checked is $HEAD_SHA"; exit 1; }
  [ "$PR_STATE" = "OPEN" ]      || { echo "MERGE_REFUSED: PR #$PR_NUM is $PR_STATE"; exit 1; }
  [ "$PR_DRAFT" = "False" ]     || { echo "MERGE_REFUSED: PR #$PR_NUM is a draft"; exit 1; }
  [ "$PR_BASE" = "main" ]       || { echo "MERGE_REFUSED: PR #$PR_NUM targets '$PR_BASE', not main"; exit 1; }
  case "$PR_MERGEABLE/$PR_MERGE_STATE" in
    *UNKNOWN*)
      echo "MERGE_REFUSED: GitHub has not computed a merge state for PR #$PR_NUM yet (mergeable=$PR_MERGEABLE,"
      echo "  mergeStateStatus=$PR_MERGE_STATE). Not merging on an unknown."
      # Nothing is wrong with what was validated, and another validation would tell GitHub nothing.
      requeue stay ;;
  esac
  [ "$PR_MERGEABLE" = "MERGEABLE" ] \
    || { echo "MERGE_REFUSED: GitHub reports mergeable=$PR_MERGEABLE"; exit 1; }

  # `mergeable` AND `mergeStateStatus` are different questions, and only the second knows
  # about branch protection. A PR on a protected branch reports `mergeable=MERGEABLE`
  # (there is no conflict) and `mergeStateStatus=BLOCKED` (a required review or a required
  # status check has not happened). Checking only the first, this script sailed past every
  # pre-check and failed at `gh pr merge` with the generic "gh pr merge failed", which is
  # true and useless: a human reads it, re-runs, and gets the same thing forever, because
  # a protection rule is not a transient failure.
  #
  # Named here instead, with the remedy, because the remedy is a REPO SETTING and no
  # amount of re-running or re-validating will change it.
  case "$PR_MERGE_STATE" in
    BLOCKED)
      echo "MERGE_REFUSED: GitHub reports mergeStateStatus=BLOCKED on PR #$PR_NUM."
      echo "  Branch protection on 'main' is refusing this merge - typically a required"
      echo "  approving review, or a required status check that has not run. The factory"
      echo "  cannot satisfy either: it has no second human to review, and at level 3 the"
      echo "  merge IS the review."
      echo "  Decide deliberately: either exempt this actor from the rule, or run the"
      echo "  factory at level 2 and merge these PRs by hand. Re-running will not help."
      exit 1 ;;
    BEHIND)
      echo "MERGE_REFUSED: PR #$PR_NUM is BEHIND main - protection requires branches to be"
      echo "  up to date before merging. validate-pr rebases before it validates, so this"
      echo "  means main moved again since the verdict."
      requeue ;;
    DIRTY)
      echo "MERGE_REFUSED: PR #$PR_NUM is DIRTY - GitHub sees a conflict with main."
      exit 1 ;;
  esac

  # `gh pr merge` is the one `gh` call left outside gh_backend.py, on purpose. It performs
  # a STATE change rather than publishing prose, and its message goes as argv rather than
  # through a pipe, so neither failure mode in FACTORY_RULES.md 10.1 can reach it. What
  # landed is read back below all the same.
  TITLE="$(read_fm title)"
  gh pr merge "$PR_NUM" --squash --delete-branch --match-head-commit "$HEAD_SHA" \
    --subject "${TITLE:-factory: ${ISSUE:-$CLAIMED}}" \
    --body "Merged by factory/merge.sh from $BRANCH.
Issue: ${ISSUE:-$CLAIMED}
Checked again at the merge: protected paths and size (guard.py), up to date with $BASE, mergeable on GitHub.
Not run again: the tests, the end-to-end run and the mutations. Those passed at validation.
No human read this diff." \
    || { echo "MERGE_REFUSED: gh pr merge failed - leaving for a human"; exit 1; }

  # Bring the local checkout back in line. Without this the next branch is cut from a
  # main that is one merge behind, and the guard's merge base is a commit the remote has
  # already moved past. Nothing errors; the diff just quietly contains someone else's work.
  git fetch --quiet origin main
  if [ "$(git rev-parse --abbrev-ref HEAD)" = "main" ]; then
    git merge --ff-only origin/main >/dev/null 2>&1 || true
  else
    git update-ref refs/heads/main origin/main || true
  fi
  MERGED_SHA="$(git rev-parse --short origin/main)"
  # Read the squash commit back. The merge is the least reversible thing this factory
  # does, so one call to confirm what actually landed is cheap.
  LANDED="$(git log -1 --pretty=%s origin/main)"
  case "$LANDED" in
    *"${TITLE:-factory}"*) echo "MERGE_VERIFIED subject=$LANDED" ;;
    *) echo "MERGE_WARNING: squash subject is '$LANDED', expected to contain '${TITLE:-factory}'" ;;
  esac
else
  # A DIRTY WORKING TREE IS NOT A CONFLICT, and reporting it as one sends whoever reads
  # the log looking for a merge conflict that does not exist.
  #
  # On the file backend the root checkout is dirty for most of a lap BY DESIGN: `state.py`
  # edits `issues/<id>.md` in place and the review node writes `.factory/prs/<id>.md`, and
  # both are tracked on purpose because on this backend they ARE the state. `git merge
  # --squash` refuses when a local change would be overwritten, so the failure arrives at
  # the merge - the least reversible, most expensive step - having been caused three
  # workflows earlier by something perfectly normal.
  #
  # Detected FIRST, and named. The remedy is different in each case (commit or stash the
  # state files, versus resolve a real conflict), and a message that picks the wrong one
  # costs more than no message.
  # One pipeline, no stray commands. The first draft of this check opened with a
  # `git merge-tree` probe that this git does not support; under `set -e` its failure
  # killed the command substitution's subshell, so BLOCKERS came back EMPTY and the check
  # silently passed on the exact case it was written to catch. A guard that fails open is
  # worse than no guard, and it is the same shape as every other silent death in this
  # runner: a non-zero exit somewhere the author was not thinking about exits.
  #
  # A merge that is killed while git writes the files has staged nothing yet. It leaves the branch's new files
  # untracked, and the others as the branch has them; the last one may be cut off. Those are LEFT, and nothing is
  # wrong with the PR. The branch chooses the names, so a name proves nothing: the content has to be the branch's,
  # `*` in a name is no pattern, and the state of the factory is never one of them.
  BLOCKERS=""
  LEFT_NEW=""
  LEFT_CHANGED=""
  while IFS= read -r -d '' f; do             # -z: git quotes a name that is not ASCII, and then finds no such file
    name="$(printf %q "$f")"
    if ! git diff --quiet -- ":(literal)$f" 2>/dev/null; then
      how=modified
    elif [ -n "$(git ls-files --others --exclude-standard -- ":(literal)$f" 2>/dev/null)" ]; then
      how=untracked
    else
      continue
    fi
    case "$f" in .factory/*|issues/*) BLOCKERS="$BLOCKERS $name($how)"; continue ;; esac
    if ! git diff --quiet "$HEAD_SHA" -- ":(literal)$f" 2>/dev/null \
       && ! python factory/safegit.py begins "$HEAD_SHA" "$f" 2>/dev/null; then
      BLOCKERS="$BLOCKERS $name($how)"
    elif [ "$how" = untracked ]; then
      LEFT_NEW="$LEFT_NEW $name"
    else
      LEFT_CHANGED="$LEFT_CHANGED $name"
    fi
  done < <(git diff -z --name-only "$BASE...$BRANCH" 2>/dev/null || true)
  LEFT="$LEFT_NEW$LEFT_CHANGED"
  if [ -z "$LEFT" ] || [ -n "$BLOCKERS" ]; then told_over "$TOLD_FILES"; fi
  if [ -n "${BLOCKERS// /}" ]; then
    echo "MERGE_REFUSED: the working tree has uncommitted changes to file(s) this branch also changed: $BLOCKERS"
    echo "  This is NOT a merge conflict. Commit or stash those files and re-run the merge."
    echo "  On the file backend, issues/*.md and .factory/prs/*.md are tracked state that"
    echo "  the runner edits in place, so they are the usual cause."
    exit 1
  fi
  if [ -n "$LEFT" ]; then
    echo "MERGE_REFUSED: $BRANCH brings file(s) that are in this checkout already, and not committed:$LEFT"
    echo "  A merge that was killed leaves them like this. Each is what the branch has, or the beginning of it. These, in"
    echo "  $ROOT, take them off the disk and touch nothing else:"
    [ -z "$LEFT_NEW" ] || echo "    git --literal-pathspecs clean -f --$LEFT_NEW"
    [ -z "$LEFT_CHANGED" ] || echo "    git --literal-pathspecs restore --$LEFT_CHANGED"
    echo "  If git then names an index.lock and no git is running, the killed one left that too: delete it."
    tell_once "$TOLD_FILES" "$BRANCH brings files that are in $ROOT already, and not committed:$LEFT" "$PR_FILE is not merged" 9>&-
    requeue stay                             # counted: they may be a person's all the same, and other work waits
  fi

  # The commit below takes everything that is staged. That is this branch, and also what a merge left that was
  # killed before its commit: another PR's files, which may not have been allowed to merge.
  STAGED="$(git diff --cached --name-only --ignore-submodules=none)" || { echo "MERGE_REFUSED: cannot read what is staged"; exit 1; }
  if [ -n "$STAGED" ]; then
    echo "MERGE_REFUSED: there are staged changes in this checkout, and the merge would commit them as part of $BRANCH:"
    printf '%s\n' "$STAGED" | sed -n '1,20s/^/    /p'
    echo "  A merge that was killed leaves its branch there. Look at them, then commit them, or take them out of the"
    echo "  index AND off the disk, or the PR they are from is refused for them:"
    echo "    git restore --source=HEAD --staged --worktree -- <those files>"
    # It is this checkout that is in the way, and no PR: they all stay `passed`. The notifier may leave something
    # running, which must not keep the lock.
    tell_once merge-checkout "there are staged changes in $ROOT, and a merge would commit them" "nothing is merged" 9>&-
    exit 75
  fi

  if ! SAID="$(git checkout -q "$BASE" 2>&1)"; then
    echo "MERGE_REFUSED: could not check out $BASE - the working tree is not in a state a merge can run from: $SAID"
    # The checkout again, and no PR. A git that was killed leaves an index.lock, for example.
    tell_once merge-base "cannot check out $BASE in $ROOT: $(printf '%s\n' "$SAID" | sed -n 1p)" "nothing is merged" 9>&-
    exit 75
  fi
  told_over merge-base
  if ! git merge --squash "$HEAD_SHA"; then
    git merge --abort 2>/dev/null || true
    echo "MERGE_REFUSED: squash produced conflicts - leaving for a human"
    exit 1
  fi
  TITLE="$(read_fm title)"
  git commit -q -m "${TITLE:-factory: $ISSUE}

Merged by factory/merge.sh from $BRANCH.
Issue: $ISSUE
Checked again at the merge: protected paths and size (guard.py), up to date with $BASE.
Not run again: the tests, the end-to-end run and the mutations. Those passed at validation.
No human read this diff."
  git branch -q -D "$BRANCH" 2>/dev/null || true
  MERGED_SHA="$(git rev-parse --short HEAD)"
fi

# =============================================================================
# EVERYTHING PAST THIS LINE IS BOOKKEEPING, AND BOOKKEEPING MUST NOT BE ABLE TO
# REPORT THE MERGE AS FAILED.
# =============================================================================
# The merge is the least reversible thing this factory does, and it has now HAPPENED.
# What follows updates records to match reality. If one of those writes fails, reality is
# unchanged - the code is on the base branch either way.
#
# It used to `set -e` straight out of here. Observed end to end: the squash landed
# perfectly, the follow-up tried to move an issue that a previous failed run had parked
# at `needs-human`, that transition is correctly forbidden, and the script exited
# non-zero. The caller printed `GATE_FAIL: merge failed`, the deploy never ran, and the
# log told a human that nothing had merged while the commit sat on main.
#
# That is the worst direction for this error to point. A false "it failed" after a
# successful merge invites someone to re-run or re-implement work that already shipped.
# Report the merge, then report the bookkeeping separately and loudly.
BOOKKEEPING_FAILED=""

python factory/state.py set "$PR_FILE" state=merged \
  || BOOKKEEPING_FAILED="$BOOKKEEPING_FAILED PR-record($PR_FILE)"

if [ "$GH" -eq 1 ] && [ -z "$ISSUE" ]; then
  # GitHub itself closes what the PR's body says it closes. The factory adds no `done` to that:
  # it did not build this for that issue, and only the PR's author says it is about it.
  echo "ISSUE_NOT_MARKED: the factory did not open PR #$PR_NUM, so ${CLAIMED:-its issue} is not marked done"
elif [ "$GH" -eq 1 ]; then
  python factory/state.py set "$ISSUE" state=done \
    || BOOKKEEPING_FAILED="$BOOKKEEPING_FAILED issue($ISSUE)"
else
  python factory/state.py set "issues/$(basename "$ISSUE")" state=done 2>/dev/null \
    || python factory/state.py set "$ISSUE" state=done \
    || BOOKKEEPING_FAILED="$BOOKKEEPING_FAILED issue($ISSUE)"
fi

echo "MERGED branch=$BRANCH -> $BASE"
echo "MERGED_SHA=$MERGED_SHA"

if [ -n "$BOOKKEEPING_FAILED" ]; then
  echo "MERGE_BOOKKEEPING_FAILED:$BOOKKEEPING_FAILED"
  echo "  THE CODE IS MERGED. $MERGED_SHA is on $BASE and the deploy should run."
  echo "  What failed is the record-keeping - most often an issue already parked at"
  echo "  needs-human, which a node may never move. Fix the record by hand; do NOT"
  echo "  re-run the implementation, and do not treat this as an unmerged PR."
  echo "- $(date -u +%FT%TZ)  $PR_FILE  (merge)  merged as $MERGED_SHA but records not updated:$BOOKKEEPING_FAILED" \
    >> .factory/needs-human.md
fi

# Deployment is a separate step on purpose: a merge that also deploys makes a bad merge
# and a bad deploy the same incident. See factory/deploy.sh.
echo "NEXT: bash factory/deploy.sh"
