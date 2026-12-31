#!/usr/bin/env bash
# Get the exact commit of the AndesOps engine that this version of the action was tested with.
# Git checks the content against the commit identifier, so it cannot change later.
set -euo pipefail

commit=$(cut -d' ' -f1 "$(dirname "$0")/../engine.txt")
engine=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/andesops.XXXXXX")
export GIT_TERMINAL_PROMPT=0
git init -q "$engine"
git -C "$engine" fetch -q --depth 1 https://github.com/AndesOps/andesops "$commit"
git -C "$engine" checkout -q --detach FETCH_HEAD
if [[ $(git -C "$engine" rev-parse HEAD) != "$commit" ]]; then
  echo "::error title=AndesOps::The engine does not match the expected commit." >&2
  exit 1
fi
echo "$engine/src"
