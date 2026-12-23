"""Set up an always-on device without a screen, like a Raspberry Pi. It runs there, not in the app.

The app packs this file into the command that the user pastes (always_on.py), so it stands alone, needs
only Python 3.7 or newer, and is kept short. Running it is the confirmation. It can be run again, for example
to add a device. It never replaces a Syncthing, a device or a folder that is there already.
"""

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree

TEXTS = {}  # always_on.py puts them in here, from the strings file

RELEASE = "https://api.github.com/repos/syncthing/syncthing/releases/latest"
KINDS = {"aarch64": "arm64", "arm64": "arm64", "armv7l": "arm", "armv6l": "arm", "x86_64": "amd64", "i686": "386"}
SERVICE = "syncthing.service"
# Codes 3 and 4: Syncthing wants to be started again, after it has updated itself.
UNIT = """[Unit]
Description=Syncthing
StartLimitIntervalSec=0

[Service]
ExecStart="%s" serve --no-browser --no-restart
Restart=on-failure
RestartSec=5
SuccessExitStatus=3 4
RestartForceExitStatus=3 4
NoNewPrivileges=true

[Install]
WantedBy=default.target
"""


class Problem(Exception):
    pass


def say(key, **values):
    return re.sub(r"\{(\w+)\}", lambda hole: str(values[hole.group(1)]), TEXTS[key])


def home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def run(*words):
    try:
        done = subprocess.run(words, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as error:
        return str(error)
    return done.stdout.decode("utf-8", "replace").strip() or say("code", code=done.returncode) if done.returncode else ""


def get(address):
    with urllib.request.urlopen(address, timeout=60) as reply:
        return reply.read()


# ---------------------------------------------------------------- Syncthing itself


def settings():
    places = [home(".local/state/syncthing/config.xml"), home(".config/syncthing/config.xml")]
    return max(filter(os.path.isfile, places), key=os.path.getmtime, default=None)


def program():
    own = home(".local/bin/syncthing")
    return shutil.which("syncthing") or (own if os.path.isfile(own) else None)


def download():
    kind = KINDS.get(platform.machine())
    if not kind:
        raise Problem(say("no_syncthing_for_this_kind", kind=platform.machine()))
    release = json.loads(get(RELEASE))
    wanted = "syncthing-linux-%s-%s.tar.gz" % (kind, release["tag_name"])
    facts = next((a for a in release["assets"] if a["name"] == wanted), {})
    if not (facts.get("digest") or "").startswith("sha256:"):
        raise Problem(say("can_not_be_downloaded", file=wanted))
    print(say("downloading", file=wanted), flush=True)
    data = get(facts["browser_download_url"])
    if hashlib.sha256(data).hexdigest() != facts["digest"][7:]:
        raise Problem(say("damaged_download"))
    target = home(".local/bin/syncthing")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as packed:
        entry = next(e for e in packed if e.isfile() and e.name.count("/") == 1 and e.name.endswith("/syncthing"))
        with open(target + ".part", "wb") as made:
            shutil.copyfileobj(packed.extractfile(entry), made)
    os.chmod(target + ".part", 0o755)
    os.replace(target + ".part", target)
    return target


def start():
    if run("systemctl", "--user", "show-environment"):
        raise Problem(say("no_service"))
    path = program() or download()
    if run("systemctl", "--user", "cat", SERVICE):  # a package may have brought one
        unit = home(".config/systemd/user", SERVICE)
        os.makedirs(os.path.dirname(unit), exist_ok=True)
        with open(unit, "w") as made:
            made.write(UNIT % path.replace("%", "%%"))
    for words in (["daemon-reload"], ["enable", "--now", SERVICE]):
        problem = run("systemctl", "--user", *words)
        if problem and words[0] == "enable" and run("systemctl", "--user", "is-active", SERVICE):
            raise Problem(say("did_not_start", problem=problem))
    if run("loginctl", "enable-linger"):
        print(say("stops_at_logout"))


class Client:
    def __init__(self, file):
        gui = ElementTree.parse(file).getroot().find("gui")
        host, _, port = gui.findtext("address").strip().rpartition(":")
        if host.strip("[]") not in ("", "0.0.0.0", "::", "::1", "localhost") and not host.startswith("127."):
            raise Problem(say("page_elsewhere"))
        handlers, secure = [urllib.request.ProxyHandler({})], gui.get("tls") == "true"
        if secure:  # trust only the certificate that this Syncthing made for itself
            trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            trust.check_hostname = False
            trust.load_verify_locations(os.path.join(os.path.dirname(file), "https-cert.pem"))
            handlers.append(urllib.request.HTTPSHandler(context=trust))
        self.base = "http%s://%s:%s" % ("s" * secure, "[::1]" if "::1" in host else "127.0.0.1", port)
        self.key, self.opener = gui.findtext("apikey"), urllib.request.build_opener(*handlers)

    def call(self, path, method="GET", body=None):
        request = urllib.request.Request(self.base + "/rest/" + path, None if body is None else json.dumps(
            body).encode(), {"X-API-Key": self.key, "Content-Type": "application/json"}, method=method)
        try:
            data = self.opener.open(request, timeout=30).read()
        except urllib.error.HTTPError as error:
            raise Problem(say("refused", code=error.code,
                              problem=error.read(300).decode("utf-8", "replace").strip()))
        return json.loads(data) if data.strip() else None


def connect(seconds):
    """Return (client, ID of this device) once Syncthing answers, or nothing."""
    end = time.time() + seconds
    while True:
        file = settings()
        try:
            if file:
                client = Client(file)
                return client, client.call("system/status")["myID"]
        except (OSError, ElementTree.ParseError, AttributeError):
            pass  # not started yet, or it is just writing its settings
        if time.time() > end:
            return None, None
        time.sleep(1)


# ---------------------------------------------------------------- devices and folders


def set_up(client, own_id, devices, folders):
    devices = {device: name for device, name in devices.items() if device != own_id}  # when it is run again
    if not devices:
        raise Problem(say("for_another_device"))
    before = {f["id"]: f for f in client.call("config/folders")}
    for key, _, path, _ in folders:
        if key not in before and os.path.isdir(path) and os.listdir(path):
            raise Problem(say("files_already", folder=path))
    known = {d["deviceID"] for d in client.call("config/devices")}
    for device, name in devices.items():
        if device not in known:
            client.call("config/devices", "POST", dict(client.call("config/defaults/device"), deviceID=device,
                                                       name=name, autoAcceptFolders=False, introducer=False))
    for key, label, path, more in folders:
        now = before.get(key)
        if now is None:
            os.makedirs(path, exist_ok=True)
            now = dict(client.call("config/defaults/folder"), id=key, label=label, path=path, type="sendreceive",
                       paused=False, devices=[{"deviceID": own_id}], **more)
        has = {d["deviceID"] for d in now["devices"]}
        if key not in before or not set(devices) <= has:
            now["devices"] += [{"deviceID": device} for device in devices if device not in has]
            client.call("config/folders", "POST", now)
    after = {f["id"]: f for f in client.call("config/folders")}
    for key, _, _, _ in folders:
        if not set(devices) <= {d["deviceID"] for d in after.pop(key, {"devices": []})["devices"]}:
            raise Problem(say("folders_not_taken_over"))
        before.pop(key, None)
    if after != before:
        raise Problem(say("another_folder_changed"))


def versioning(keep):
    return {"type": "staggered" if keep else "", "params": {"maxAge": "0"} if keep else {},
            "cleanupIntervalS": 3600, "fsPath": "", "fsType": "basic"}


def room(size):
    """How many GB games leave free: 3 more than the 1% at which Syncthing stops receiving anything."""
    return int(-(-size // 1e11)) + 3


def main(words=None):
    parser = argparse.ArgumentParser(description=say("description"))
    parser.add_argument("devices", nargs="+", metavar="ID=NAME", help=say("help_devices"))
    parser.add_argument("--games", action="store_true", help=say("help_games"))
    parser.add_argument("--no-old-versions", action="store_true", help=say("help_no_old_versions"))
    parser.add_argument("--saves-id", default="shiroha-chan-saves", help=say("help_saves_id"))
    parser.add_argument("--in", dest="place", default="~", help=say("help_in"))
    parser.add_argument("--preview", action="store_true", help=say("help_preview"))
    chosen = parser.parse_args(words)
    if sys.platform == "linux" and os.geteuid() == 0:
        print(say("without_sudo"))
        return 1
    devices = {key: name or key[:7] for key, _, name in (text.partition("=") for text in chosen.devices)}
    place = os.path.abspath(os.path.expanduser(chosen.place))
    folders = [(chosen.saves_id, "Shiroha-chan saves", os.path.join(place, "Shiroha-chan saves"),
                {"maxConflicts": -1, "versioning": versioning(not chosen.no_old_versions)})]
    if chosen.games:  # they stop before saves have to
        size = shutil.disk_usage(place).total if os.path.isdir(place) else 0
        folders.append(("shiroha-chan-transfer", "Shiroha-chan transfer", os.path.join(place, "Shiroha-chan transfer"),
                        {"versioning": versioning(False), "minDiskFree": {"value": room(size), "unit": "GB"}}))
    try:
        if not os.path.isdir(place):
            raise Problem(say("no_folder", folder=place))
        client, own_id = connect(0)
        steps = [say("step_use_running") if client else
                 say("step_start") if program() else
                 say("step_download")]
        steps += [say("step_connect", device=name) for name in devices.values()]
        steps += [say("step_share", folder=path) for _, _, path, _ in folders]
        for number, step in enumerate(steps, 1):
            print("%d. %s" % (number, step))
        free = shutil.disk_usage(place).free / 1e9
        if chosen.games and free < 20:
            print(say("little_space", size="%.0f GB" % free))
        if chosen.preview:
            print("\n" + say("preview"))
            return 0
        if not client:
            start()
            client, own_id = connect(60)
        if not client:
            raise Problem(say("no_answer"))
        set_up(client, own_id, devices, folders)
    except (Problem, OSError, ValueError, LookupError, StopIteration, tarfile.TarError) as error:
        print("\n" + say("not_done", problem=str(error) or type(error).__name__))
        return 1
    print("\n" + say("done", id="  \033[1m%s\033[0m%s" % (own_id[:15], own_id[15:]),
                      devices=say("and").join(devices.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
