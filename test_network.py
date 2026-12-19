from unittest.mock import patch, Mock
import sys, time
import backup as b
import network_watch as nw

with patch.object(
    nw,
    "fingerprint",
    side_effect=[("same", "wifi1"), ("same", "wifi2"), ("same", "wifi2")],
), patch.object(time, "sleep"):
    w = nw.Watch()
    w.next_check = 0
    try:
        w.poll()
    except nw.NetworkChanged:
        pass
    else:
        raise AssertionError
with patch.object(b, "watch", Mock()), patch.object(
    b, "DELAYS", (0, 0, 0)
), patch.object(b, "event"), patch.object(
    b.backend, "rotate_node", return_value="test"
) as rotate, patch.object(
    b.backend, "select_node"
) as reset:
    b.watch.poll.side_effect = nw.NetworkChanged
    t = time.monotonic()
    try:
        b.monitor([sys.executable, "-c", "import time;time.sleep(15)"], 30)
    except nw.NetworkChanged:
        pass
    else:
        raise AssertionError
    assert time.monotonic() - t < 5
    operation = Mock(side_effect=["fail", "fail", nw.NetworkChanged(), True])
    b.retry("demo", operation, True)
    assert operation.call_count == 4
    rotate.assert_called_once()
    reset.assert_called_once_with(0)
print("PASS")
