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

On first launch Gamehost offers to download Gamecast into `Gamecast\` next to this file, using git when it is installed or a zip from GitHub otherwise. To use a copy you already have, choose No and set its folder in **Settings**.

## What it does

- **Several servers at once.** Each server has its own name, port, listen address, admin password and data folder. All of them run from one shared copy of Gamecast, or a server can use a different copy (for a different version).
- **Ports.** Gamehost won't save two servers on the same port, and before starting a server it checks that no other program is using the port. **Find a free port** picks the next open one.
- **Start, stop, restart**, one server or all of them. Stopping asks Gamecast to save the league first and only force-closes it after the stop timeout (15 s by default, set in Settings).
- **Crash recovery.** A server that exits unexpectedly is restarted after 3 seconds. Gamehost gives up after 5 crashes within 2 minutes.
- **Console** for each server, also saved to `logs\<server>.log`.
- **Extras:** open in browser, copy the local or network address, open the data folder, show the admin password, add a Windows Firewall rule for the port, start servers when Gamehost opens, and open Gamehost when you sign in to Windows (minimized).

## Look

The window is styled after the Gamecast site: its navy dark theme, Inter and Barlow Condensed type, the IFL crest, a server ticker in the style of the scores ticker, and rounded cards and pill buttons. The sun/moon button at the top right switches between the dark and light themes, like on the site, and Gamehost remembers your choice.

## Files

| Path | What it is |
| --- | --- |
| `gamehost.pyw` | The app |
| `assets\` | The IFL crest and the Inter / Barlow Condensed fonts (SIL Open Font License), loaded privately so nothing needs installing |
| `IFL Gamehost.bat` / `gamehost.sh` | Launchers for Windows / Linux |
| `gamehost_shim.js` | Small Node preload that lets Gamehost stop a server cleanly on Windows |
| `gamehost.json` | Your servers and settings (created on first save) |
| `servers\<name>\data\` | Default data folder for each server (league, config.json, videos) |
| `logs\` | Console logs |
| `Gamecast\` | The downloaded Gamecast code |

**Download / update Gamecast** only replaces the code. The data folders sit outside `Gamecast\`, so leagues are not touched. Read Gamecast's `UPDATE.txt` before updating an existing league to a new major version.

To host an existing league, point a server's **Data folder** at that league's `data` folder. If the admin password is left empty, the one in that folder's `config.json` is used.

## License

MIT, like Gamecast (see [LICENSE](LICENSE)). The Inter and Barlow Condensed fonts in `assets/fonts` are under the SIL Open Font License; their license texts are in that folder.

## How servers are launched

For each server, Gamehost runs `node -r gamehost_shim.js server.js` in the Gamecast folder with these environment variables:
`PORT`, `HOST`, `IFL_DATA_DIR`, `IFL_API_RATE`, `IFL_VIDEO_MAX_MB`, and `IFL_ADMIN_PASSWORD` (only if one is set).
