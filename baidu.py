"""BaiduPCS-Go v4.0.2 transport adapter."""
import os, re, sys, getpass, secrets, subprocess
from pathlib import Path

PCS = Path(__file__).resolve().parent / "BaiduPCS-Go.exe"
name = "百度网盘"


def setup():
    profile = Path(os.environ["LOCALAPPDATA"]) / "ChunkPush" / "pcs"
    profile.mkdir(parents=True, exist_ok=True)
    os.environ["BAIDUPCS_GO_CONFIG_DIR"] = str(profile)


def logout():
    subprocess.run([PCS, "logout"])


def priority(low):
    output = query("config", "set", "-max_upload_rate=" + ("1MB" if low else "0"))
    if not re.search(r"max_upload_rate\s+" + ("1.00MB/s" if low else "不限制"), output):
        raise ValueError("无法确认上传带宽设置")


def command(path, folder):
    return [PCS, "upload", "--policy=skip", str(path), folder]


def mkdir(folder):
    query("mkdir", folder)
    return True


def query(*args):
    return subprocess.run(
        [PCS, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60
    ).stdout.decode("utf8", "replace")


def diagnostic(text):
    code = re.search(r"(?:代码|错误码|errno|code)[\s:=：\"']*(-?\d{1,8})\b", text, re.I)
    suffix = "（错误码 " + code[1] + "）" if code else ""
    for pattern, msg in [
        ("permission denied|access is denied|config file", "配置文件无法读写，请检查用户目录权限"),
        ("timeout|deadline exceeded|超时", "连接超时，请检查网络或代理"),
        (
            "no such host|lookup |dial tcp|connection refused|proxyconnect",
            "网络连接失败，请检查 DNS 和代理",
        ),
        ("x509|certificate|tls handshake", "安全连接失败，请检查系统时间与证书"),
        ("31045|过期|user not exists|未登录", "没有有效会话，请重新登录"),
        ("验证码|风控|安全验证", "请先在百度官方网页完成安全验证"),
        ("cookie|bduss", "客户端未接受会话信息，请检查请求头是否完整"),
    ]:
        if re.search(pattern, text, re.I):
            return msg + suffix
    return "客户端未返回可识别的成功信息" + suffix


def clean_cookie(raw):
    fields = []
    for part in re.sub(r"^cookie\s*:\s*", "", raw.strip(), flags=re.I).split(";"):
        key, sep, value = part.strip().partition("=")
        if not sep or not re.fullmatch(r"[\w.-]+", key):
            continue
        if any(ord(x) < 32 for x in value):
            raise ValueError("请求头包含换行或控制字符，请复制单行值")
        fields.append(key + "=" + value)
    return "; ".join(fields) + ";"


def cookie_login():
    print("请在可信电脑上操作，仅使用自己的百度网盘会话。")
    print("浏览器登录 pan.baidu.com → F12 网络 → 刷新 → 选择网盘主页请求")
    print("在请求标头中复制 Cookie 的值，粘贴后按回车。输入不会显示。")
    print("客户端会保存登录会话，Cookie 会作为进程参数传递，可能被本机监控记录。")
    if not sys.stdin.isatty():
        raise ValueError("请在交互终端运行")
    raw = getpass.getpass("Cookie（直接回车返回）> ").strip()
    if not raw:
        return False
    raw = clean_cookie(raw)
    if not re.search(r"(?:^|;\s*)BDUSS=[^;\s]+", raw) or any(ord(x) < 32 for x in raw):
        print("未识别有效的 BDUSS 字段，请确认复制了完整的 Cookie 请求头值。")
        return False
    try:
        # Isolated client profile. Only the remote quota response authenticates this session.
        alias = "local-" + secrets.token_hex(6)
        query("config", "set", "-force_login_username=" + alias)
        result = subprocess.run(
            [PCS, "login", "-cookies=" + raw],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
        )
        output = result.stdout.decode("utf8", "replace")
        if "登录成功" not in output:
            print("登录步骤未确认成功，" + diagnostic(output))
        else:
            print("本地会话已配置，正在请求百度网盘验证…")
    except (OSError, subprocess.SubprocessError):
        print("客户端启动失败或超时，请检查网络。")
    return True


def login():
    while True:
        quota = query("quota")
        if "总空间" in quota and "已用空间" in quota:
            print("网盘配额验证成功。local- 开头的是本机会话别名。")
            print(quota)
            return quota.split(", 总空间")[0]
        if "FATAL ERROR" in quota:
            raise ValueError("客户端配置无法加载，请检查本机配置目录权限")
        print("配额查询失败，" + diagnostic(quota))
        print("  1 Cookies 登录（推荐）    2 常规登录    3 重试查询    0 返回")
        mode = input("登录方式 [1] > ").strip() or "1"
        if mode == "0":
            raise ValueError("已取消登录")
        if mode == "1":
            if not cookie_login():
                raise ValueError("未提交登录")
        elif mode == "2":
            subprocess.run([PCS, "login"])


def remote_ok(folder, name, size):
    info = query("meta", folder + "/" + name)
    return "文件路径" in info and bool(re.search(r"文件大小[^\d\n]*" + str(size) + r",", info))


PROGRESS = re.compile(
    r"↑\s*(\d+(?:\.\d+)?)([KMGT]?B)/(\d+(?:\.\d+)?[KMGT]?B)\s+([\d.]+[KMGT]?B)/s"
)


def validate(c):
    if not (
        re.fullmatch(r"(/[\w@ .-]+)+", c["dest"])
        and all(x.strip() not in ("", ".", "..") for x in c["dest"].split("/")[1:])
    ):
        raise ValueError("网盘目录请以 / 开头，支持文字、数字、空格、@、英文句点、下划线和短横线。单独的 . 或 .. 不可用")


# Only documented Baidu endpoints may receive authenticated requests.
NODES = (None, "d.pcs.baidu.com", "c.pcs.baidu.com", "pcs.baidu.com")
node_index = 0


def select_node(index):
    global node_index
    host = NODES[index]
    fixed = "true" if host else "false"
    address = host or "pcs.baidu.com"
    output = query("config", "set", "--fix_pcs_addr=" + fixed, "--pcs_addr=" + address)
    if not (
        re.search(r"(?m)^\s*fix_pcs_addr\s+" + fixed + r"\s", output)
        and re.search(r"(?m)^\s*pcs_addr\s+" + re.escape(address) + r"\s", output)
    ):
        raise ValueError("客户端未确认节点设置，已保留续传记录")
    node_index = index
    return host or "自动调度"


def rotate_node():
    return select_node((node_index + 1) % len(NODES))


def directories(parent):
    listing = query("ls", parent)
    return sorted(
        re.findall(
            r"(?m)\s(\d{4}-\d\d-\d\d_\d{6}_[a-f0-9]{8}_全量_共\d+包_解压到同一目录)/[ \t]*\r?$",
            listing,
        ),
        reverse=True,
    )


def files(folder):
    listing = query("ls", folder)
    entries = {}
    for number, unit, name in re.findall(
        r"(?m)^[ \t]*\d+\s+([\d.]+)([KMGT]?B)\s+\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[ \t]+(.+?)\s*$",
        listing,
    ):
        factor = 1024 ** ("B", "KB", "MB", "GB", "TB").index(unit)
        size = float(number) * factor
        # CLI rounds to two decimals. Refine overlapping ranges via meta.
        entries[name.strip()] = (size, factor * 0.006 if factor > 1 else 0)
    return entries


def exact_size(folder, name):
    info = query("meta", folder + "/" + name)
    m = re.search(r"文件大小[^\d\n]*(\d+),", info)
    if not m:
        raise ValueError("无法确认远端大小 " + name)
    return int(m[1])


def download(folder, name, target):
    subprocess.run(
        [
            PCS,
            "download",
            "--saveto",
            str(target),
            "-p",
            "1",
            "--retry",
            "2",
            folder + "/" + name,
        ],
        check=True,
    )
    path = target / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("下载未完成 " + name)
    return path
