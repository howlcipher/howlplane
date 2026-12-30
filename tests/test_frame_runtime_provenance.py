"""The CI runtime identity must agree with the pinned clean release source."""

import json
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "integrations/howlframe/ARTIFACT_PROVENANCE.json").read_text())["tested_runtime_revision"]


@pytest.mark.parametrize("revision,modified,module,vcs,version,format_version,version_exit,expected", [
    (PIN, "false", "github.com/howlcipher/howlframe", "git", "0.4.0", 2, 0, 0),
    ("41d56cecd9e8f936cf9da35240331ab7da0244cd", "false", "github.com/howlcipher/howlframe", "git", "0.4.0", 2, 0, 1),
    (PIN, "true", "github.com/howlcipher/howlframe", "git", "0.4.0", 2, 0, 1),
    ("", "false", "github.com/howlcipher/howlframe", "git", "0.4.0", 2, 0, 1),
    (PIN, "false", "github.com/howlcipher/howlframe", "git", "0.4.0", 1, 0, 1),
    (PIN, "false", "example.invalid/runtime", "git", "0.4.0", 2, 0, 1),
    (PIN, "false", "github.com/howlcipher/howlframe", "", "0.4.0", 2, 0, 1),
    (PIN, "false", "github.com/howlcipher/howlframe", "git", "0.1.0", 2, 0, 1),
    (PIN, "false", "github.com/howlcipher/howlframe", "git", "0.4.0", 2, 1, 1),
])
def test_runtime_build_identity(tmp_path, revision, modified, module, vcs, version, format_version,
                                version_exit, expected):
    go = tmp_path / "go"
    go.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' '\tpath\t{module}' "
        f"'\tbuild\tvcs={vcs}' "
        f"'\tbuild\tvcs.revision={revision}' '\tbuild\tvcs.modified={modified}'\n"
    )
    go.chmod(0o755)
    frame = tmp_path / "howlframe"
    frame.write_text(f"#!/bin/sh\nprintf 'HowlFrame {version}\\nHFBC format: {format_version}\\n'\nexit {version_exit}\n")
    frame.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run(["bash", str(ROOT / "scripts/verify_frame_runtime.sh"), str(frame)],
                            env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == expected, result.stdout + result.stderr
