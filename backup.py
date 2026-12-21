"""Manual, independent 7z snapshots. Only disposable staging and resume state live here."""
import os, re, shutil, subprocess, hashlib, getpass, json, secrets, datetime, tempfile
from pathlib import Path

import sys
import math

TOOLS = Path(__file__).resolve().parent
BASE = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else TOOLS
CONFIG = BASE / "settings.json"
DEFAULTS = dict(source="", low=False, dest="/加密备份", mb=4096, stall=180, retries=5)

WORK = BASE / "work"
import baidu as backend
import verify_sample

ZIP = TOOLS / "7za.exe"
M = 1024**2


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def scan(root, limit):
    check(
        root.is_dir()
        and not WORK.is_relative_to(root)
        and not root.is_relative_to(BASE),
        "请选择独立于工具目录的源文件夹",
    )
    groups, batch, size = [], [], 0

    def fail(err):
        raise err

    for folder, dirs, files in os.walk(root, onerror=fail):
        dirs.sort()
        directories = set(dirs)
        for name in dirs + sorted(files):
            path = Path(folder) / name
            s = path.lstat()
            check(
                not getattr(s, "st_file_attributes", 0) & 1024, f"发现链接或重解析点，请先检查 {path}"
            )
            if name in directories:
                continue
            if batch and (size + s.st_size > limit or len(batch) >= 5000):
                groups.append(batch)
                batch, size = [], 0
            batch.append((str(path.relative_to(root)), s.st_size, s.st_mtime_ns))
            size += s.st_size
    if batch:
        groups.append(batch)
    check(groups, "目录没有文件")
    return groups


def seven(root, password, *args):
    # Pipe password rather than exposing it in the process command line.
    p = subprocess.run(
        [ZIP, *args, *(["-p"] if args[0] == "a" else []), "-sccUTF-8"],
        cwd=root,
        input=(password + "\n").encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if p.returncode:
        print(p.stdout.decode("utf8", "replace")[-700:])
        raise ValueError("7-Zip 操作失败，已停止")


def pack(root, batch, stage, name, limit, password):
    listing = stage / "paths.txt"
    listing.write_text("".join(x[0] + "\n" for x in batch), encoding="utf8")
    target = stage / (name + ".7z")
    seven(
        root,
        password,
        "a",
        "-t7z",
        "-mx=0",
        "-mhe=on",
        "-scsUTF-8",
        "-spd",
        f"-v{limit}b",
        str(target),
        "@" + str(listing),
    )
    volumes = sorted(stage.glob(target.name + ".*"), key=lambda x: int(x.suffix[1:]))
    check(volumes, "没有生成分卷")
    parts = []
    for v in volumes:
        suffix = "_独立解压.7z" if len(volumes) == 1 else "_分卷_集齐后打开001.7z" + v.suffix
        parts.append(v.rename(stage / (name + suffix)))
    seven(stage, password, "t", str(parts[0]))
    for path, size, stamp in batch:
        s = (root / path).stat()
        check((size, stamp) == (s.st_size, s.st_mtime_ns), "打包时源文件发生变化")
    return parts


import codecs
import threading
import time

STALL = 180
DELAYS = (30, 60, 120, 240, 480)


def event(message):
    try:
        with (BASE / "upload.log").open("a", encoding="utf8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")
    except OSError:
        print("无法写入上传日志")


import psutil


def duration(seconds):
    h, r = divmod(int(max(0, seconds)), 3600)
    return f"{h:02}:{r//60:02}:{r%60:02}"


def pause_key():
    if not sys.stdin or not sys.stdin.isatty():
        return False
    import msvcrt

    return msvcrt.kbhit() and msvcrt.getwch().lower() == "p"


from collections import deque


class RollingRate:
    """Time-weighted client reports, ignoring intervals without telemetry."""

    def __init__(self):
        self.samples = deque()
        self.last = None
        self.estimate = 0

    def add(self, now, speed):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([KMGT]?B)", speed)
        if not m:
            return
        rate = float(m[1]) * 1024 ** ("B", "KB", "MB", "GB", "TB").index(m[2])
        start = (
            self.last if self.last is not None and 0 < now - self.last <= 5 else now - 1
        )
        self.last = now
        self.samples.append((start, now, rate))
        cutoff = now - 60
        while self.samples and self.samples[0][1] <= cutoff:
            self.samples.popleft()
        if rate > 0:
            span = sum(end - max(begin, cutoff) for begin, end, _ in self.samples)
            self.estimate = (
                sum(
                    (end - max(begin, cutoff)) * value
                    for begin, end, value in self.samples
                )
                / span
            )


class Transfer:
    def __init__(self, total=0):
        self.total = total
        self.rate = RollingRate()
        self.pack_start = self.files = 0
        self.package = self.packages = self.volume = self.volumes = 1
        self.pack_size = self.pack_done = self.attempt = self.part_start = 0
        self.started = time.monotonic()
        self.paused = self.done = self.baseline = self.size = 0

    def elapsed(self):
        return max(0, time.monotonic() - self.started - self.paused)

    def status(self, current, fresh):
        elapsed = self.elapsed()
        progress = self.done + min(self.size, max(0, current))
        rate = self.rate.estimate
        rate_text = human(rate) + "/s" if rate else "—"
        if rate and not fresh:
            rate_text += "（保留上次估算）"

        def remaining(amount):
            if amount <= 0:
                return "00:00:00"
            return duration(math.ceil(amount / rate)) if rate else "—"

        sent = progress - self.done
        pack_time = elapsed - self.pack_start
        seconds = max(0, elapsed - self.part_start)
        eta = remaining(self.total - progress)
        pack_eta = remaining(self.pack_size - self.pack_done - sent)
        part_eta = remaining(self.size - sent)

        def row(title, amount, total):
            pct = min(1, amount / max(1, total))
            filled = int(pct * 16)
            bar = "#" * filled + "-" * (16 - filled)
            return f"{title} [{bar}] {pct:6.2%}  {human(amount)} / {human(total)}"

        return "\n".join(
            [
                f"包 {self.package}/{self.packages}   {self.files} 个文件   分卷 {self.volume}/{self.volumes}   尝试 {self.attempt}/{len(DELAYS)+1}",
                row("本卷", sent, self.size),
                row("本包", self.pack_done + sent, self.pack_size or self.size),
                row("总体", progress, self.total),
                f"近 60 秒平均 {rate_text}",
                f"本卷用时 {duration(seconds)}   本卷剩余约 {part_eta}",
                f"本包用时 {duration(pack_time)}   本包剩余约 {pack_eta}",
                f"本次用时 {duration(elapsed)}   全部剩余约 {eta}",
            ]
        )


def human(value):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.2f} {unit}"
        value /= 1024


def live_console():
    if not sys.stdout.isatty():
        return False
    if os.name != "nt":
        return True
    import ctypes

    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(k.GetStdHandle(-11))
    mode = ctypes.c_ulong()
    return bool(
        k.GetConsoleMode(handle, ctypes.byref(mode))
        and k.SetConsoleMode(handle, mode.value | 4)
    )


class Dashboard:
    def __init__(self):
        self.live = live_console()
        self.lines = 0

    def clear(self):
        if self.lines:
            # Erase only our own rows, leaving previous completion summaries intact.
            print("\r" + ("\033[1A\033[2K" * self.lines), end="", flush=True)
            self.lines = 0

    def draw(self, text, compact=None):
        if not self.live:
            return 10
        self.clear()
        width, height = shutil.get_terminal_size()
        if compact and (width < 76 or height < 12):
            text = compact
        elif (width < 76 or height < 12) and "\n" in text:
            text = " ".join(text.splitlines()[1].split()[:3]) + "  P 暂停"
            if width < 44:
                text = "P 暂停"
        import unicodedata

        def fit(line):
            cells = 0
            for i, ch in enumerate(line):
                cells += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
                if cells >= width:
                    return line[:i]
            return line

        text = "\n".join(fit(line) for line in text.splitlines())
        print(text, flush=True)
        self.lines = len(text.splitlines())
        return 1


from contextlib import contextmanager


@contextmanager
def phase(text):
    board = Dashboard()
    if board.live:
        board.draw(text)
    try:
        yield
    finally:
        board.clear()


def summary_line(label, size, elapsed):
    rate = human(size / elapsed) + "/s" if elapsed >= 0.01 else "—"
    return f"[完成] {label}  |  {human(size)}  |  用时 {duration(elapsed)}  |  平均 {rate}"


transfer = Transfer()


def wait_for_resume(proc, board, display):
    child = psutil.Process(proc.pid)
    start = time.monotonic()
    child.suspend()
    try:
        redraw = 0
        panel = transfer.status(display[0], False)
        while True:
            if time.monotonic() >= redraw:
                paused = duration(time.monotonic() - start)
                board.draw(
                    panel + f"\n已暂停 {paused}  |  P 继续  |  Ctrl+C 返回菜单",
                    f"已暂停 {paused}  P 继续",
                )
                redraw = time.monotonic() + 1
            if pause_key() or proc.poll() is not None:
                break
            time.sleep(0.12)
    finally:
        if proc.poll() is None:
            child.resume()
        transfer.paused += time.monotonic() - start


def monitor(command, timeout):
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    transfer.rate.last = None
    last = time.monotonic()
    sampled = 0.0
    peak = -1
    display = (0, False)
    reason = ""

    def read():
        nonlocal peak, last, reason, display, sampled
        decoder = codecs.getincrementaldecoder("utf8")("replace")
        tail = ""
        while True:
            chunk = proc.stdout.read1(8192)
            lines = re.split(r"[\r\n]", tail + decoder.decode(chunk, final=not chunk))
            tail = lines.pop()[-4096:] if chunk else ""
            for line in lines:
                m = backend.PROGRESS.search(line)
                if m:
                    amount, unit, total, speed = m.groups()
                    current = float(amount) * 1024 ** (
                        "B",
                        "KB",
                        "MB",
                        "GB",
                        "TB",
                    ).index(unit)
                    if current > peak:
                        peak = current
                        last = time.monotonic()
                    sampled = time.monotonic()
                    transfer.rate.add(sampled, speed)
                    display = (current, bool(re.search(r"[1-9]", speed)))
                elif line:
                    msg = backend.diagnostic(line)
                    if msg != "客户端未返回可识别的成功信息":
                        reason = msg
            if not chunk:
                return

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    stalled = False
    redraw = 0
    board = Dashboard()
    try:
        while proc.poll() is None:
            if pause_key():
                try:
                    wait_for_resume(proc, board, display)
                    display = (display[0], False)
                except psutil.NoSuchProcess:
                    break
                last = time.monotonic()
                redraw = 0
            if time.monotonic() >= redraw:
                gap = int(max(0, time.monotonic() - last))
                panel = (
                    transfer.status(
                        display[0],
                        display[1] and time.monotonic() - sampled < 5,
                    )
                    + f"\n无进展 {gap}/{timeout:g}s   P 暂停/继续   Ctrl+C 返回菜单"
                )
                redraw = time.monotonic() + board.draw(panel)
            if time.monotonic() - last >= timeout:
                stalled = True
                break
            try:
                proc.wait(timeout=min(0.2, timeout / 4))
            except subprocess.TimeoutExpired:
                pass
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        reader.join()
        proc.stdout.close()
        board.clear()
    if stalled:
        return f"{timeout:g} 秒未见上传量增加，已停止本次上传子进程"
    return reason or f"客户端退出码 {proc.returncode}"


def retry(label, operation, uploading=False):
    failures = 0
    for attempt in range(len(DELAYS) + 1):
        try:
            result = operation()
            if result is True:
                return
            reason = result or "远端大小未确认"
        except (OSError, subprocess.SubprocessError) as e:
            reason = type(e).__name__
        if attempt == len(DELAYS):
            event(f"{label}：{reason}，重试已用尽，已保留进度")
            raise ValueError(f"{reason}，重试已用尽，选择 2 可继续")
        node = ""
        if uploading:
            failures += 1
            if failures >= 2:
                node = "  换至 " + backend.rotate_node()
                event("连续两次上传未确认，" + node.strip())
                failures = 0
        seconds = DELAYS[attempt]
        count = f"{attempt+1}/{len(DELAYS)}"
        event(f"{label}：{reason}，{seconds} 秒后自动重试 {count}")
        board = Dashboard()
        until = time.monotonic() + seconds
        try:
            while True:
                left = until - time.monotonic()
                if left <= 0:
                    break
                countdown = f"{left:.0f}s 后重试 {count}"
                board.draw(
                    f"{label}\n{reason}\n{countdown}{node}  |  Ctrl+C 取消",
                    countdown + node,
                )
                time.sleep(min(1, left))
        finally:
            board.clear()


def upload(folder, path):
    size = path.stat().st_size
    transfer.size = size
    transfer.attempt = 0
    start = transfer.elapsed()
    label = f"包 {transfer.package}/{transfer.packages}"
    if path.suffix == ".txt":
        label = "校验清单"
    elif transfer.volumes > 1:
        label += f" · 卷 {transfer.volume}/{transfer.volumes}"
    else:
        label += f" · {transfer.files} 个文件"

    def send():
        transfer.attempt += 1
        transfer.part_start = transfer.elapsed()
        reason = monitor(backend.command(path, folder), STALL)
        with phase("正在核对远端大小…"):
            verified = backend.remote_ok(folder, path.name, size)
        if verified:
            print(summary_line(label, size, transfer.elapsed() - start), flush=True)
            return True
        return reason + "，远端大小未确认"

    retry("上传 " + path.name, send, uploading=True)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * M), b""):
            h.update(block)
    return h.hexdigest()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def request_password(resuming):
    prompt = "续传密码（输入一次）> " if resuming else "独立解压密码（至少12位可打印 ASCII 字符）> "
    password = getpass.getpass(prompt)
    check(
        len(password) >= 12
        and password.isascii()
        and password.isprintable()
        and password == password.strip(),
        "密码不符合要求",
    )
    if not resuming:
        check(password == getpass.getpass("重复密码 > "), "密码不一致")
    return password


def describe_job(root, groups, job, state, limit):
    print("\n【继续上传】" if state.exists() else "\n【新建全量备份】")
    print("源目录", root, "  单卷上限", human(limit))
    print("远端目录", job["folder"])
    if not state.exists():
        print("没有匹配的本地进度。源文件、账号会话、目标或卷大小变化都会新建任务。")
        return
    done = job["done"]
    total = sum(x[1] for batch in groups for x in batch)
    completed = [
        batch for i, batch in enumerate(groups, 1) if f"{i:05}共{len(groups):05}" in done
    ]
    size = sum(x[1] for batch in completed for x in batch)
    stamp = datetime.datetime.fromtimestamp(state.stat().st_mtime)
    print(f"进度记录更新于 {stamp:%Y-%m-%d %H:%M:%S}  ·  以下为本地记录，确认后复核远端")
    print(
        f"已完成 {len(done)}/{len(groups)} 包  ·  {sum(map(len,completed))}/{sum(map(len,groups))} 个文件"
    )
    print(
        f"已完成 {human(size)} / {human(total)} ({size/max(1,total):.2%})  ·  剩余 {human(total-size)}"
    )
    if len(done) < len(groups):
        batch = groups[len(done)]
        print(
            f"下一包 {len(done)+1}/{len(groups)}  ·  {len(batch)} 个文件  ·  {human(sum(x[1] for x in batch))}"
        )
        if job.get("pending"):
            print(f"已有 {len(job['pending'])} 卷暂存密文，校验后复用。")
    else:
        print("所有包已记录，复核后补传完成清单。")


def verify_done(folder, done):
    start = time.monotonic()
    for idx, rows in enumerate(done.values(), 1):
        for vol, (name, size, _) in enumerate(rows, 1):

            def verify():
                text = f"复核远端包 {idx}/{len(done)}  卷 {vol}/{len(rows)}  已用 {duration(time.monotonic()-start)}"
                with phase(text):
                    return backend.remote_ok(folder, name, size)

            retry("复核 " + name, verify)
    if done:
        print(f"已复核 {len(done)} 包，用时 {duration(time.monotonic()-start)}", flush=True)


def backup(root, groups, limit, dest, user, password=None, low=None):
    global transfer
    key = hashlib.sha256(str((root, groups, limit, dest, user)).encode()).hexdigest()
    state = WORK / (key + ".json")
    resuming = state.exists()
    if resuming:
        job = json.loads(state.read_text(encoding="utf8"))
    else:
        tag = (
            datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
            + "_"
            + secrets.token_hex(4)
        )
        job = dict(folder=f"{dest}/{tag}_全量_共{len(groups):05}包_解压到同一目录", done={})
    if password is None:
        describe_job(root, groups, job, state, limit)
        if input("确认继续上传请输入 YES > " if resuming else "确认新建全量备份请输入 YES > ") != "YES":
            return
        password = request_password(resuming)
    folder = job["folder"]
    code = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), folder.encode(), 600000
    ).hex()
    check(job.setdefault("check", code) == code, "续传密码与上次不同")
    if low is not None:
        backend.priority(low)
        backend.select_node(0)
    save(state, job)
    print(folder)
    with phase("正在连接远端…"):
        retry("连接远端", lambda: backend.mkdir(folder))
    done = job["done"]
    verify_done(folder, done)
    transfer = Transfer(sum(x[1] for batch in groups for x in batch))
    for i, batch in enumerate(groups, 1):
        n = f"{i:05}共{len(groups):05}"
        if n in done:
            transfer.done += sum(x[1] for x in batch)
            continue
        stage = WORK / key
        if "pending" not in job:
            check(
                shutil.disk_usage(WORK).free > sum(x[1] for x in batch) + 128 * M,
                "暂存盘空间不足",
            )
            stage.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=stage) as tmp:
                with phase(f"包 {i}/{len(groups)} 加密并校验中…"):
                    parts = pack(root, batch, Path(tmp), n, limit, password)
                rows = []
                for p in parts:
                    rows.append([p.name, p.stat().st_size, sha(p)])
                    p.replace(stage / p.name)
                job["pending"] = rows
                save(state, job)
        transfer.files = len(batch)
        transfer.pack_start = transfer.elapsed()
        transfer.package, transfer.packages = i, len(groups)
        transfer.volumes = len(job["pending"])
        transfer.pack_done = 0
        transfer.pack_size = sum(row[1] for row in job["pending"])
        transfer.total += transfer.pack_size - sum(x[1] for x in batch)
        for transfer.volume, (name, size, digest) in enumerate(job["pending"], 1):
            p = stage / name
            with phase(
                f"包 {i}/{len(groups)}  卷 {transfer.volume}/{transfer.volumes}  校验暂存密文…"
            ):
                check(
                    p.parent == stage and name.startswith(n + "_") and sha(p) == digest,
                    "暂存文件校验失败",
                )
            upload(folder, p)
            transfer.done += size
            transfer.pack_done += size
        if transfer.volumes > 1:
            print(
                summary_line(
                    f"包 {i}/{len(groups)} 合计 · {transfer.volumes} 卷",
                    transfer.pack_done,
                    transfer.elapsed() - transfer.pack_start,
                ),
                flush=True,
            )
        done[n] = job.pop("pending")
        save(state, job)
        for name, _, _ in done[n]:
            (stage / name).unlink()
    if (WORK / key).exists() and not any((WORK / key).iterdir()):
        (WORK / key).rmdir()
    check(scan(root, limit) == groups, "源目录已变化，本轮未标记完成")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        marker = Path(tmp) / "已完成_仅解压下列有效包_SHA256.txt"
        marker.write_text(
            "".join(
                f"{digest}  {name}\n"
                for rows in done.values()
                for name, size, digest in rows
            ),
            encoding="utf8",
        )
        transfer.volume = transfer.volumes = 1
        transfer.pack_done = transfer.pack_size = 0
        upload(folder, marker)
    state.unlink()
    print(f"本次用时 {duration(transfer.elapsed())}（不含暂停）")
    print("完成。建议从远端下载一包，解压到空目录抽检。")


def validate(c):
    check(30 <= c.get("stall", 180) <= 7200, "超时范围 30 至 7200 秒")
    check(1 <= c.get("retries", 5) <= 10, "重试范围 1 至 10 次")
    check(isinstance(c["mb"], int) and 1 <= c["mb"] <= 32768, "请输入 1 到 32768 之间的整数 MiB")
    check(isinstance(c.get("low", False), bool), "网络设置无效")
    check(not c["source"] or Path(c["source"]).is_absolute(), "源目录需要绝对路径")
    backend.validate(c)


def strategy(c):
    return "低（上限 1 MiB/s）" if c["low"] else "高（不限速）"


def summary(c):
    print("  推送目标   ", backend.name, "  网络优先级", strategy(c))
    print(
        f'  备份目录    {c["source"]}\n  远端目录    {c["dest"]}\n  单卷上限    {c["mb"]} MiB  ({c["mb"]/1024:g} GiB)'
    )


def settings(c):
    while True:
        print("\n  设置  /  修改后自动保存")
        values = {
            "1": c["source"],
            "2": c["dest"],
            "3": f'{c["mb"]/1024:g} GiB ({c["mb"]} MiB)',
        }
        labels = {"1": "备份目录", "2": "远端目录", "3": "单卷上限"}
        values.update({"5": str(c["stall"]) + " 秒", "6": str(c["retries"]) + " 次"})
        labels.update({"5": "无进度超时", "6": "自动重试次数"})
        labels["7"] = "网络优先级"
        values["7"] = strategy(c)
        for key, label in labels.items():
            print(f"  {key}  {label}    {values[key]}")
        print("  4  恢复默认    0  返回")
        k = input("设置 > ").strip()
        if k in ("", "0"):
            return
        new = c.copy()
        try:
            if k == "4":
                new = DEFAULTS.copy()
            elif k == "7":
                v = input("1 高（不限速）  2 低（1 MiB/s） > ").strip()
                if v not in ("1", "2"):
                    continue
                new["low"] = v == "2"
            elif k in ("5", "6"):
                v = input(f"当前{labels[k]} {values[k]}，输入整数，回车保留 > ").strip()
                if not v:
                    continue
                new["stall" if k == "5" else "retries"] = int(v)
            elif k in ("1", "2", "3"):
                print(f"当前{labels[k]}  {values[k]}（直接回车保留）")
                v = (
                    input(
                        {
                            "1": "本机文件夹路径",
                            "2": "远端父目录，如 /我的备份/照片",
                            "3": "大小，如 4G、2.5G 或 1800（MiB）",
                        }[k]
                        + " > "
                    )
                    .strip()
                    .strip('"')
                )
                if not v:
                    continue
                if k == "1":
                    folder = Path(v).expanduser().resolve(strict=True)
                    check(folder.is_dir(), "请选择文件夹")
                    new["source"] = str(folder)
                elif k == "2":
                    new["dest"] = v.replace("\\", "/").rstrip("/")
                else:
                    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([gm])?(?:i?b)?", v.lower())
                    check(m, "请输入大小，例如 4G 或 4096")
                    new["mb"] = int(float(m[1]) * (1024 if m[2] == "g" else 1))
            else:
                continue
            validate(new)
            save(CONFIG, new)
            c.update(new)
            print("已保存")
        except (ValueError, OverflowError, OSError) as e:
            print("未修改", e)


def run(mode, c):
    global STALL, DELAYS
    STALL = c["stall"]
    DELAYS = tuple(min(480, 30 * 2**i) for i in range(c["retries"]))
    check(c["source"], "请先进入设置选择备份目录")
    root = Path(c["source"]).resolve(strict=True)
    mb, dest = c["mb"], c["dest"]
    print("正在扫描…", flush=True)
    groups = scan(root, mb * M)
    sizes = [sum(x[1] for x in group) for group in groups]
    print(
        root,
        sum(map(len, groups)),
        "个文件",
        len(groups),
        "包",
        f"合计 {sum(sizes)/M/1024:.2f} GiB，最大暂存约 {max(sizes)/M:.1f} MiB 加封装开销",
    )
    if mode == "1":
        return
    user = backend.login()
    WORK.mkdir(exist_ok=True)
    import msvcrt

    with (WORK / "lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            backup(root, groups, mb * M, dest, user, low=c["low"])
        finally:
            if backend.node_index:
                backend.select_node(0)


def main():
    if os.name == "nt":
        import ctypes

        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    backend.setup()
    c = DEFAULTS.copy()
    if CONFIG.exists():
        try:
            saved = json.loads(CONFIG.read_text(encoding="utf8"))
            validate(saved)
            c.update(saved)
        except Exception as e:
            print("设置读取失败，使用默认值", e)
    while True:
        try:
            print("\n  ChunkPush  /  7-Zip 加密全量备份\n  " + "─" * 46)
            summary(c)
            print("  1 预览       2 新建或继续上传     3 登录和配额")
            print("  4 退出登录   5 设置               6 下载最小包并解压验证\n  0 关闭")
            mode = input("选择 > ").strip()
            if mode == "0":
                return
            if mode == "5":
                settings(c)
            elif mode == "6":
                verify_sample.run(c, backend, WORK, seven, sha, human)
            elif mode == "3":
                backend.login()
            elif mode == "4":
                backend.logout()
            elif mode in ("1", "2"):
                run(mode, c)
        except EOFError:
            return
        except KeyboardInterrupt:
            print("\n已取消当前操作")
        except Exception as e:
            print("本次操作停止", e)


if __name__ == "__main__":
    main()
