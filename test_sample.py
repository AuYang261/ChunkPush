import tempfile, shutil, os
from pathlib import Path
import backup as b
import verify_sample as v
from unittest.mock import Mock

with tempfile.TemporaryDirectory(dir=b.BASE.parent) as tmp:
    root = Path(tmp)
    cloud = root / "cloud"
    cloud.mkdir()
    src = root / "src"
    src.mkdir()
    password = "sample-test-123"
    api = Mock()

    def fetch(folder, name, target):
        return Path(shutil.copyfile(cloud / name, target / name))

    api.download.side_effect = fetch
    manifest = ""
    sizes = {}
    for i, size in enumerate((1100000, 420000), 1):
        path = src / f"文件{i}.dat"
        path.write_bytes(os.urandom(size))
        stage = root / str(i)
        stage.mkdir()
        batch = [(path.name, size, path.stat().st_mtime_ns)]
        files = b.pack(src, batch, stage, f"{i:05}共00002", b.M, password)
        for f in files:
            shutil.copy(f, cloud)
            sizes[f.name] = (f.stat().st_size, 0)
            manifest += f"{b.sha(f)}  {f.name}\n"
        total, parts = v.smallest("/", manifest, sizes, lambda d, n: sizes[n][0])
        assert len(parts) == (2 if i == 1 else 1)
        with tempfile.TemporaryDirectory(dir=root) as d:
            assert v.restore(api, "/", Path(d), parts, password, b.seven, b.sha) == (
                1,
                size,
            )
            assert b.sha(Path(d) / "restored" / path.name) == b.sha(path)
    (cloud / parts[0][0]).write_bytes(b"x" * total)
    try:
        v.restore(api, "/", root, parts, password, b.seven, b.sha)
    except ValueError as e:
        assert "SHA-256" in str(e)
    else:
        raise AssertionError
print("PASS")

with tempfile.TemporaryDirectory() as d:
    source = Path(d) / "src"
    restored = Path(d) / "restored"
    for base in (source, restored):
        for sub in ("目录一", "目录二", "目录三", "目录四"):
            (base / sub).mkdir(parents=True)
            (base / sub / "同名.jpg").write_bytes(b"abcd")
    (source / "目录二" / "同名.jpg").write_bytes(b"abce")
    (source / "目录三" / "同名.jpg").unlink()

    def read_test(p):
        if p == source / "目录四" / "同名.jpg":
            raise PermissionError()
        return b.sha(p)

    results = v.compare_originals(restored, source, read_test, 4)
    assert results == {"一致": 1, "缺失": 1, "内容不同": 1, "读取失败": 1}
print("Original comparison PASS")
