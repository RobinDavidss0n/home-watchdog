# internet-watch

Measures an internet line all the time, its packet loss and its traffic through the router, and keeps the spells when the
line is **limited** (it loses packets though it isn't full) or **down**. Home Assistant gets the figures over MQTT.

It is a service of its own beside the watchdog in this repo, in its own container, so neither stops the other.

## How it works

- Twice a second it pings the router and two public addresses. A reply after 2 seconds is a lost one.
- Every 5 seconds it reads the byte and error counters of two of the router's ports over SNMP v3: the one the internet line is
  in, and one whose share of the traffic is worth knowing (the PC's). The ports are found by their names, again after each failed read.
- That becomes a row per 10 seconds and a figure per wall-clock minute, and each minute is judged by the rule.

### The rule

A minute is

- **limited** when both public addresses lose at least `loss_percent` (10 %), the router answers, and no 10 seconds of it went over
  `full_line_mbps` (900 Mbit/s) in either direction: a full line loses packets too, and that is no fault;
- an **outage** when both lose everything and the router answers;
- **clean** when at least one of the two loses less than that, or the line was full;
- not judged when both lose that much but the router doesn't answer either (the fault is nearer than the line), or when less than half
  the pings were sent.

A limited spell starts at the first limited minute and ends once five clean minutes have come in a row, or when an outage starts.
An outage ends with the first minute that has an answer. Either also ends when no minute has been judged for over 10 minutes. Its end is always that of its last bad minute.
A minute that isn't judged counts in none of a spell's figures.

### When the rule fails

- **A slow line that nobody is using shows no loss, so it isn't seen.** The loss comes from sending more than the limited
  line takes; with little traffic every ping gets through. No spell means "no trouble while somebody used the line", not
  "the line was fine".
- A minute of short bursts can look limited: the rate is taken over 10 seconds, so a line that was full for only a part of each reads as
  less than `full_line_mbps`, while the loss still counts.
- While the router doesn't answer SNMP no limited spell starts, since the line might have been full. One that runs goes on by the loss alone.
- Both public addresses having trouble at the same time, the line being fine, looks like a limited line. Choose two in different networks.
- A line that is slower than `full_line_mbps` when nothing is wrong, and full, looks limited. Set it somewhat under what the line really gives.

## Settings

A TOML file; [config.example.toml](config.example.toml) describes every setting. The two passwords are in files of their own that it names.
A setting that is missing, unknown or can't be used stops the service at the start, with a line in its log that names it.

The router needs SNMP v3 switched on, with a user whose password is used for both signing (SHA) and encryption (AES), and 64-bit counters (`ifHCInOctets`).
SNMP v3 takes a user name of at most 32 bytes (in UTF-8: an "å" is two) and a password of at least 8 characters; others are refused at the start.
The broker needs a login that may write under `internet-watch/` and `homeassistant/`.

## What it keeps

In `store.folder`, with times in UTC:

| File | What | How long |
|---|---|---|
| `minutes.sqlite`, table `minutes` | a row per minute: pings sent and lost and the mean reply time per target, bytes and errors per port, the highest 10-second rate each way | for good |
| `minutes.sqlite`, table `spells` | a row per spell: kind, start, end, loss, rates, the PC's share, errors | for good |
| `detail/internet-YYYY-MM-DD.csv` | a row per 10 seconds, a file per UTC day | until something else moves it |
| `detail/long-term.toml` | the rule for an archiving tool (which files, after how many days, what they hold), written at each start | |

The service never deletes anything. While the disk is full or away the newest day's rows and minutes and all the spells wait in
memory. A broken database is put aside as `minutes-broken-<time>.sqlite` and a new one started; the log says so.

When that happens while the service runs, or the database is gone, all the spells go into the new one, but the minutes of before
don't. Found broken at a start, it takes the spells with it: they are only in the file that was put aside.

## In Home Assistant

One device, "Internet", through MQTT discovery. Everything is unavailable while the service is stopped.

| Entity | What |
|---|---|
| `sensor.internet_download`, `sensor.internet_upload` | the line's traffic over the last 10 seconds, Mbit/s |
| `sensor.internet_pc_download` | the PC's, Mbit/s |
| `sensor.internet_port_errors` | the two ports' error counters added up |
| `sensor.internet_loss` | the mean of the two public addresses' loss, % |
| `sensor.internet_reply_time` | their mean reply time, ms |
| `binary_sensor.internet_limited` | on while a limited spell runs, with its `start`, mean `loss` and mean `download` so far |
| `sensor.internet_spells` | how many spells started the last 7 days, with the last 10 in the attribute `spells` |

The first four are unavailable while the router doesn't answer SNMP. The service sends no notices: that is for an automation on `binary_sensor.internet_limited`.

## The spells command

On the machine the container runs on:

```
internet-watch spells                                  # a table of all of them
internet-watch spells --since 2027-03-01 --csv > spells.csv
```

Times are in the settings' `time_zone`. An "ongoing" spell's minutes and figures are up to its last bad minute.

## Install

On a machine with Docker, as the user with uid 1000 (`id -u`), whose folders the container writes in. From this folder in a clone of
the repo:

```
mkdir -m 700 -p ~/.config/internet-watch
mkdir -p ~/internet-watch ~/.local/bin          # Docker would make the data folder root's
install -m 600 config.example.toml ~/.config/internet-watch/config.toml
# Fill it in, and put the passwords in ~/.config/internet-watch/snmp-password and mqtt-password (mode 600).

docker compose up -d --build
ln -s "$PWD/internet-watch" ~/.local/bin/internet-watch
docker logs internet-watch
```

The pings need no root: Docker lets every user in a container open the socket they use.

Update with `git pull` and `docker compose up -d --build`. A change of the settings only needs `docker compose restart`. A spell that runs goes on
after a restart of less than 10 minutes.

## Tests

They need no router, broker or Home Assistant: stand-ins run on localhost.

```
python3.14 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -n 4
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

`docker build --target test .` runs them in the image's Python, except the two that really ping, which a build may not.
