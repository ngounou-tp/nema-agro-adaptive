#!/usr/bin/env bash
# Commit the given files and push them, from a release job.
#   bash scripts/save_to_repo.sh "commit message" path-or-glob...
# The job has left other tracked files modified (demo/tasks_agro.json from the build, configs/project_<p>.json from
# resolve/cards): --autostash keeps them out of the way, otherwise `git pull --rebase` refuses and nothing is pushed.
# A push that still fails is reported on the run summary (the files are also in the run's artifacts).
set -uo pipefail
msg="$1"; shift
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for f in "$@"; do
  [ -e "$f" ] && git add -f "$f"
done
if git diff --cached --quiet; then
  echo "nothing new to save"
  exit 0
fi
git commit -q -m "$msg"
for i in 1 2 3 4 5; do
  if git pull -q --rebase --autostash && git push -q; then
    echo "saved in the repo: $msg"
    exit 0
  fi
  sleep $((i * 5))
done
note="Could not push \"$msg\" to the repo; the files are in this run's artifacts (bottom of the run page)."
echo "::warning::$note"
[ -n "${GITHUB_STEP_SUMMARY:-}" ] && printf '### Not saved in the repo\n\n%s\n\n' "$note" >> "$GITHUB_STEP_SUMMARY"
exit 0
