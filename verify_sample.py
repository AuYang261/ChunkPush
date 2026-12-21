"""Restore a single whole package from a completed snapshot."""
import re, shutil, tempfile, getpass
from pathlib import Path

MARKER = "已完成_仅解压下列有效包_SHA256.txt"
ROW = re.compile(
    r"([a-fA-F0-9]{64})  ((\d{5,})共(\d{5,})_(?:独立解压\.7z|分卷_集齐后打开001\.7z\.(\d{3,})))"
)


def smallest(folder, manifest, entries, exact_size):
    groups = {}
    missing = []
    for line in manifest.splitlines():
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError("无法识别校验清单格式")
        digest, name, index, total, volume = match.groups()
        if name not in entries:
            missing.append(name)
        groups.setdefault(index, []).append((int(volume or 0), name, digest.lower()))
    if missing:
        raise ValueError(f"清单中有 {len(missing)} 个文件不在远端列表中，首个为 {missing[0]}")
    if not groups:
        raise ValueError("清单为空")
    candidates = []
    for rows in groups.values():
        rows.sort()
        numbers = [r[0] for r in rows]
        if numbers != [0] and numbers != list(range(1, len(rows) + 1)):
            raise ValueError("分卷编号缺失或重复")
        lower = sum(max(0, entries[n][0] - entries[n][1]) for _, n, _ in rows)
        candidates.append((lower, rows))
    best = None
    for lower, rows in sorted(candidates):
        if best and lower >= best[0]:
            break
        parts = [(n, h, exact_size(folder, n)) for _, n, h in rows]
        size = sum(r[2] for r in parts)
        if not best or size < best[0]:
            best = size, parts
    return best


def inspect(backend, folder, tmp):
    entries = backend.files(folder)
    if MARKER not in entries:
        raise ValueError("未找到完成清单，请选择已完成的备份或检查连接。")
    if entries[MARKER][0] > 64 * 1024**2:
        raise ValueError("清单过大")
    marker = backend.download(folder, MARKER, tmp)
    if marker.stat().st_size != backend.exact_size(folder, MARKER):
        raise ValueError("清单下载不完整")
    return smallest(
        folder, marker.read_text(encoding="utf-8-sig"), entries, backend.exact_size
    )


def restore(backend, folder, tmp, parts, password, seven, sha):
    for name, digest, size in parts:
        print("下载并核对 SHA-256", name, flush=True)
        path = backend.download(folder, name, tmp)
        if path.stat().st_size != size or sha(path) != digest:
            raise ValueError("密文大小或 SHA-256 不符，停止解压")
    out = tmp / "restored"
    out.mkdir()
    print("正在实际解压到临时目录…", flush=True)
    seven(tmp, password, "x", "-aos", "-o" + str(out), str(tmp / parts[0][0]))
    sizes = [p.stat().st_size for p in out.rglob("*") if p.is_file()]
    if not sizes:
        raise ValueError("解压未得到文件")
    return len(sizes), sum(sizes)


def run(c, backend, work, seven, sha, human):
    backend.login()
    parent = c["dest"]
    folders = backend.directories(parent)
    if not folders:
        raise ValueError("当前远端父目录下没有找到备份，请检查设置或网络。")
    for i, name in enumerate(folders, 1):
        print(i, name)
    choice = int(input("选择备份 [1 最新，0 返回] > ") or "1")
    if not choice:
        return
    if not 1 <= choice <= len(folders):
        raise ValueError("编号无效")
    folder = parent + "/" + folders[choice - 1]
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as d:
        tmp = Path(d)
        print("读取远端清单并比较完整包大小…", flush=True)
        size, parts = inspect(backend, folder, tmp)
        print(
            f"最小包 {parts[0][0]}  共 {len(parts)} 卷  下载 {human(size)}  临时空间约 {human(size*2)}"
        )
        if shutil.disk_usage(tmp).free < size * 2 + 128 * 1024**2:
            raise ValueError("暂存空间不足")
        password = getpass.getpass("输入解压密码开始下载验证（回车取消）> ")
        if not password:
            return
        count, total = restore(backend, folder, tmp, parts, password, seven, sha)
    print(f"抽检通过。密文大小及 SHA-256 一致，成功解压 {count} 个文件，共 {human(total)}。临时文件已清理。")
