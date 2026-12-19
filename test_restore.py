import backup as b
from pathlib import Path
import tempfile, os, shutil

with tempfile.TemporaryDirectory(dir=b.BASE.parent) as tmp:
    top = Path(tmp)
    root = top / "source"
    (root / "相 册").mkdir(parents=True)
    (root / "相 册" / "@中文.jpg").write_bytes(os.urandom(2000))
    (root / "视频.mp4").write_bytes(os.urandom(2500000))
    b.WORK = top / "work"
    b.WORK.mkdir()
    cloud = top / "cloud"
    cloud.mkdir()
    b.backend.query = lambda *a: ""
    b.backend.remote_ok = lambda d, n, s: (cloud / n).stat().st_size == s

    def send(folder, p):
        if p.suffix == ".001" and not list(cloud.glob("*.001")):
            shutil.copy(p, cloud)
            raise InterruptedError
        shutil.copy(p, cloud)

    b.upload = send
    password = "test-only-12345"
    args = root, b.scan(root, b.M), b.M, "/test", "fake", password
    try:
        b.backup(*args)
    except InterruptedError:
        pass
    b.backup(*args)
    out = top / "out"
    for row in next(cloud.glob("*.txt")).read_text(encoding="utf8").splitlines():
        digest, name = row.split("  ")
        p = cloud / name
        assert b.sha(p) == digest
        if p.suffix in (".7z", ".001"):
            b.seven(cloud, password, "x", name, "-o" + str(out))
    for p in root.rglob("*"):
        if p.is_file():
            assert p.read_bytes() == (out / p.relative_to(root)).read_bytes()
    print("PASS")
