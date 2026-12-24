# Sourced by gate.sh and merge.sh: what holds the merge of a PR, and where that is written down.
#
# One copy, because each of the two used to work it out for itself, by the PR record's `issue`
# alone. A model writes that field, and `issue: 3` for `0003-widget` merged a held PR
# (coleam00-skills#69).

# The hold itself. gate.sh writes this file whenever it passes a PR and refuses the auto-merge,
# whatever the reason: `passed` is all the dispatcher looks at, so a hold that is only a line in a
# log lasts until the next tick.
hold_file() {           # hold_file <pr-target>
  printf '.factory/holds/%s.txt' "$(basename "${1%.md}" | tr ':' '-')"
}

# The commit that was validated. gate.sh writes it when it approves and at no other time, run-workflow.sh
# removes it when the next validation starts, and merge.sh merges no other: a push after the verdict is
# code that nothing here has judged. state.py keeps its count of requeues beside it.
validated_file() {      # validated_file <pr-target>
  printf '.factory/validated/%s.txt' "$(basename "${1%.md}" | tr ':' '-')"
}

# The assumptions that hold a PR, into ASSUMPTION_FILES, one per line. ASSUMPTIONS_UNMAPPED=1 when
# it cannot be told whose they are: then it is all of them, because one may be this PR's.
#
# run-workflow.sh files them under its ISSUE_ID. It also names the branch it cuts factory/<ISSUE_ID>
# and the file-backend record <ISSUE_ID>.md, so those two are looked up as well as the issue.
# `-e`, not `-s`: an empty file is a write that went wrong, not an assumption that was withdrawn.
find_assumptions() {    # find_assumptions <pr-target> <branch> <issue>
  local dir=".factory/assumptions" key f
  ASSUMPTION_FILES=""
  ASSUMPTIONS_UNMAPPED=0
  for key in "$(basename "${1%.md}")" "${2#factory/}" \
             "$(basename "${3%.md}" | sed 's/^gh:issue:/issue-/')"; do
    f="$dir/$key.txt"
    if [ -n "$key" ] && [ -e "$f" ]; then
      case "$ASSUMPTION_FILES" in *"$f"*) ;; *) ASSUMPTION_FILES="$ASSUMPTION_FILES$f"$'\n' ;; esac
    fi
  done
  if [ -n "$ASSUMPTION_FILES" ]; then return 0; fi

  # Nothing under any of its names. That settles it only if one of the names is good.
  case "$3" in
    "") ;;
    gh:issue:*) return 0 ;;
    *) case "$2" in factory/*) return 0 ;; esac
       if [ -e "$3" ]; then return 0; fi ;;
  esac
  for f in "$dir"/*.txt; do
    if [ -e "$f" ]; then ASSUMPTION_FILES="$ASSUMPTION_FILES$f"$'\n'; ASSUMPTIONS_UNMAPPED=1; fi
  done
}
