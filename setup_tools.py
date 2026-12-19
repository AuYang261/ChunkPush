"""Fetch verified Windows x64 tools from their release pages."""
import hashlib, subprocess, tempfile, urllib.request, zipfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def fetch(url, dest, digest):
    with urllib.request.urlopen(url, timeout=90) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Unexpected release checksum")
    dest.write_bytes(data)


def install():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fetch(
            "https://github.com/qjfoidnh/BaiduPCS-Go/releases/download/v4.0.2/BaiduPCS-Go-v4.0.2-windows-x64.zip",
            tmp / "pcs.zip",
            "ce72b3155a710b7c4a2b15611c3aebd11a057d7cccf0529e7703bdde04f0aa30",
        )
        with zipfile.ZipFile(tmp / "pcs.zip") as z:
            (ROOT / "BaiduPCS-Go.exe").write_bytes(
                z.read("BaiduPCS-Go-v4.0.2-windows-x64/BaiduPCS-Go.exe")
            )
        fetch(
            "https://github.com/ip7z/7zip/releases/download/26.06/7z2606-extra.7z",
            tmp / "extra.7z",
            "396c180f12d2247c24b0b1fcd482c6fc2a2700f61211ffede1061dd971f5e104",
        )
        tool = (
            shutil.which("7z")
            or shutil.which("7za")
            or r"C:\Program Files\7-Zip\7z.exe"
        )
        subprocess.run(
            [tool, "e", str(tmp / "extra.7z"), r"x64\7za.exe", "-y"],
            cwd=tmp,
            check=True,
        )
        shutil.copyfile(tmp / "7za.exe", ROOT / "7za.exe")


if __name__ == "__main__":
    install()
