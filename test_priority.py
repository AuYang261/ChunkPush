"""Check both upload policies without touching a real account."""
import os, tempfile
import baidu

with tempfile.TemporaryDirectory() as d:
    os.environ["BAIDUPCS_GO_CONFIG_DIR"] = d
    baidu.priority(True)
    baidu.priority(False)
print("PASS")
