# bookOS

**A tiny Linux operating system that does one thing: read ebooks.** A MOSS project.

bookOS boots straight into your library. There is no desktop, no app store, no
notifications, and no Android. It's just a Linux kernel, a few system services,
and a reader. You run it on your Mac in a phone-shaped emulator, at any screen
size from a small phone to a tablet.

<p align="center"><img src="docs/home.png" width="300" alt="bookOS home screen"></p>

- **Home** with one big **Ebooks** button and a *Continue reading* card
- **Library** of your EPUB books, with covers and % read
- **Reader** with real book pages: tap or swipe to turn, chapters, adjustable text, hyphenation
- **Remembers your place** in every book
- **Any screen size**: phones, small phones, and two-page spreads on landscape tablets

---

## Requirements

| | |
|---|---|
| Computer | Mac with Apple Silicon (M1 or newer) |
| Software | [Homebrew](https://brew.sh). The setup installs the rest (the QEMU emulator) |
| Disk | About **3 GB** free |
| Internet | About **1 GB** of downloads the first time |
| Books | One or more DRM-free `.epub` files |

---

## Setup (about 10 minutes, mostly downloads)

**1. Get the code**
```sh
git clone https://github.com/PriyadharshanSaba/bookOS.git
cd bookOS
```

**2. Add your books.** Copy your `.epub` files into `userdata/books/` (your personal data folder: never committed; see `userdata.example/`).
```sh
mkdir -p books
mkdir -p userdata/books && cp ~/Downloads/*.epub userdata/books/
```

**3. Build bookOS.** This installs QEMU, downloads Alpine Linux, and turns it into bookOS.
You only do this once.
```sh
make os-build
```

**4. Start it.**
```sh
make os-run
```
A phone-shaped window opens and bookOS boots in a few seconds. Tap **Ebooks**, pick a
book, and start reading. Your mouse is the finger: click to tap, drag to swipe.

To turn it off: `make os-down`.

---

## Pick a device

The window is drawn at the **real physical size** of the device: hold a phone up
to your screen and they match. bookOS measures your Mac's display to do this.

```sh
make os-down                      # changing the device needs a restart
SIZE=phone make os-run            # 6.3-inch phone (the default)
SIZE=small make os-run            # 5-inch compact phone
SIZE=large make os-run            # 6.8-inch large phone
SIZE=ereader make os-run          # 6.8-inch e-reader, 3:4 like a Kindle-style reader
SIZE=tablet make os-run           # 10.9-inch tablet
SIZE=tablet-land make os-run      # tablet on its side: two pages, like an open book
SIZE=1080x2340 INCHES=6.1 make os-run   # any screen: pixel shape + diagonal
```
If a device is taller than your screen (a tablet on a laptop), it is shown smaller,
and the command tells you by how much. Everything else stays the same.

---

## How to read

| To... | Do this |
|---|---|
| Turn the page | Tap the right side of the page, or swipe left |
| Go back a page | Tap the left third of the page, or swipe right |
| Open the menu | Tap the top of the page |
| Jump to a chapter | Menu → **☰** (Contents) |
| Change text size, font, margins, page color | Menu → **Aa** |
| Jump anywhere in the book | Menu → drag the slider at the bottom |
| Go back to the library or home | Menu → **‹ Library**, then **‹ Home** |

Keyboard: **→ / Space** next page, **←** previous page, **Esc** go back.
Press **Ctrl + Option + G** to get your mouse back from the window.

---

## Everyday commands

| Command | What it does |
|---|---|
| `make os-run` | Start bookOS |
| `make os-down` | Turn bookOS off |
| `make os-books` | Copy new books from `userdata/books/` into the running bookOS |
| `make os-update` | Reinstall the reader after you change its code (no rebuild) |
| `make os-build FORCE=1` | Rebuild bookOS from scratch (your books are copied in again) |
| `make os-ssh` | Developer shell inside bookOS (the device itself has none) |
| `make help` | List every command |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| The phone looks the wrong size | bookOS sizes it for the screen the Terminal is on. Move Terminal to the other screen and run `make os-down` and `make os-run` again. |
| The library is empty | Put `.epub` files in `userdata/books/`, then `make os-books` (bookOS must be running). |
| A book doesn't open | It's probably DRM-protected (bought from a store). Only DRM-free EPUBs work. |
| *bookOS is already running* | `make os-down` first, then `make os-run`. |
| Black screen or no reader | Read the boot log in `logs/bookos-console.log`, or run `make os-ssh`. |
| Something got broken | `make os-build FORCE=1` rebuilds a clean bookOS (the download is reused). |

---

## How it works

bookOS is [Alpine Linux](https://alpinelinux.org) trimmed into an appliance:

```
QEMU emulator on your Mac (a phone-shaped screen + touch-like pointer)
└── Linux kernel (Alpine linux-virt)
    └── OpenRC (the init system)
        └── auto-login as "reader" on the screen
            └── cage       a kiosk display server: one app, fullscreen, nothing else
                └── bookOS  the reader (Python + WebKit), restarted if it ever exits
```

- **The reader** (`linux/bookos.py`) is a fullscreen WebKit window. A tiny built-in
  server reads book files straight out of each `.epub`, which is just a zip of web pages.
- **The interface** (`app/assets/ui/`) is HTML, CSS and JavaScript. Each chapter is laid
  out as screen-sized columns, and turning a page slides one column over.
- **The build** (`scripts/os.sh`, `linux/provision.sh`) starts from Alpine's official
  cloud image, installs what bookOS needs (cage, WebKit, fonts, hyphenation), creates the
  `reader` user, and makes the screen boot straight into bookOS with no boot text.
- **Real-size screens:** `os.sh` reads your Mac's display size and density, works out
  how many pixels a 6.3-inch phone covers on it, and boots bookOS with exactly that
  screen. The reader lays text out at 160 units per inch (Android's standard), so
  letters are the size they'd be on a real phone. Screen, scale and timezone reach
  bookOS through QEMU at boot, so one image fits every device.

---

## Also in this repo

bookOS grew out of experiments with Linux and Android. They still work:

| Commands | What you get |
|---|---|
| `make setup avd up`, then `make app app-books` | The same reader as an Android app on the Android emulator |
| `make rootfs deploy provision`, then `make shell` | Alpine Linux running *inside* Android (chroot), sharing Android's kernel |
| `make vm-setup vm-up vm-desktop` | A plain Alpine Linux VM with an Xfce desktop |

These need the Android SDK (`make setup` installs it, about 6 GB). Design notes and the
full history of fixes are in [HANDOFF.md](HANDOFF.md).

---

## Project layout

```
linux/        bookOS for Linux: the reader, the session, and the OS setup script
app/          the reader interface (app/assets/ui) + the Android app version
userdata/     your personal data: books, contacts, Wi-Fi, backups (not committed;
              layout in userdata.example/, guarded by make check-private)
scripts/      build and run scripts used by the Makefile (os.sh builds bookOS)
config.env    settings for the Android and VM experiments
Makefile      every command (make help)
```
