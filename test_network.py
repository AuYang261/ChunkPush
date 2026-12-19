import backup as b
from unittest.mock import patch, Mock
from contextlib import redirect_stdout
from io import StringIO

out = StringIO()
with redirect_stdout(out), patch.object(
    b, "live_console", return_value=True
), patch.object(b, "DELAYS", (0.05, 0.05)), patch.object(
    b, "event"
) as log, patch.object(
    b.backend, "rotate_node", return_value="test"
) as rotate:
    op = Mock(side_effect=["fail", "fail", True])
    b.retry("demo", op, True)
    rotate.assert_called_once()
    assert op.call_count == 3 and log.call_count == 3
    assert "换至 test" in out.getvalue() and out.getvalue().endswith("\033[2K")
print("PASS")
