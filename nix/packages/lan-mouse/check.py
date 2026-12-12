import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path


binary = sys.argv[1]
help_text = subprocess.check_output([binary, "--help"], text=True)
assert "possible values: layer-shell, dummy" in help_text
assert "possible values: evdev, dummy" in help_text
assert "daemon" in help_text

if sys.argv[2:] == ["--features-only"]:
    sys.exit(0)

with tempfile.TemporaryDirectory(prefix="lm-") as temporary:
    root = Path(temporary)
    config = root / "lan-mouse" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        '[[clients]]\nhostname = "127.0.0.1"\nposition = "right"\n'
        'activate_on_startup = true\n'
    )
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    env = {**os.environ, "HOME": temporary, "XDG_CONFIG_HOME": temporary,
           "XDG_RUNTIME_DIR": str(runtime)}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with subprocess.Popen(
        [binary, "--capture-backend", "dummy", "--emulation-backend", "dummy",
         "--port", str(port), "daemon"], env=env,
    ) as daemon:
        try:
            listing = subprocess.check_output([binary, "cli", "list"], env=env,
                                              text=True, timeout=15)
            assert "127.0.0.1:4242 (right) active: true" in listing, listing
        finally:
            if daemon.poll() is None:
                daemon.terminate()
                try:
                    daemon.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    daemon.kill()
                    daemon.wait()
