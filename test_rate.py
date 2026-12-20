import backup as b

t = b.Transfer(200 * b.M)
t.size = t.pack_size = 100 * b.M
assert "剩余约 —" in t.status(0, False)
for second in range(1, 61):
    t.rate.add(second, "2MB" if second <= 30 else "6MB")
assert t.rate.estimate == 4 * b.M
assert "00:00:50" in t.status(0, True)
for second in range(61, 150):
    t.rate.add(second, "0B")
assert "00:00:50" in t.status(0, False)
t.rate.add(220, "5MB")
assert "00:00:40" in t.status(0, True)
t.rate.add(222, "2MB")
assert t.rate.estimate == 3 * b.M
print("PASS")
