from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
import backup as b

t = b.Transfer(100 * b.M)
t.done = 80 * b.M
t.size = 5 * b.M
t.pack_size = 10 * b.M
t.elapsed = lambda: 108000

t.rate.add(1, "2MB")
panel = t.status(0, True)
for eta in ("00:00:03", "00:00:05", "00:00:10"):
    assert eta in panel
assert "00:00:09" in t.status(2 * b.M, True)
with TemporaryDirectory() as tmp:
    root = Path(tmp)
    state = root / "state.json"
    groups = [[("item", b.M, 0)]] * 124
    done = {f"{i:05}共00124": [["p", 1, "hash"]] for i in range(1, 107)}
    job = dict(folder="/mock", done=done)
    output = StringIO()
    with redirect_stdout(output), patch.object(
        b.backend, "remote_ok", return_value=True
    ), patch.object(b, "phase") as phase:
        b.describe_job(root, groups, job, state, 4 * b.M)
        state.touch()
        b.describe_job(root, groups, job, state, 4 * b.M)
        b.verify_done("/mock", done)
        assert phase.call_count == 106 and "106/106" in phase.call_args.args[0]
    for text in ("新建全量备份", "继续上传", "106/124", "107/124", "18.00 MiB"):
        assert text in output.getvalue()
print("PASS")
