# Shiroha-chan

**English** | [日本語](README.ja.md)

**Disclaimer: This is a vibe-coded app.**

I do not know how to code, but I do know my way around computers, and over the years of playing visual novels both from Steam and from other platforms on my PC and Steam Deck, I have had to come up with many tricks, steps, and countermeasures in order to get my games to run through Steam and on my Steam Deck in a suitable manner. Shiroha-chan is an app that aims to make the process of playing non-Steam games through the Steam ecosystem as seamless as possible, focusing on visual novels but with many features applicable to all non-Steam games and to all Steam games that do not have Steam Cloud support.

The idea to create Shiroha-chan came to me when, after the last round of purchasing games from Japan, I realized that I was spending too much time installing these games and getting them to play nicely with Steam and my Steam Deck **instead of actually playing them(!)**

Shiroha-chan therefore aims to automate as much as possible of the installation process for non-Steam visual novels and is based around my normal manual process for installing these games and getting their saves to sync through Syncthing, in a manner that avoids the hassle of doing so on a Steam Deck without a mouse and keyboard of its own, where most steps would normally require navigating to folders that are not easily found through the user interface…

The list of features below is written by Claude with my supervision. I have tested the app’s features to the best of my abilities and have been able to use it without issue. I leave it now in your hands with any (undiscovered) flaws, with the hope that it will bring you value and will help you to play more visual novels on your Steam Deck.

<img src="screenshots/games.png" alt="The Games page, with a list of visual novels and their covers" width="800">

**[Download Shiroha-chan](https://github.com/NoobieMcNoobface/shiroha-chan/releases/latest)** for Windows and Steam Deck · [How to start](#download-and-first-steps) · [Is it safe for my saves?](#your-saves)

## What it does for you

| By hand, when adding a non-Steam game to Steam | With Shiroha-chan |
| --- | --- |
| Add the exe to Steam and correct its name | Choose the exe and pick the title from VNDB |
| Find and crop a cover, a wide cover, a background and a logo | The app suggests one for each place, and you change what you don’t like |
| Set up a Japanese locale, in a different way on each operating system | Answer Yes or No, and the app sets it up for you |

| By hand, after that | With Shiroha-chan |
| --- | --- |
| Copy the game to the other device and add it to Steam there again | Press **Send to devices** here and **Install** there. On the Deck, this also works with a game’s installer: run it from Steam, then choose the game from a list |
| Search for the save folder, on the Deck deep inside the Proton prefix, and add each folder to Syncthing | Shiroha-chan looks for the saves after you’ve played. You entrust them once, and after that they sync automatically through Syncthing |
| Find out which saves to keep when you have played on both devices before they could sync | Shiroha-chan shows you both versions with their dates, and you choose. The other one is kept as a backup |
| Work out how to make a Steam game run the exe of a different version | Choose the exe of that version, and the app sets it up for you, with a Japanese locale if it needs one. If possible, its saves go on using Steam Cloud |
| Remove a non-Steam game from Steam, then its files and leftovers one by one | Tick what should go |

The Proton prefix is the set of Windows folders that Steam makes for a game on the Deck.

The app works on a Windows PC and on a Steam Deck, in both directions. It can also work on:

- a Steam Deck or another handheld PC that runs Windows
- another handheld PC, or a normal PC, that runs Linux

So far, it has only been tested on a Windows PC and on a Steam Deck with SteamOS. On other Linux devices, you install it the same way as on the Steam Deck. They need a 64-bit Intel or AMD processor, the normal Steam (not the Flatpak version), systemd and Python 3.11 or newer.

## Download and first steps

You need:

- a PC with 64-bit Windows 10 or 11, a Steam Deck, or both
- Steam. On the Deck, that’s the Steam it comes with, not the Flatpak version
- [Syncthing](https://syncthing.net), a free program that carries files between your own devices. The app shows you how to get it on each device. On the Steam Deck, you can use SyncThingy, a Flatpak from Discover, the app store in Desktop Mode

Open the **[download page](https://github.com/NoobieMcNoobface/shiroha-chan/releases/latest)**. The files are at the bottom, under **Assets**. You only need the one for your device.

### On the PC

1. Download `Shiroha-chan-Setup.exe` (about 25 MB) and open it. It doesn’t ask for an admin password.
2. Windows may warn you, because the installer isn’t signed. If you downloaded it from this page, press **More info** and then **Run anyway**.
3. Open Shiroha-chan and follow the steps it shows.

### On the Steam Deck

1. Switch to Desktop Mode and download `Shiroha-chan-Steam-Deck.tar.gz` (about 0.8 MB).
2. Extract the whole folder first, then open **Install Shiroha-chan** in it.
3. The installer needs no password. It downloads Qt (81 MB), the free software that draws the app’s window and buttons. Qt comes from PyPI, the official collection of Python packages, and only goes into the app’s own folder. It takes up about 300 MB, but the installer needs 1 GB of free space while it works. The Windows installer already contains Qt.
4. Open Shiroha-chan from the application menu, under **Games**, and follow the steps it shows. It also goes into your Steam library, so you can open it in Game Mode.

### Then, once

The steps in the app take you through this on each device:

1. **Syncthing.** The app opens the right page, and you install it. You don’t have to add devices or folders in it.
2. **Syncing in Game Mode** (Deck). Without this step, saves wait until you go back to Desktop Mode.
3. **Your other device.** Add it on one of the two and agree on the other. Choose what it gets: your saves, your games or both.
4. **Your games.** Pick the games whose saves you want to entrust to Shiroha-chan. All your devices share your list.

After that, play as you always do. If Shiroha-chan has a question, it’s under **Needs attention**.

## What it can do

### Add a game to Steam

<img src="screenshots/pictures.png" alt="The four pictures of a game in Steam, each with buttons to change, crop or remove it" width="700">

- **Titles:** search VNDB and choose the Japanese, romanized or English title. Japanese titles can get an English or romanized sort name, so you can use Steam’s search without changing your keyboard language.
- **Pictures:** suggestions come from Steam (for games with a Steam version), VNDB and SteamGridDB. You can also use your own file, a copied picture or a web address, and crop it. SteamGridDB needs a free key of your own. Explicit pictures stay hidden until you ask for them.
- **Japanese locale:** some Japanese games only work if Windows is set to Japanese. With this setting, one game starts as if it were. On the PC, the game starts through Locale Emulator, which you [download yourself](https://github.com/xupefei/Locale-Emulator/releases). That doesn’t work if the game’s path has an apostrophe in it, or if the app isn’t allowed to create files in the game’s folder. If the game is in Program Files, move it to another folder for this. On the Deck, the app sets the launch options. [How this works](#how-it-starts-your-games)
- **Installers on the Deck:** the app adds the installer to Steam, and you run it from there. Once it closes, the app lists the programs it installed, and you choose the game.
- **Patches on the Deck:** a patch that is an exe has to run in the same Proton prefix as its game. You can do that from the app: open the game’s page, press **Edit in Steam** and choose the patch as the exe. When you press Play in Steam, the patch runs. After that, change the exe back in the same way. Steam restarts for each change. This works for non-Steam games that you added.
- You can change the name, exe, Japanese locale and pictures later, all in one place.

Steam has to restart before it shows a new game. You choose whether that happens now or the next time you close Steam. This also works in Game Mode: the screen goes dark for a moment, and the app closes too. Once Steam is back, open the app again to see how it went.

### Get it onto the other device

<img src="screenshots/send.png" alt="The page that shows what will be sent before you press Send to devices" width="600">

- Send an installed game or its installer, from the PC to the Deck or the other way. On the other device, **Install** puts it into your games folder and into Steam, with its name and pictures.
- You can also fetch a game from the other device without going there. That device has to be on, with the game closed.
- If a copy went wrong, **Verify files** finds the bad files and gets only those again.

This works for games you added to Steam yourself. Your original files stay where they are. The app sends a copy, so both devices need room for it.

### Read on either device

<img src="screenshots/game.png" alt="A game’s page: the saves are entrusted to Shiroha-chan, and its save files are listed" width="700">

After you play and save, Shiroha-chan looks for the game’s saves. You entrust them to Shiroha-chan once. The app then does this:

1. It copies the game’s save folder into the **Shiroha-chan saves** folder and checks that the copy is identical.
2. It keeps the original folder as a backup, under a new name in the same place.
3. It leaves a link where the save folder was. A link looks like a normal folder, but everything that goes into it really lands in another folder.

The game doesn’t notice the difference. It saves where it always did, and the link leads those saves into the Shiroha-chan saves folder. Syncthing keeps that folder the same on all your devices, and each device you play on has its own link to it. So from then on, your saves sync after you play, in Game Mode too.

You see every step before anything happens, with one exception. If you already agreed when you added the game to Steam, Shiroha-chan does it without asking again, as long as it’s clear which folder is the right one. You can take the saves back from Shiroha-chan at any time. The app then removes the link and puts a copy of the saves into the game’s own save folder.

- On your other device, Shiroha-chan finds the same game and asks if it should use the entrusted saves. If you agree, the app leaves the link there too.
- If there are two versions of a save, because you played on both devices before they could sync, you see both with their dates and choose. The other one is kept as a backup.
- With **Don’t sync**, you can stop a single file from syncing, such as one with screen settings. The game still uses it through the link as before, but each device keeps its own copy of that file. This applies to all your devices, and you can sync the file again later.
- If your devices stop syncing, the app tells you.

Both devices have to be on and connected for the saves to arrive. If you have a Raspberry Pi or a similar device that is always on, it can carry them, so your devices don’t have to be on at the same time. A phone with an app that works with Syncthing can carry them too. As far as we know, all such apps on iPhone only work while they’re open. Shiroha-chan itself doesn’t run on phones.

### Steam games without Steam Cloud

<img src="screenshots/steam-game.png" alt="The page of DARK SOULS III, with its saves entrusted to Shiroha-chan" width="700">

Some games on Steam don’t sync their saves, such as DARK SOULS III, or have broken Steam Cloud support. You can entrust those saves to Shiroha-chan too, whether the game is a visual novel or not. Install the game through Steam on both devices, then choose it under **Add games**.

If Steam Cloud works for a game, we recommend that you keep using it. Games with Steam Cloud are hidden under **Add games** until you press **Show games with Steam Cloud**. You can add them, for example if their Steam Cloud support is broken. But if you also entrust their saves, Steam and Syncthing may both sync them, and one can replace newer saves of the other. To avoid that, first turn off Steam Cloud for that game on each device: right-click the game in Steam, choose Properties and look under General. The app warns you either way, because it only sees that the game supports Steam Cloud.

### Stand-ins for Steam games

A stand-in is another game that starts when you press Play on a Steam game, in place of that game. An example is its Japanese version, which isn’t available on Steam. Once you’ve set up a stand-in, Steam starts it but still thinks that it’s the Steam game, so your playtime counts for that one. When you remove the stand-in, the old launch options come back. [How this works](#how-it-starts-your-games)

If the Steam game uses Steam Cloud, the stand-in’s saves can use it too. The app leaves a link in place of the stand-in’s save folder, which leads to the folder where Steam Cloud expects the Steam game’s saves. Steam then syncs them as if they were its own. If both already have saves, you choose which ones to use, and the others are kept as a backup. This might not work if the Steam game’s Steam Cloud is set up to sync only files with certain names or of certain types. The app checks this once, after you first play the stand-in this way, and tells you if Steam left any files out. Later, you can check again with **Show the stand-in’s saves** on the stand-in’s page.

If the Steam game doesn’t use Steam Cloud, you can entrust the stand-in’s saves to Shiroha-chan, as with any non-Steam game.

### Clean up

Uninstall a non-Steam game that you added: its entry in Steam, its folder, its Proton prefix and its installer. You tick what goes. Anything that looks like a save is backed up first. Games from Steam are uninstalled in Steam.

The **Storage** page shows how much space backups and leftovers take up, and you can delete them there.

### And also

<img src="screenshots/games-dark.png" alt="The Games page in the dark theme, with a night sky and a lit lighthouse" width="700">

- It works with a controller and by touch, in Game Mode too.
- It’s in English or Japanese, with a light or a dark theme.
- If you already sync saves with Syncthing folders of your own, you can entrust those to Shiroha-chan too, one game at a time.

## Your saves

**No program can promise that a save is never lost. Keep your own copy of saves you can’t lose.** Shiroha-chan is free and comes without any warranty.

What the app does to protect them:

- It shows you each step before it changes something, and waits until you confirm. After you’ve agreed once, saves sync without asking.
- It keeps the original save folder as a backup when you entrust saves, and makes a backup before it replaces any.
- You can restore an older save on a device that keeps old versions. Keeping them is turned on, unless you turn it off during setup.
- It never merges two versions of a save or picks one for you. You decide.
- It backs up Steam’s list of games before each change, and never closes Steam while a game is running.
- If a change is interrupted, the app finishes or undoes it the next time it starts.

What you should know:

- **Never delete the Shiroha-chan saves folder while games use it.** The saves you entrusted are really in there, and the games only have links to it. If you delete it, they can disappear from your other devices too.
- Syncing isn’t a backup. If a game deletes or damages a save, that syncs too.
- Close the game and let the saves arrive before you go on reading on the other device.

**If you want to stop,** do this on each device. Steps 1 and 3 are under **Settings** in the app:

1. Press **Stop using it here…**. This gives your saves back to your games. You see every step before anything happens.
2. Start your games and check that your saves are there.
3. Under **Uninstall Shiroha-chan**, press **Uninstall…**. On the Deck, do this in Desktop Mode. You can skip this step if you only want to stop using it on this device but keep the app.

## What you still do yourself

- Get your games. None come with the app, and it doesn’t get around copy protection.
- On the PC, install a game before you add it.
- Choose another Proton version, if a game needs one.
- Find the patches a game needs. On the Deck, the app makes it easier to run a patch that is an exe. See [above](#add-a-game-to-steam).
- Look for new versions of Shiroha-chan here. The app doesn’t check for them. Install the new version on the PC, and the PC can send it to the Deck, where you confirm it.

## What goes over the internet

There is no account, and the app collects no statistics.

**We don’t have any servers or other infrastructure of our own.** The app relies completely on Syncthing for everything it transfers between your devices: saves, games and new versions of the app. The only exception is a stand-in whose saves use Steam Cloud, because Steam syncs those.

- **Your saves and games** go only between your own devices, through Syncthing, which encrypts them on the way. If your devices can’t reach each other directly, Syncthing can send the encrypted data through a public server in between, called a [relay](https://docs.syncthing.net/users/relaying.html). The relay can’t read your files, but it can see your IP address and how much data passes through. This is on by default, and you can turn it off in Syncthing’s own settings, not in Shiroha-chan.
- **VNDB** gets the title you search for.
- **Steam** is asked for a game’s official pictures, if the game has a Steam version. Every game in the Steam store has a number, and the app sends only that number, nothing about your Steam account.
- **SteamGridDB** gets titles and your key, but only if you entered a key.
- **Other websites:** if you paste or type the web address of a picture, the app downloads the picture from that website.
- **GitHub** is asked if a version of the app that your other device sent is the official one. An always-on device also gets Syncthing from there.
- **PyPI** is where the installer for the Steam Deck and Linux downloads Qt.

## How it starts your games

You don’t need to know any of this to use the app. It’s for you if you want to know what the app writes into Steam, or if you’d like to do the same by hand. The paths are examples.

Without a Japanese locale, a non-Steam game needs no tricks: Steam starts its exe. The other cases need more.

### Japanese locale on the PC

[Locale Emulator](https://github.com/xupefei/Locale-Emulator) makes one game believe that Windows is set to Japanese. For a Steam game, you can put it in front of the game in the launch options, as shown under [Stand-ins on the PC](#stand-ins-on-the-pc). For a non-Steam game, you can’t, because Steam handles launch commands differently for those.

So Steam has to start a script, which then calls Locale Emulator. The app puts three things beside the game’s exe:

- **`steam-launch.bat`**, a small script that Steam starts in place of the game. It closes anything that still runs from the game’s folder, starts the game through Locale Emulator and stays open until you close the game. Locale Emulator itself closes as soon as it has started the game, so without this, Steam wouldn’t know how long you play. A side effect of the script is that Steam’s in-game overlay doesn’t work for games that start this way.
- **`steam_appid.txt`**, which is an empty folder, in spite of its name. Without it, Steam stops noticing that the game is running after the first launch and stops tracking playtime.
- **`gamename.exe.le.config`**, a file that Locale Emulator reads, named after the game’s exe. It holds the settings for this game, so the game starts directly and you don’t have to go through Locale Emulator’s settings window first.

In Steam, the game then has these values:

```text
Target:          "C:\Games\gamename\steam-launch.bat"
Launch options:  gamename.exe
```

The app never replaces a file that is already there. You can read the whole script in [japanese.py](shiroha/japanese.py).

### Japanese locale on the Deck

Proton can do this without Locale Emulator. The app only changes the launch options, depending on the type of game.

**Non-Steam games:**

```text
LANG=ja_JP.UTF-8 %command%
```

**Steam games with a stand-in,** in front of the line under [Stand-ins on the Deck](#stand-ins-on-the-deck):

```text
HOST_LC_ALL=ja_JP.UTF-8 LANG=ja_JP.UTF-8
```

### Stand-ins on the PC

Steam replaces `%command%` with the command that starts its own game. If another exe comes before it, Steam starts that one, and the rest is only passed on to it:

```text
"C:\Games\gamename\gamename.exe" %command%
```

With a Japanese locale, Locale Emulator comes first. For a Steam game, Steam can call it directly and still counts your playtime, so the script isn’t needed. Only the `.le.config` file has to be beside the exe:

```text
"C:\LocaleEmulator\LEProc.exe" -run "C:\Games\gamename\gamename.exe" %command%
```

Some games can’t handle the part that is passed on. For those, the app can use the script here too, which leaves it out:

```text
"C:\Games\gamename\steam-launch.bat" gamename.exe %command%
```

### Stand-ins on the Deck

Here `%command%` is a long command that starts Proton, with the exe of the Steam game at its end. This line changes only that exe, so the stand-in runs with the Proton version and the Proton prefix of the Steam game:

```text
bash -c 'exec "${@/*.exe//home/deck/Games/gamename/gamename.exe}"' -- %command%
```

With a Japanese locale, the whole line is:

```text
HOST_LC_ALL=ja_JP.UTF-8 LANG=ja_JP.UTF-8 bash -c 'exec "${@/*.exe//home/deck/Games/gamename/gamename.exe}"' -- %command%
```

### Older graphics mode on the Deck

If a game has problems with its graphics, you can turn on **Older graphics mode**. It adds `PROTON_USE_WINED3D=1` to the front of the launch options, and Proton then draws the game with OpenGL instead of Vulkan.

## For programmers

The app is made with Python and Qt (PySide6), the same code on Windows and SteamOS. You need Python 3.11 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install PySide6-Essentials==6.12.1
.venv\Scripts\python.exe -B tools\test.py
.venv\Scripts\python.exe -B -m shiroha window --preview
```

The third line runs the tests, and the last one opens the app in preview mode, which changes nothing. `python -B tools\try_window.py` opens it with a pretend Steam. Syncing saves and sending games also work from the command line: `python -m shiroha --help`. `tools/release.py` builds both installers and says what it needs.

## Licence

The code is under the [GPL 3](LICENSE). The pictures are for non-commercial use only, see [PICTURES.md](PICTURES.md). The Windows installer contains Python and Qt, which have their own licences. They are installed with the app.

This is an unofficial fan project. It isn’t affiliated with Key, Visual Arts, Valve or Syncthing. The white bird is an original mascot. The games in the screenshots belong to their makers and aren’t part of the app.
