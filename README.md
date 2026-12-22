# IFL Gamehost

A desktop app for hosting one or more [IFL Gamecast](https://github.com/Soms-IFL/Gamecast) servers from one window. It can also [run in Docker](#running-in-docker), where you manage the servers from a web page.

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

Gamehost is a window app, so it needs a desktop session (or `ssh -X`). On a headless VPS, use the [web panel in Docker](#running-in-docker). With Tk 8.6, which most distributions still ship, the crest and rounded corners are left out; Tk 9 shows them. The Windows-only buttons (firewall rule, start at sign-in) are hidden on Linux.

### First launch

On first launch Gamehost looks for Gamecast servers already on this computer and offers to import them (see below). If it still needs a copy of Gamecast 2.0, it offers to download one into `Gamecast\` next to this file, from GitHub or [EZject](https://ezject.colebolebole.site/IFL/Gamecast), whichever you pick. It uses git when it is installed and a zip otherwise. To use a copy you already have, choose Not now and set its folder in **Settings**.

## Running in Docker

The Docker image has no window. It serves a web panel where you add, start, stop and edit servers and read their consoles. Python and Node.js are in the image, so Docker is all you need.

[Download Gamehost](#get-it), then run the setup script in its folder:

- **Windows:** double-click **`Docker Setup.bat`**
- **Linux or macOS:** `bash docker-setup.sh`

It offers to install Docker if it's missing (on macOS it links to the download), and on Linux Docker's Compose and Buildx plugins too. On Arch-based systems such as CachyOS it uses pacman, which also updates the rest of the system. It asks for a panel password, time zone and port, starts Gamehost, and shows the address to open. If a program already uses one of the league ports, 3000 to 3009, the script switches the leagues to 4000 to 4009, or the next free set. Sign in there and choose **Add server**. Your answers are saved in `.env`; run the script again to change them, or change them in the panel.

### Ports and other container settings

In the panel, open **Settings** and choose **Change…** under **Docker container**. There you can set:

- the ports leagues may use, for example 4000 to 4050 (up to 200 ports)
- the panel's port, password and time zone
- memory and CPU limits, the time allowed for shutting down, whether Gamehost starts with Docker, and the addresses the ports are open on

Saving stops the leagues safely and restarts Gamehost with the new settings, so sign in again afterwards. Servers on a port that is no longer available move to one that is; the panel lists the moves before you confirm. If Docker can't use the settings, for example because another program has one of the ports, Gamehost goes back to the ones it had and shows why.

A container can't change its own ports, so a second small container, `helper`, does it. It can control Docker, which amounts to full control of the computer, so it has no network access and accepts only the settings above. The panel can't reach Docker itself. If you'd rather not run it, delete the `helper` service from `compose.yaml` and use `.env` as below. With rootless Docker, set `DOCKER_SOCK` in `.env` to your socket, such as `/run/user/1000/docker.sock`.

### Setting it up by hand

```
docker compose up -d --build
docker compose logs gamehost
```

The log shows the panel's password. Open `http://<the computer's address>:8080`, sign in and choose **Add server**. Gamehost downloads Gamecast the first time a server needs it. Leagues are on ports 3000 to 3009, for example `http://<the computer's address>:3000`.

The panel keeps its container settings in a file called `.env` next to `compose.yaml`. You can also edit it yourself, then run `docker compose up -d` again:

| Setting | What it does |
| --- | --- |
| `GAMEHOST_PASSWORD=…` | Your own panel password |
| `TZ=America/New_York` | The time zone for game times (UTC if unset) |
| `PANEL_PORT=9000` | The panel's port, if 8080 is taken |
| `LEAGUE_PORTS=4000-4050` | The ports leagues may use (3000-3009 if unset). It can't include 8080 or the panel's port |
| `PANEL_BIND=127.0.0.1:` | Open the panel only on this address, with a colon after it (every address if unset) |
| `LEAGUE_BIND=127.0.0.1:` | The same for the leagues |
| `MEMORY_LIMIT=2048m` | The most memory Gamehost and its leagues may use (`0`: no limit) |
| `CPU_LIMIT=1.5` | The most CPU cores they may use (`0`: no limit) |
| `STOP_GRACE=45s` | How long Docker waits for the leagues to save when it stops Gamehost |
| `RESTART_POLICY=no` | Don't start Gamehost with Docker or after a crash |

- **After a reboot:** Docker starts Gamehost again, and Gamehost starts the servers with "Start this server when Gamehost starts" ticked (on for new servers).
- **Your data** (leagues, settings, logs and Gamecast) is in the `gamehost-data` volume, at `/data` in the container. Rebuilding or `docker compose down` keeps it; `docker compose down -v` deletes it. To back it up, stop the servers and run `docker compose cp gamehost:/data ./gamehost-backup`.
- **Bringing in an existing league:** stop it where it runs now, then copy its data folder in and make it writable:

  ```
  docker compose cp ./my-league/data gamehost:/data/servers/my-league
  docker compose exec -u root gamehost chown -R node:node /data/servers/my-league
  ```

  Then add a server with the league's Gamecast version, and under **More settings** set **Data folder** to `/data/servers/my-league`.
- **Updating Gamehost:** `git pull`, then run the setup script again and press Enter at each question to keep your settings. (`docker compose up -d --build` also works, if your Docker can build without help.) Each league is saved before the container stops. Update Gamecast from the panel's **Settings**.
- **Stopping:** Docker allows 45 seconds. Raise **Time to shut down** in the container settings if you need a stop timeout above 40.

### Uninstalling the Docker version

- **Windows:** double-click **`Docker Uninstall.bat`**
- **Linux or macOS:** `bash docker-uninstall.sh`

It stops Gamehost and removes its containers, leagues, images and files. It first offers to save a copy of your leagues next to the Gamehost folder, and deletes nothing until you type `delete`. Images that something else uses stay, and so does Docker. The Gamehost folder also stays if the desktop app has leagues in it, or if you have changed the code; files of your own are never deleted.

### On the internet

The panel can control every league, and plain `http://` sends its password unencrypted. Before opening it to the internet, put it behind a reverse proxy with HTTPS. For example, with [Caddy](https://caddyserver.com/) on the same computer:

```
gamehost.example.com {
    reverse_proxy localhost:8080
}
league.example.com {
    reverse_proxy localhost:3000
}
```

Then set **Panel address** to `127.0.0.1` in the panel's [container settings](#ports-and-other-container-settings), under **Limits and network**, so it can only be reached through the proxy. Ports that Docker publishes can bypass firewalls such as ufw, so don't rely on one to hide the panel. The panel's **Open league** links use the league's port, not its domain.

Behind a proxy (and with Docker Desktop), Gamecast can see all visitors as one address, so they share the **API rate limit**. Raise it if visitors get rate-limit errors.

### Without Docker

`python3 gamehost_web.py` runs the same panel on any computer with Python 3 and Node.js, at `http://127.0.0.1:8080`. The settings at the top of that file are environment variables. Don't run it and the desktop app from the same folder at the same time.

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
| `gamehost.pyw` | The desktop app |
| `gamehost_core.py` | Runs the servers and downloads Gamecast; shared by the desktop app and the web panel |
| `gamehost_web.py` / `web\` | The web panel |
| `Dockerfile` / `compose.yaml` | The Docker image and how to run it |
| `docker-helper.sh` | Applies the container settings chosen in the web panel |
| `Docker Setup.bat` / `docker-setup.ps1` / `docker-setup.sh` | Set up the Docker version for you, on Windows / Linux and macOS |
| `Docker Uninstall.bat` / `docker-uninstall.ps1` / `docker-uninstall.sh` | Remove the Docker version, on Windows / Linux and macOS |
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
