# In-Jeep logger: a Raspberry Pi that records every drive

A Raspberry Pi lives in the Jeep with the OBDLink EX plugged into it. It starts
with the key, records every drive with the same recorder the app's dashboard
uses, and sends each drive to your PC over home WiFi. Drives show up in
`Documents\jeep-data` as folders named like `2026-11-20 0815 jeep drive`, with
the usual `report.md` (for you or an LLM), `report.json` and `log.csv`. The
app's **Drives** page lists them.

## What to buy (about $110)

| Part | About | Notes |
|---|---|---|
| Raspberry Pi **4 Model B, 1 GB** (or a 3 A+, 3 B/3 B+, Zero 2 W or Zero W) | $35 | Any of these works with the power board and the logger. The **Pi 4 1 GB** is the one that's usually in stock at its normal price (Raspberry Pi approved resellers such as PiShop.us). Its pin header is fitted and it has full-size USB ports, so the OBDLink plugs straight in. The 1 GB version is plenty. The Zeros need a 2x20 pin header (pre-fitted on "WH" versions) and the OTG adapter below. |
| Silicognition **LiFePO4wered/Pi+** | $50–60 | The power board that makes shutdown safe. With a Pi 4 use the **18650** version (the small 14500 cell is not enough for it). Buy a listing that **includes the cell**. If you buy the cell separately it must be a **3.2 V LiFePO4** cell of the size listed (usually 18650). A normal 3.7 V lithium cell looks the same and would damage the board. |
| High-endurance microSD, 32 GB | $10 | SanDisk High Endurance or Samsung PRO Endurance. |
| Micro-USB OTG adapter (micro-USB male to USB-A female) | $6 | **Zero 2 W and Zero W only.** The OBDLink EX plugs into this, and this into the Pi's **USB** port (the inner one, not "PWR"). On the Pi 4 and Pi 3 boards the OBDLink plugs straight into a USB port. |
| USB car charger (2.4 A or more) + short micro-USB cable | $12 | Plugs into the power board's USB input, **never the Pi's own power socket** (the board feeds the Pi through the pin header). Use a 12 V outlet that goes **off with the key**. |
| Small case or Velcro | $5–10 | |

All of these run the same software. The Pi 4 and Pi 3 boards use more power than a Zero
(about 3 W against 1 W), which makes no difference here: the car charger supplies it
while driving, and the battery only has to carry it for a few minutes after the key is
off. The power board's maker has tested it with the Pi 4: it supplies 2 A continuously,
and the logger's Pi 4 draws well under 1 A. A Pi 4 is credit-card sized (85 x 56 mm), and
a case with a passive heat sink is worth it in a hot truck. Don't use a Pi 5: it needs
more current than the power board is built for.

The original **Zero W** works too, with three differences:
- In Raspberry Pi Imager choose **Raspberry Pi Zero** as the device and **Raspberry Pi OS
  Lite (32-bit)**. The 64-bit version doesn't run on it.
- It is slower. The install takes 20 to 40 minutes, and saving a long drive after the key
  is off can take a minute or two. The logger waits for that before shutting down.
- Its WiFi only uses 2.4 GHz. Most home routers offer both, so this rarely matters, but
  a 5 GHz-only network won't work.

## Why it won't corrupt the SD card

- **Power board.** The Pi runs from the board's small LiFePO4 battery while the
  car charger keeps it full. When you turn the key off, the board notices the
  charger has gone dead. The logger finishes and saves the drive. It waits 3 minutes
  to be sure the power is really off (a quick stop keeps the Pi running), then gives
  the upload up to 5 minutes more (less if everything is already sent, or if your PC
  isn't answering). Then it shuts the Pi down properly, and the board cuts power. When you
  start the truck, the board powers the Pi up again. The battery also rides
  through the voltage dip while cranking. LiFePO4 handles a hot parked car far
  better than ordinary lithium packs.
- **Careful writing.** The drive's log is forced onto the card every 5 seconds,
  each drive has its own folder, and settings files are replaced in one step,
  never half-written. If power were ever cut abruptly, at most a few seconds are
  lost. At the next start, the drive is finished from what reached the card, and
  its report is marked "saved after a power cut". A recording too damaged to finish is set
  aside, a file that can't be read holds back only its own drive, and a damaged settings
  file is replaced by a copy of the last good one. The Pi reports each of these to the PC.
- **Fewer writes.** The installer moves the system's own logs into memory, turns
  off the swap file and background updates, and turns on automatic file system
  repair at start-up.

## Setting it up (once)

### 1. Prepare the SD card on your PC

1. Install **Raspberry Pi Imager** from raspberrypi.com/software and open it.
2. **Device:** Raspberry Pi 4, Raspberry Pi 3, Raspberry Pi Zero 2 W, or Raspberry Pi Zero (for the Zero W).
   **Operating system:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)**, or the **32-bit** one for the Zero W. **Storage:** the SD card.
3. Press **Next**, then **Edit settings** (or "Customise", depending on the version):
   - Hostname: `wrangler-pi`
   - Username and password: choose any, and write them down
   - Wireless LAN: your home WiFi name and password, and your country
   - Services tab: **Enable SSH**, **Use password authentication**
4. Save, then write the card.

### 2. First start, at home

1. Put the card in the Pi. Assemble the power board and its battery on the Pi
   following the board's instructions.
2. Power it from any USB charger in the house (into the power board's input). Wait 3 minutes.

### 3. Install the logger from the app

1. Open **Wrangler Diagnostics** and go to **The Pi**, then open **Install the logger on a Pi**.
2. Pi's name: leave `wrangler-pi.local`. Fill in the user name and password from step 1.
   Power board: **LiFePO4wered/Pi+**.
3. Press **Install on Pi** and wait 5 to 15 minutes (20 to 40 on a Zero W). Progress shows on the page.
   The Pi restarts at the end.
4. Tick **Start the receiver when Windows starts**.
5. If Windows asks whether to allow Python on your network, click **Allow** (private
   networks). That is what lets the Pi reach the PC.

If the app can't find `wrangler-pi.local`, look up the Pi's address in your WiFi
router's list of devices (for example `192.168.1.57`) and type that instead.

### 4. In the Jeep

1. Plug the OBDLink EX into the truck's port and into the Pi's USB port (on a Zero, through the OTG adapter).
2. Plug the car charger into a 12 V outlet that turns off with the key. Connect it to the power board.
3. Tuck the Pi somewhere it won't get stepped on. Under or behind the dash beats the
   top of the dashboard in the sun.

That's it. The Pi's green light tells you what the logger is doing:

| Green light | Meaning |
|---|---|
| Solid on | Key on: reading codes and readiness. Wait a few seconds before starting the engine. |
| Blink code 13 | Ready to crank: watching the battery voltage. Start the engine now. One long blink (1 s), a 1 s pause, three blinks of half a second on and half a second off (3 s in all), a 2 s pause, then it repeats. |
| Heartbeat | Recording the drive. |

Starting the engine during blink code 13 records the battery check: resting voltage,
the lowest voltage while cranking and how long it cranked, for each attempt if it took more than
one. If the engine stalls during the drive, the next start is measured the same way.
Starting it sooner is fine: the drive is still recorded and the codes are read again if the
crank interrupted them, but the crank is measured with only a few voltage readings.

Key on without the engine ever running is kept as a small "no start" record: every voltage
reading (`voltage.csv`), the drops in it (a starter click shows, not only a crank), the codes,
and why it ended. It arrives on the PC as `... jeep no start` and stays out of the drive
history charts. There is one per key on, plus one for each further 10 minutes in which the
voltage dropped. Key ons under 10 seconds with no drop aren't kept. If the battery is too weak
for the engine computer to answer at all, there is nothing to record.

The dip while cranking can knock the adapter out for a few seconds (CAN ERROR, a reset,
or USB dropping). The logger carries on through that for up to 15 seconds
(`crank_ride_through_s`), setting the adapter up again as needed, and marks the gap as
"lost contact during the crank" in the report. With the engine running it does the same for up
to 10 seconds (`drive_ride_through_s`), so one garbled answer doesn't split a drive in two. A single reading that keeps failing while the
engine speed is still answered is left alone for a minute or more and listed in the report; the
rest of the drive is recorded as usual.
When the truck stays quiet after that, the drive ends as "key off (power went off)" if the
power board sees the outside power gone too, unless the last speed was over about 9 mph: then
the plug more likely came loose, and it ends as "lost contact". A recording whose voltage dipped like a
crank is kept even if the adapter never came back.

### A second Pi, in the Trax

The Trax gets its own Pi and adapter, and sends to the same PC. Follow the steps above with
these differences:

1. In Raspberry Pi Imager, use the hostname `trax-pi`.
2. Install from **Trax Diagnostics** (its page **The Pi**), not from Wrangler Diagnostics.
   That is what tells the Pi which car it is in and gives it the Trax's own pairing code.
   The Pi's name there is already `trax-pi.local`.
3. In the router, give `trax-pi` a reserved address, as for the Jeep's Pi.

Nothing changes for the Jeep, and its Pi doesn't need another install. The one receiver on the PC
serves both cars: Jeep drives go to `Documents\jeep-data`, Trax drives to `Documents\trax-data`.
Both Pis update themselves from the PC. If the Trax's page **The Pi** says an older copy of the receiver is
running, restart the PC once.

### Finishing the survey with a driveway idle

The full survey is off: every drive is a normal log. To finish its mapping, with the Pi on
at home, open **Data survey** on the app's page **The Pi**, press **Run at the next idle** and wait
for "Ready" (the Pi picks it up at its next check-in, within about a minute). Then start the
engine and let it idle in Park. (By hand: `ssh <user>@<pi address> sudo systemctl start
wrangler-survey-once`.) The survey runs
while the truck sits still and stops by itself when the mapping is done or the truck moves;
normal logging carries on after it. It remembers where it got to, so it can take several idles.
Its report has a table, "What has been asked", with every range of addresses and items: how many
there are, how many were asked, how many never were, and how many answered.

## Day to day

- Nothing to do. Drive as usual.
- Drives reach the PC when you pull in at home, while the Pi is still on its
  battery, or the next time you start the truck at home. The PC can be off or asleep: drives wait on the
  Pi (it keeps hundreds) until both are on at home.
- Trips shorter than one minute of engine running (moving the truck) are kept only when the
  crank was recorded.
- Mode 06 (misfire counts included) and readiness are read again about every 10 minutes, at a
  stop when there is one and by 15 minutes at the latest. Logging pauses while they are read.
- The page **The Pi** shows when the Pi last checked in, and how many drives are waiting.
- **The PC updates itself once a day.** The receiver asks GitHub for a newer version, installs it
  only if GitHub's tests passed, and only while no drive is arriving and neither app is open,
  then restarts itself. If the new version won't run, it puts the one before back and doesn't try
  that version again. **Drive receiver** on that page shows the last check. It needs the receiver running (tick
  **Start the receiver when Windows starts**) and "Update automatically" on in both apps.
- **Updates are automatic.** When the app on the PC has updated, the Pi takes the same
  logger from the PC the next time it is home with every drive sent and no drive
  running. It always looks at key off, before it shuts down, however short it was on. Each file is checked
  against its SHA-256 and the new version must load before it replaces the old one,
  which is kept. The new version starts right away on outside power, or at the next
  boot when the Pi is shutting down on its battery. If it doesn't stay running, the
  old version is put back by itself after 3 tries and that build isn't tried again.
  Only a change to the setup files (the install script or the services) still needs
  **Install on Pi**; the page says so. The settings file is never touched.
- Hidden engine data: on every drive the Pi also reads some of the engine computer's
  unlabeled items on each pass (the ones the survey found: ten until each has been looked at
  enough, then three) and sends them along in
  `items.csv`. **Hidden engine data** in Settings fits them against the known
  readings when you press **Run the decoder**. To turn it off, set `"item_watch": false` in `/etc/wrangler-logger.json`.

- Pi health: each drive also brings `pi-health.jsonl`, how the Pi itself was doing: its
  temperature and low-voltage flags every 30 seconds, adapter resets, restarts of the logger and
  the logger's messages. `pi-drive.json` has the summary (`pi_health`).

- Journal: each drive also brings `journal.jsonl.gz`, every request the Pi sent to the adapter and
  the reply exactly as it came back, with the time. It is kept beside the usual files and changes
  nothing about them. It adds about 4 MB per hour of driving on the Pi while recording and about a
  tenth of that once the drive is saved (estimates, not yet measured on the truck). It stops by itself at 192 MB or
  when the card has less than `min_free_mb` free, and a fault in it never stops a recording. To turn
  it off, set `"journal": false` in `/etc/wrangler-logger.json`.

## A PC that sleeps (Wake-on-LAN)

The receiver can run on a PC that sleeps between drives. When the Pi has drives waiting and no
receiver answers, it wakes that PC over the network, keeps trying for up to 90 seconds (still
inside its 150 seconds on battery), and sends the drives. Afterwards the receiver keeps Windows
awake for 10 minutes, so a sync program such as Google Drive can copy the new drive, and then
the PC sleeps on its usual schedule. The Pi only wakes the PC when it has drives to send.

1. Plug the PC into the router with a cable. Waking over WiFi works on few PCs.
2. In the PC's BIOS, turn on "Wake on LAN" (sometimes "Power On by PCI-E" or "Resume by LAN").
   Turn off "ErP" or "Deep Sleep" if it's there.
3. In Windows: Device Manager > Network adapters > the Ethernet adapter > Properties.
   On Power Management, tick "Allow this device to wake the computer" and "Only allow a magic
   packet to wake the computer". On Advanced, set "Wake on Magic Packet" to Enabled.
4. Test it: put the PC to sleep and wake it from a free Wake-on-LAN phone app on home WiFi.
5. In the app on that PC, open **The Pi**, then **Install the logger on a Pi**. Press **Use it** next to
   "This PC's network card address" (or type it in the "Wake this PC" box), then press
   **Install on Pi**.

Waking works from sleep. From a full shutdown it depends on the PC. The receiver starts when
you sign in, so after a Windows Update restart, turn on Settings > Accounts > Sign-in options >
"Use my sign-in info to automatically finish setting up after an update".

## How it works (for the curious, or an AI helper)

- Pi: `wrangler_obd/carlogger.py`, run by the systemd service `wrangler-logger`
  from `/opt/wrangler/src`, with settings in `/etc/wrangler-logger.json`. Drives
  are kept in `/var/lib/wrangler/drives/<pi>-<date>-<time>/`, and the folder is
  named `….partial` while recording. Logs: `journalctl -u wrangler-logger`.
- PC: `wrangler_obd/receiver.py`, a small web server on port 47800 that also
  answers "who's there?" broadcasts on UDP port 47801. Every request carries
  the pairing code stored in `Documents\jeep-data\pi-pairing.json`, and every file
  is checked with SHA-256. A drive only counts as delivered once the PC confirms it.
- Power board: `lifepo4wered-cli`. The logger sets `auto_boot` to 3 (start
  when outside power appears) and `auto_shdn_time` to 15 minutes as a backstop. On board
  versions with a clock (`lifepo4wered-cli get rtc_time`), the Pi copies internet time to
  the board when it is home, and takes the board's time at start-up when it has no
  internet, so drives get the right date.
  These go in the board's memory, not its flash, so taking the battery out for
  a few minutes resets them.
- Installer: `wrangler_obd/pisetup.py` (SSH via `paramiko`, installed on first
  use) and `wrangler_obd/pi/install.sh`.

## Live sessions (hands-on, read-only)

For exploring the truck's data with the Jeep idling in the driveway: a person
(or Claude, working through the PC) sends one request at a time and sees the
truck's answer within seconds.

**Setup:** nothing extra. "Install on Pi" from the PC installs the live
service, lets the Pi's user start and stop it without a password, and gives the
PC a login key for the Pi (made once, in the PC user's `.ssh` folder), so
`ssh <user>@<pi address>` from that PC no longer asks for the password.

**During a drive** nothing needs starting: the logger answers `live ask` itself, in
between its passes (at most about a second per pass), so the drive keeps recording.
Only read requests and `ATSH` (which module) are sent then; adapter settings and
`monitor` wait for a parked session. Questions asked with no drive running are told so
after 2 minutes. Everything asked and answered is saved in `/var/lib/wrangler/live/`.

**A parked session**, from the PC:

    ssh bryandew@10.0.0.29 "sudo systemctl start wrangler-live"
    ssh bryandew@10.0.0.29 "python3 -m wrangler_obd.live ask ATSH7E0 2101 2102"
    ssh bryandew@10.0.0.29 "sudo systemctl stop wrangler-live"

(`PYTHONPATH=/opt/wrangler/src` may be needed in front of `python3`.)

- Starting a session pauses the logger (a drive in progress is saved first).
  Stopping it, 10 minutes without a request, or 2 hours in all, starts the
  logger again.
- Only read-only requests reach the truck: services 01-03, 05-07, 09, 0A, 18,
  19, 1A, 21, 22, 3E, and 10 01 / 10 81 (stay in the normal session). Anything
  that writes, clears codes, resets, changes session or asks for security
  access is refused before it is sent, and so is anything longer than one
  request (7 bytes). Of the adapter's own commands only a short list is allowed:
  which module to ask and listen to (`ATSH`, `ATCP`, `ATCRA`, `ATCF`, `ATCM`, `ATAR`),
  flow control (`ATFCSH`, `ATFCSM`, `ATFCSD` starting with 30, 31 or 32), the
  standard protocols (`ATSP`/`ATTP` 0-9, `STP` 33-36, 53, 54, 63, 64, `STPBR`),
  waiting time (`ATST`, `ATAT`), how replies look (`ATE`, `ATL`, `ATS`, `ATH`,
  `ATAL`, `ATNL`, `ATCAF1`), and `ATI`, `AT@1`, `ATRV`, `ATDP`, `ATDPN`, `ATD`, `ATZ`. `monitor N`
  listens to the bus for N seconds (60 at most).
- Every request and answer is logged in `/var/lib/wrangler/live/`.
