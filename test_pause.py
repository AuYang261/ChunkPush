import backup as b, sys
from unittest.mock import patch

for resumed, count in [(True, 1), (False, 2)]:
    with patch.object(b.getpass, "getpass", return_value="test-password") as ask:
        b.request_password(resumed)
        assert ask.call_count == count
keys = iter([True] + [False] * 9 + [True])
with patch.object(b, "pause_key", side_effect=lambda: next(keys, False)):
    result = b.monitor([sys.executable, "-c", "import time;time.sleep(.18)"], 0.75)
    assert "退出码 0" in result and b.transfer.paused > 1
t = b.Transfer(100)
t.started -= 10
t.baseline = t.done = 40
t.size = 60
t.rate.add(1, "2B")
assert "00:00:10" in t.status(20, True)
print("PASS")
