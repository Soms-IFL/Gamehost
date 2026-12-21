# IFL Gamehost

A desktop app for hosting one or more [IFL Gamecast](https://github.com/Soms-IFL/Gamecast) servers from one window.

## Get it

Download this repository (**Code → Download ZIP**) and unzip it, or clone it:

```
git clone https://github.com/Soms-IFL/Gamehost.git
```

## Running it

You need **Python 3** with Tkinter and **Node.js 18 or newer** (for Gamecast itself).

### Windows

Double-click **`IFL Gamehost.bat`**. It finds Python (including through the `py` launcher), checks for Tkinter and Node.js, and opens Gamehost without a console window. The normal python.org installer includes Tkinter.

### Linux

```
bash gamehost.sh
```

The script checks for Python 3, Tkinter and Node.js. If Python or Tkinter is missing, it offers to install it with apt, dnf, yum, pacman or zypper (this needs sudo). It also installs the Gamecast fonts for your user only, then opens Gamehost.

| Option | What it does |
| --- | --- |
| `--detach` | Opens Gamehost in the background, so closing the terminal doesn't close it |
| `--minimized` | Opens minimized and starts the servers marked to start |
| `--install-shortcut` | Adds IFL Gamehost to your applications menu |
| `--check` | Checks the requirements only |

Gamehost is a window app, so it needs a desktop session (or `ssh -X`). On a headless VPS, use Gamecast's own `setup.sh`. With Tk 8.6, which most distributions still ship, the crest and rounded corners are left out; Tk 9 shows them. The Windows-only buttons (firewall rule, start at sign-in) are hidden on Linux.

### First launch

On first launch Gamehost looks for Gamecast servers already on this computer and offers to import them (see below). If it still needs a copy of Gamecast 2.0, it offers to download one into `Gamecast\` next to this file, from GitHub or [EZject](https://ezject.colebolebole.site/IFL/Gamecast), whichever you pick. It uses git when it is installed and a zip otherwise. To use a copy you already have, choose Not now and set its folder in **Settings**.

## Running in the background (Windows)

Gamehost puts the IFL crest in the system tray, next to the clock. Windows 11 may first put new icons behind the **^** arrow; drag it onto the taskbar to keep it in view.

- **Closing the window keeps Gamehost running in the tray**, and your servers keep running too. The first time, a notification says so.
- **Click the icon** to open Gamehost again. Hover over it to see how many servers are live.
- **Right-click the icon** for a menu:
  - every server with its version and status: open a live one in the browser, or start a stopped one
  - Start all / Stop all
  - Update Gamehost, when an update is out
  - Quit Gamehost, which stops the servers (saving each league) and exits
- **Notifications** appear while Gamehost is in the tray if a server crashes or an update is out.
- **Only one Gamehost per folder.** Opening it again (for example from the .bat) brings up the copy that's already running.
- **Opening at sign-in:** with **Settings → Open Gamehost when I sign in to Windows**, Gamehost starts in the tray and starts the servers marked to start.

To make the window's **✕** quit instead, turn off **Settings → Background**. On Linux there's no tray icon, and closing the window quits as before.

## Updating Gamehost

Gamehost checks [its releases on GitHub](https://github.com/Soms-IFL/Gamehost/releases) when it opens and every 12 hours. When a newer version is out, a banner shows under the top bar:

- **Update now** downloads the release, checks it against the SHA-256 checksum GitHub publishes, and replaces Gamehost's own files. Your servers, leagues, settings, logs and Gamecast copies are never touched. The files it replaces are backed up to `backups\gamehost-<old version>\`. Then Gamehost offers to restart, and starts again any servers that were running.
- **What's new** opens the release notes.
- **Skip this version** stops the banner for that release; **✕** hides it until next time.

Turn automatic checks off, or check right away, in **Settings → Updates**. Updates are only ever downloaded from GitHub. If Gamehost runs from a git checkout, it doesn't update itself; use `git pull` instead.

Gamehost 1.0 and 1.1 have no updater, so download 1.2 or newer from the releases page once; it updates itself from then on.

## Importing servers you already host

Click **Import** (or press Ctrl+I) to bring in leagues you set up before Gamehost, for example with Gamecast's `setup.bat` / `setup.sh`. Gamehost searches your home folder for Gamecast installs (v1 or 2.0) and for stand-alone data folders. To search somewhere else, such as another drive or `/opt`, use **Choose folder…**.

Each league keeps its port, listen address, admin password and saved games:

- **Its own Gamecast folder** (on by default): the league keeps running on the exact code it was played on, so replays still match their results. Turn this off to use Gamehost's shared copies instead: v1 leagues go on the shared v1 copy and 2.0 leagues on the shared 2.0 copy, so nothing gets upgraded.
- **Copy into Gamehost** (off by default): copies the data folder into `servers\` and leaves the original untouched. Otherwise Gamehost uses the data folder where it is.
- **Start-at-login shortcuts** (Windows): moves the shortcut that Gamecast's setup made into `removed-startup-shortcuts\`, so the league doesn't also start outside Gamehost. Move it back to restore it.
- **Port clashes:** if another Gamehost server already uses the port, the imported league gets the next free one, and Gamehost tells you so you can update port forwards.
- **Already running:** a league whose port is in use is probably still running outside Gamehost. Stop it before starting it from Gamehost. On Linux, Gamehost also reads the `ifl` systemd service (including `IFL_DATA_DIR` and `PORT`) and gives you the command to turn it off.

## Gamecast versions

Gamehost can run two versions of Gamecast, each from its own shared copy:

| Version | What it is | Shared copy | Badge |
| --- | --- | --- | --- |
| **Gamecast 2.0** | Season 5, the conference split, 3D Gamecast (latest) — [GitHub](https://github.com/Soms-IFL/Gamecast) or [EZject](https://ezject.colebolebole.site/IFL/Gamecast) | `Gamecast\` | blue **2.0** |
| **Gamecast v1** | The original twelve-club league, archived — [GitHub](https://github.com/Soms-IFL/v1) or [EZject](https://ezject.colebolebole.site/IFL/v1) | `Gamecast-v1\` | gold **V1** |

- **Pick a version** for each server in **Add server** or **Edit**. The third choice, "a specific Gamecast folder", runs a server from any other copy, such as an imported install. Gamehost detects which version that folder is.
- **Installing:** a version is downloaded the first time a server needs it: when you save the server, or when you start it. You can also install or update either version from **Settings**. **Update Gamecast** updates every copy that's installed or in use. A copy can't be updated while a server is running from it.
- **Download source:** Gamecast can come from GitHub or EZject, which host the same files. Pick one when Gamehost offers to download, or in **Settings → Download from**; Gamehost remembers it for installs and updates. A git copy from either site switches to the one you picked at its next update; a copy cloned from anywhere else keeps its own remote. Gamehost's own updates always come from GitHub.
- **Labels:** each server's version shows in the table's **Gamecast** column, as a badge on its ticker tile, and as a chip in the console header. A server that runs from its own folder is marked "own copy" in the table and with a `*` on its badge. The header line lists the installed versions.
- **Switching** an existing league between versions asks you to confirm. Moving a v1 league to 2.0 upgrades its save, and v1 can't read it after that, so back up first; Gamecast's `UPDATE.txt` explains how to check a save with `node server.js --check-upgrade`. Moving a league to an older version isn't supported by Gamecast.

## What it does

- **Several servers at once.** Each server has its own name, port, listen address, admin password, data folder and Gamecast version (2.0 or v1).
- **Ports.** Gamehost won't save two servers on the same port, and before starting a server it checks that no other program is using the port. **Find a free port** picks the next open one.
- **Start, stop, restart**, one server or all of them. Stopping asks Gamecast to save the league first and only force-closes it after the stop timeout (15 s by default, set in Settings).
- **Crash recovery.** A server that exits unexpectedly is restarted after 3 seconds. Gamehost gives up after 5 crashes within 2 minutes.
- **Import** leagues you already host, with their settings and saved games.
- **Console** for each server, also saved to `logs\<server>.log`.
- **Extras:** open in browser, copy the local or network address, open the data folder, show the admin password, add a Windows Firewall rule for the port, start servers when Gamehost opens, and open Gamehost when you sign in to Windows (minimized).

## Look

The window is styled after the Gamecast site: its navy dark theme, Inter and Barlow Condensed type, the IFL crest, a server ticker in the style of the scores ticker, and rounded cards and pill buttons. The sun/moon button at the top right switches between the dark and light themes, like on the site, and Gamehost remembers your choice.

## Files

| Path | What it is |
| --- | --- |
| `gamehost.pyw` | The app |
| `assets\` | The IFL crest (SVG, and an .ico for the tray) and the Inter / Barlow Condensed fonts (SIL Open Font License), loaded privately so nothing needs installing |
| `IFL Gamehost.bat` / `gamehost.sh` | Launchers for Windows / Linux |
| `gamehost_shim.js` | Small Node preload that lets Gamehost stop a server cleanly on Windows |
| `gamehost.json` | Your servers and settings (created on first save) |
| `servers\<name>\data\` | Default data folder for each server (league, config.json, videos) |
| `logs\` | Console logs |
| `Gamecast\` / `Gamecast-v1\` | The downloaded Gamecast 2.0 / v1 code |

**Download / update Gamecast** only replaces the code. The data folders sit outside `Gamecast\`, so leagues are not touched. Read Gamecast's `UPDATE.txt` before updating an existing league to a new major version.

To host an existing league, point a server's **Data folder** at that league's `data` folder. If the admin password is left empty, the one in that folder's `config.json` is used.

## License

MIT, like Gamecast (see [LICENSE](LICENSE)). The Inter and Barlow Condensed fonts in `assets/fonts` are under the SIL Open Font License; their license texts are in that folder.

## How servers are launched

For each server, Gamehost runs `node -r gamehost_shim.js server.js` in the Gamecast folder with these environment variables:
`PORT`, `HOST`, `IFL_DATA_DIR`, `IFL_API_RATE`, `IFL_VIDEO_MAX_MB`, and `IFL_ADMIN_PASSWORD` (only if one is set).
