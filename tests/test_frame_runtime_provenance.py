"""The CI runtime identity must agree with the pinned clean release source."""

import json
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "integrations/howlframe/ARTIFACT_PROVENANCE.json").read_text())["tested_runtime_revision"]


@pytest.mark.parametrize("revision,modified,format_version,expected", [
    (PIN, "false", 2, 0),
    ("41d56cecd9e8f936cf9da35240331ab7da0244cd", "false", 2, 1),
    (PIN, "true", 2, 1),
    ("", "false", 2, 1),
    (PIN, "false", 1, 1),
])
def test_runtime_build_identity(tmp_path, revision, modified, format_version, expected):
    go = tmp_path / "go"
    go.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' '\tpath\tgithub.com/howlcipher/howlframe' "
        "'\tbuild\tvcs=git' "
        f"'\tbuild\tvcs.revision={revision}' '\tbuild\tvcs.modified={modified}'\n"
    )
    go.chmod(0o755)
    frame = tmp_path / "howlframe"
    frame.write_text(f"#!/bin/sh\nprintf 'HowlFrame 0.4.0\\nHFBC format: {format_version}\\n'\n")
    frame.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run(["bash", str(ROOT / "scripts/verify_frame_runtime.sh"), str(frame)],
                            env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == expected, result.stdout + result.stderr
