"""Show which games Steam says are running. Only reads. Stop it with Ctrl+C."""
import os, re, sys, time


def on_windows():
    import winreg
    found, top = set(), r"Software\Valve\Steam\Apps"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, top) as apps:
        for number in range(winreg.QueryInfoKey(apps)[0]):
            try:
                name = winreg.EnumKey(apps, number)
                with winreg.OpenKey(apps, name) as app:
                    if winreg.QueryValueEx(app, "Running")[0]:
                        found.add(name)
            except OSError:
                pass  # this game has no mark
    return found


def on_the_deck(proc="/proc"):
    found = set()
    for number in filter(str.isdigit, os.listdir(proc)):
        try:
            with open(os.path.join(proc, number, "cmdline"), "rb") as file:
                words = file.read().split(b"\0")
        except OSError:
            continue  # it has just ended
        if b"SteamLaunch" in words:
            found |= {w[6:].decode() for w in words if re.fullmatch(rb"AppId=\d+", w)}
    return found


def main():
    look, before = on_windows if sys.platform == "win32" else on_the_deck, None
    print("Watching. Open the game, close it, then press Ctrl+C.", flush=True)
    try:
        while True:
            now = look()
            if now != before:
                print(time.strftime("%H:%M:%S"), "Steam says running:",
                      ", ".join(sorted(now)) or "nothing", flush=True)
            before = now
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopped. Nothing was changed.")
    except OSError as error:
        print("Steam's marks were not found:", error.strerror)


if __name__ == "__main__":
    main()
