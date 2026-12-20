import backup as b

t = b.Transfer(20 * b.M)
t.elapsed = lambda: 10
t.done = 4 * b.M
t.baseline = 2 * b.M
t.size = 2 * b.M
t.pack_size = 4 * b.M
t.pack_done = 2 * b.M
t.package, t.packages, t.volume, t.volumes, t.attempt = 2, 6, 2, 2, 1
t.rate.add(1, "1MB")
panel = t.status(b.M, True)
for entry in ("50.00%", "75.00%", "25.00%", "00:00:15", "00:00:01", "分卷 2/2"):
    assert entry in panel, panel

print("PASS")
