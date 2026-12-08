# simple-arduino-web-compiler

A self-hosted, mobile-friendly web page for compiling Arduino sketches on your own server.
Paste code or upload a project `.zip` from your phone, compile it with the official
[`arduino-cli`](https://github.com/arduino/arduino-cli), and download the `.bin` / `.hex`.
You don't need a laptop.

> 📱 **This project was created to compile Arduino code over the web from a smartphone.** You paste the
> code or upload a project zip on the phone, the server compiles it, and you download the `.bin`.
> You don't need a computer for any of it.

> ⚠️ **Use at your own risk.** This is a hobby project and comes with no warranty. Test every firmware
> before you use it on real equipment, and never expose the server to the internet
> (see [Security](#security)).

> Built with the help of [Claude](https://claude.ai) (Anthropic), which wrote most of the code from my requirements and testing.

🇵🇹 [Leia em português](README.pt.md) · Sister project: [simple-openscad-web-slicer](https://github.com/LIDH08/simple-openscad-web-slicer)

<p align="center"><img src="docs/screenshot-result.jpg" width="320" alt="Compile result on an Android phone"></p>

## Why

The Arduino IDE has no self-hosted web version, and Arduino Cloud runs on someone else's servers.
This project is one Docker container that you run next to your other services, for example on a
home server or a Frigate/Home Assistant box. You use it from any browser on your network.

## Features

- **Paste and compile** from a phone. The code editor has syntax highlighting, and you can tap a
  compiler error to jump to that line.
- **Import a project `.zip`**. The server reads the board, board options and compiler flags,
  installs missing cores and libraries, and then compiles. A re-import updates the project and
  backs up the previous version.
- **Download the build output**: `.ino.bin` for OTA, `.merged.bin` to flash at 0x0 on ESP32,
  and `.hex` for AVR. You can also download everything as one `.zip`.
- **Board picker** with all board options as drop-downs (PSRAM, flash size, partition scheme, USB CDC…).
  Settings are saved per project.
- **Compiler flags per project**, for example to configure TFT_eSPI without editing `User_Setup.h`.
- **Per-project private libraries**: put a `libraries/` folder in the zip.
- **Library manager**: search the Arduino index, or install from a Git URL or a `.zip`.
- **Core manager**: ESP32, AVR, ESP8266, RP2040, or any board manager URL.
- Multi-file projects (`.ino`, `.h`, `.cpp`, `.c`), project export, and incremental builds.
- One compile or install runs at a time, and the others wait in a queue. Optional HTTP Basic auth.

The UI text is in Portuguese. If you would like to add translations, pull requests are welcome.

## Quick start

```bash
git clone https://github.com/LIDH08/simple-arduino-web-compiler.git
cd simple-arduino-web-compiler
nano docker-compose.yml        # set APP_PASSWORD
docker compose up -d --build
docker compose logs -f         # first start installs the ESP32 core (several minutes, ~1-2 GB)
```

Then open `http://SERVER-IP:8095` and log in as `admin` with your password.
On Android Chrome, use ⋮ → *Add to Home screen* to get an app-like shortcut.

### Configuration (`docker-compose.yml`)

| Variable | Default | Meaning |
|---|---|---|
| `APP_USER` / `APP_PASSWORD` | `admin` / `muda-esta-senha` | Basic auth. An empty password disables auth (trusted LAN only). |
| `DEFAULT_FQBN` | `esp32:esp32:esp32s3` | Board for new projects |
| `CORES` | `esp32:esp32 arduino:avr` | Cores installed on first start |
| `BOARD_URLS` | Espressif index | Extra board manager URLs (space-separated) |
| `LIBS` | empty | Libraries installed on start, e.g. `ArduinoJson HX711` |
| `cpus` / `mem_limit` | `2.0` / `3g` | Keeps compiles from starving other services |

Everything is stored in `./data`: projects, cores, libraries, build output and backups. Back up this folder.

## Project zip format

```
my_project/
├── my_project.ino        ← main sketch (another name is detected and renamed)
├── config.h, display.cpp ← any .h/.cpp/.c/.ino files
├── arduino-web.json      ← settings (optional)
└── libraries/            ← private libraries for this project only (optional)
```

`arduino-web.json` (all fields optional):

```json
{
  "name": "my_project",
  "fqbn": "esp32:esp32:esp32s3:PSRAM=opi,FlashSize=16M,PartitionScheme=app3M_fat9M_16MB",
  "flags": ["-DUSER_SETUP_LOADED=1", "-DILI9488_DRIVER=1"],
  "libs": ["ArduinoJson", "RTClib@2.1.4"],
  "cores": ["esp32:esp32"]
}
```

The server also reads `project.json`, and `default_fqbn` from an arduino-cli `sketch.yaml`.
*Menu → Export project* produces a zip in the same format.

`examples/teste_arduino_web` is a small test project. Zip the folder and import it to check that
the board options, compiler flags, an extra header and library auto-install all work.

## Using with an AI assistant

You can ask Claude (or another AI assistant) for a project that imports and compiles in one step.
Paste this at the start of your request:

```text
Write an Arduino project for "simple-arduino-web-compiler" (it builds with arduino-cli). Rules:
- Deliver a .zip with one folder named like the sketch: <name>/<name>.ino as the main file,
  other code in .h/.cpp files in the same folder.
- Include <name>/arduino-web.json with:
  "fqbn": the full board ID with menu options (e.g. esp32:esp32:esp32s3:PSRAM=opi,FlashSize=16M),
  "libs": libraries from the Arduino Library Manager, pinned as "Name@version" when it matters,
  "flags": compiler -D flags (e.g. for TFT_eSPI use -DUSER_SETUP_LOADED=1 and the driver/pin defines
  instead of editing the library), "cores": e.g. ["esp32:esp32"].
- A library that is not in the Library Manager goes inside <name>/libraries/.
- No PlatformIO files or features (platformio.ini is ignored).
- For ESP32, target the current arduino-esp32 core (3.x API).
- Pins, Wi-Fi credentials and constants go in config.h, with placeholders for secrets.
- State the board and the libraries you used at the end.
```

Then import the zip with **📦**: the server applies the board, flags and libraries and compiles.

## Security

This tool compiles code and installs libraries from any URL it is given. **Do not expose it to the
internet.** Keep it on your LAN, or reach it through a VPN (WireGuard, Tailscale). Basic auth over
plain HTTP only stops casual access.

## How it works

The app is a single Flask file (`app/app.py`) and one HTML page that uses CodeMirror 5.
It runs `arduino-cli` in background jobs and streams the output to the page. No database is used;
projects are normal sketch folders.

## Disclaimer

This software is provided "as is", without any warranty. **Use at your own risk.** The author is not
responsible for damage to devices or equipment, or for any other damage caused by its use or by firmware
compiled with it.

## License

MIT. See [LICENSE](LICENSE).
