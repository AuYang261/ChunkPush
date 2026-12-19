"""Local network change detection. No SSIDs or addresses are logged."""
import os, re, socket, subprocess, time


class NetworkChanged(Exception):
    pass


def fingerprint():
    # UDP connect asks Windows for its outgoing address without sending data.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 443))
            address = sock.getsockname()[0]
    except OSError:
        return None
    wifi = ()
    try:
        result = subprocess.run(
            [
                os.path.join(os.environ["SystemRoot"], "System32", "netsh.exe"),
                "wlan",
                "show",
                "interfaces",
            ],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=3,
        )
        if not result.returncode:
            wifi = tuple(
                sorted(
                    re.findall(
                        rb"(?m)^[ \t]*SSID[ \t]*:[ \t]*([^\r\n]+)", result.stdout
                    )
                )
            )
    except (OSError, subprocess.TimeoutExpired):
        pass
    return address, wifi


class Watch:
    def __init__(self):
        self.previous = fingerprint()
        self.next_check = time.monotonic() + 5
        self.pending = False

    def poll(self):
        if time.monotonic() < self.next_check:
            return
        self.next_check = time.monotonic() + 5
        current = fingerprint()
        if current is None:
            self.pending = True
            return
        if self.pending or current != self.previous:
            # Ignore transient changes until the new route is stable.
            time.sleep(1)
            if fingerprint() != current:
                return
            self.previous = current
            self.pending = False
            raise NetworkChanged
