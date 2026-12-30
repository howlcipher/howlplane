#!/usr/bin/env bash
# Verify the source-built runtime independently of its self-reported version.
set -euo pipefail
if [[ "$#" != 1 ]]; then
  echo 'usage: verify_frame_runtime.sh HOWLFRAME_BINARY' >&2
  exit 1
fi
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
revision="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["tested_runtime_revision"])' "$root/integrations/howlframe/ARTIFACT_PROVENANCE.json")"
metadata="$(go version -m "$1")"
printf '%s\n' "$metadata" | awk -F '\t' -v revision="$revision" '
  $2 == "path" && $3 == "github.com/howlcipher/howlframe" { path++ }
  $2 == "build" && $3 == "vcs=git" { vcs++ }
  $2 == "build" && $3 == "vcs.revision=" revision { rev++ }
  $2 == "build" && $3 == "vcs.modified=false" { clean++ }
  END { exit !(path == 1 && vcs == 1 && rev == 1 && clean == 1) }
' || { echo 'HowlFrame build identity does not match the pinned clean source revision' >&2; exit 1; }
version="$("$1" --version)" || { echo 'HowlFrame version command failed' >&2; exit 1; }
if [[ "$version" != $'HowlFrame 0.4.0\nHFBC format: 2' ]]; then
  echo 'HowlFrame runtime version or HFBC format mismatch' >&2
  exit 1
fi
printf 'Verified HowlFrame 0.4.0 HFBC2 runtime at %s\n' "$revision"
