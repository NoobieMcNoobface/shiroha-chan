"""A pretend Steam for tests. It treats its list of games like the real one.

It reads the file when it starts, keeps the list in memory, and writes it back when it closes.
So a change that is made while it is open gets lost. Its localconfig.vdf works the same way, if there is one.
Nothing here is a real program.
"""

from pathlib import Path

from shiroha import shortcuts, vdf


def add_steam_game(root, app_id, name, folder):
    """Create what Steam has for an installed game. Returns its folder."""
    place = Path(root) / "steamapps" / "common" / folder
    place.mkdir(parents=True)
    (Path(root) / "steamapps" / ("appmanifest_%d.acf" % app_id)).write_text(
        '"AppState"\n{\n\t"appid"\t\t"%d"\n\t"name"\t\t"%s"\n\t"installdir"\t\t"%s"\n}\n' % (app_id, name, folder),
        encoding="utf-8")
    return place


def localconfig(games):
    """Return a made-up localconfig.vdf. games: {ID: its launch options, or None for no such line}"""
    parts = []
    for app_id, options in games.items():
        line = "" if options is None else '\t\t\t\t\t\t"LaunchOptions"\t\t"%s"\n' % options.replace(
            "\\", "\\\\").replace('"', '\\"')
        parts.append('\t\t\t\t\t"%d"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LastPlayed"\t\t"1700000000"\n%s\t\t\t\t\t}\n' % (
            app_id, line))
    return ('"UserLocalConfigStore"\n{\n\t"friends"\n\t{\n\t\t"PersonaName"\t\t"MADE UP {FRIEND} \\" 青"\n\t}\n'
            '\t"apps"\n\t{\n\t\t"100"\n\t\t{\n\t\t\t"LaunchOptions"\t\t"not this one"\n\t\t}\n\t}\n'
            '\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n\t\t\t\t"apps"\n\t\t\t\t{\n%s'
            '\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n\t"WebStorage"\n\t{\n\t\t"MadeUpToken"\t\t"{\\"a\\":\\"SECRET\\"}"\n\t}\n}\n'
            % "".join(parts)).encode("utf-8")


class PretendSteam:
    def __init__(self, root, account="1001", games=b""):
        self.root, self.account = Path(root), account
        self.file = self.root / "userdata" / account / "config" / "shortcuts.vdf"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        if games:
            self.file.write_bytes(games)
        self.config, self.config_memory = self.file.with_name("localconfig.vdf"), None
        self.memory, self.calls = None, []
        self.busy_text = ""
        self.closes = True  # else it ignores being asked to close
        self.held, self.refuses = False, ""  # see hold() of the real client
        self.deaf = 0  # so many times it does not hear that it should close
        self.flicker = []  # what the next looks after closing see, whatever is true
        self.gaming = False  # Game Mode
        self.bad_starts = 0  # so many times it does not start
        self.by_itself = None  # in Game Mode: looks until the system has started it again
        self.say = lambda text: None

    def _open(self):
        data = self.file.read_bytes() if self.file.exists() else shortcuts.EMPTY
        try:
            shortcuts.names(data)
        except vdf.VdfError:
            data = shortcuts.EMPTY  # the real one throws a damaged list away too
        self.memory = data
        self.config_memory = self.config.read_bytes() if self.config.exists() else None
        self.say("Steam is open, with %d games of your own" % len(shortcuts.names(data)))

    def _close(self):
        if self.memory is not None:
            self.file.write_bytes(self.memory)
            if self.config_memory is not None:
                self.config.write_bytes(self.config_memory)
            self.memory = None
            self.say("Steam has written its list, and is closed")

    # What steamclient.Client does with the real one

    def is_open(self):
        if self.flicker and "close" in self.calls:
            return self.flicker.pop(0)
        if self.memory is None and self.by_itself is not None and "close" in self.calls:
            self.by_itself -= 1
            if self.by_itself < 0:
                self.by_itself, self.gaming = None, True
                self._open()
        return self.memory is not None

    def game_mode(self):
        return self.gaming or self.by_itself is not None

    def active_account(self):
        return ""

    def busy(self):
        return self.busy_text

    def hold(self):
        self.held = not self.refuses
        return self.refuses

    def release(self):
        self.held = False

    def close(self):
        self.calls.append("close")
        if self.deaf:
            self.deaf -= 1
        elif self.closes:
            self._close()

    def start(self):
        self.calls.append("start")
        if self.by_itself is not None or self.memory is not None:
            return
        if self.bad_starts:
            self.bad_starts -= 1
            self.say("Steam did not start")
        else:
            self._open()
