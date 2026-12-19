import backup as b, sys, tempfile, subprocess
from pathlib import Path
from unittest.mock import patch


def fake(expr):
    return [
        sys.executable,
        "-X",
        "utf8",
        "-c",
        "import time,sys\nfor i in range(14):\n print(f'\\r[1] ↑ {"
        + expr
        + "}.00MB/20.00MB 0B/s in 1s ...',end='',flush=True)\n time.sleep(.12)",
    ]


assert "停止" in b.monitor(fake("0"), 0.65)
assert "退出码 0" in b.monitor(fake("i"), 0.65)
with tempfile.TemporaryDirectory() as d, patch.object(
    b.backend, "rotate_node", return_value="test"
):
    b.BASE = Path(d)
    p = b.BASE / "test.7z"
    p.write_bytes(b"abc")
    b.DELAYS = (0, 0)
    with patch.object(b, "monitor", return_value="test") as m, patch.object(
        b.backend,
        "remote_ok",
        side_effect=[subprocess.TimeoutExpired("private", 1), False, True],
    ):
        b.upload("/private", p)
        assert m.call_count == 3 and p.exists()
    with patch.object(b, "monitor", return_value="test") as m, patch.object(
        b.backend, "remote_ok", return_value=False
    ):
        try:
            b.upload("/private", p)
        except ValueError:
            pass
        else:
            raise AssertionError
        assert m.call_count == 3 and p.exists()
    assert "private" not in (b.BASE / "upload.log").read_text(encoding="utf8")
print("PASS")
