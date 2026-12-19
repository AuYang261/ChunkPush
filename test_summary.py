import backup as b
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

out = StringIO()
with redirect_stdout(out), patch.object(
    b, "live_console", return_value=True
), patch.object(b.shutil, "get_terminal_size", return_value=(100, 30)):
    board = b.Dashboard()
    board.draw("first\\nsecond".replace("\\n", "\n"))
    board.clear()
    board.clear()
assert out.getvalue().count("\033[1A\033[2K") == 2
assert "2.00 MiB/s" in b.summary_line("test", 4 * b.M, 2)
print("PASS")
