"""What is on disk: the minutes and spells, the day files, and trouble with either."""

from __future__ import annotations

import csv
import shutil
import sqlite3
import tomllib
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from importlib.resources import files

import pytest
from disk import full_disk
from feed import NOON, SETTINGS, Feed, Recorder, at, stored_minutes, table, told

from internet_watch.model import DetailRow, Minute, Pings, Spell, Traffic
from internet_watch.store import Store, StoreError, read_spells
from internet_watch.watch import Watch

HEADER = (
    "time,gateway_sent,gateway_lost,gateway_ms,internet_1_sent,internet_1_lost,internet_1_ms,"
    "internet_2_sent,internet_2_lost,internet_2_ms,line_down_bytes,line_up_bytes,line_errors,"
    "pc_down_bytes,pc_up_bytes,pc_errors"
)
PINGS = {"gateway": Pings(20, 0, 0.5), "internet_1": Pings(20, 2, 6.25), "internet_2": Pings(20, 20, None)}
TRAFFIC = Traffic(
    line_down=50_000_000, line_up=6_000_000, line_errors=1, pc_down=40_000_000, pc_up=5_000_000, pc_errors=2
)


def a_row(start: datetime, traffic=TRAFFIC) -> DetailRow:
    return DetailRow(start, PINGS, traffic)


def a_minute(start: datetime, lost: int = 12) -> Minute:
    pings = {"gateway": Pings(120, 0, 0.5), "internet_1": Pings(120, lost, 6.25), "internet_2": Pings(120, lost, 7.5)}
    return Minute(start, pings, TRAFFIC, 80.5, 9.25)


LIMITED = Spell("limited", NOON, at("12:03"), True, 40.0, 18.5, 110.0, 63.5, 11.0, 5.25, 78.9, 3)
OUTAGE = Spell("outage", at("13:00"), at("13:02"), False, 100.0, 100.0, None, None, None, None, None, None)


def day_file(folder, day: str):
    return folder / "detail" / f"internet-{day}.csv"


def times(folder, day: str) -> list[str]:
    """The times of day in a day's file, every line having all its fields."""
    assert day_file(folder, day).exists()
    with day_file(folder, day).open(newline="") as file:
        rows = list(csv.reader(file))
    assert rows[:1] == [HEADER.split(",")]
    assert {len(row) for row in rows} == {16}
    return [row[0][11:19] for row in rows[1:]]


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "not" / "there yet"


# --- Minutes and spells ------------------------------------------------------------


def test_spells_come_back_as_saved_oldest_first(folder):
    store = Store(folder)
    store.save_spell(OUTAGE)
    store.save_spell(LIMITED)
    store.close()
    store = Store(folder)
    assert store.spells() == [LIMITED, OUTAGE]
    store.close()


def test_a_spell_saved_again_replaces_itself(folder):
    store = Store(folder)
    store.save_spell(LIMITED)
    ended = Spell(**{**vars(LIMITED), "end": at("12:07"), "running": False, "mean_loss": 20.0})
    store.save_spell(ended)
    assert store.spells() == [ended]
    store.close()


def test_the_database_can_be_read_without_this_code(folder):
    store = Store(folder)
    store.add_minute(a_minute(NOON))
    store.save_spell(LIMITED)
    store.save_spell(OUTAGE)
    assert table(folder, "select * from minutes") == [{
        "time": "2027-03-14T12:00:00Z",
        "gateway_sent": 120, "gateway_lost": 0, "gateway_ms": 0.5,
        "internet_1_sent": 120, "internet_1_lost": 12, "internet_1_ms": 6.25,
        "internet_2_sent": 120, "internet_2_lost": 12, "internet_2_ms": 7.5,
        "line_down_bytes": 50_000_000, "line_up_bytes": 6_000_000, "line_errors": 1,
        "pc_down_bytes": 40_000_000, "pc_up_bytes": 5_000_000, "pc_errors": 2,
        "down_max_mbps": 80.5, "up_max_mbps": 9.25,
    }]  # fmt: skip
    assert table(folder, "select * from spells order by start") == [
        {"kind": "limited", "start": "2027-03-14T12:00:00Z", "end": "2027-03-14T12:03:00Z", "running": 1,
         "worst_loss_percent": 40.0, "mean_loss_percent": 18.5, "down_max_mbps": 110.0, "down_mean_mbps": 63.5,
         "up_max_mbps": 11.0, "up_mean_mbps": 5.25, "pc_share_percent": 78.9, "errors": 3},
        {"kind": "outage", "start": "2027-03-14T13:00:00Z", "end": "2027-03-14T13:02:00Z", "running": 0,
         "worst_loss_percent": 100.0, "mean_loss_percent": 100.0, "down_max_mbps": None, "down_mean_mbps": None,
         "up_max_mbps": None, "up_mean_mbps": None, "pc_share_percent": None, "errors": None},
    ]  # fmt: skip
    store.close()


def test_the_running_spell_comes_back_with_its_minutes_since_its_start(folder):
    store = Store(folder)
    minutes = [a_minute(at(f"12:0{n}"), lost=n) for n in range(5)]
    store.add_minute(a_minute(at("11:59")))
    for minute in minutes:
        store.add_minute(minute)
    store.save_spell(LIMITED)
    store.close()
    store = Store(folder)
    assert store.running_spell() == (LIMITED, minutes)
    store.close()


def test_without_a_running_spell_there_is_none_to_give_back(folder):
    store = Store(folder)
    store.save_spell(OUTAGE)
    store.add_minute(a_minute(at("13:00")))
    assert (store.spells(), store.running_spell()) == ([OUTAGE], None)
    store.close()


def test_a_minute_stored_again_replaces_itself(folder):
    """The service restarted within it."""
    store = Store(folder)
    store.add_minute(a_minute(NOON, lost=12))
    store.add_minute(a_minute(NOON, lost=30))
    store.close()
    assert [(m["time"], m["internet_1_lost"]) for m in table(folder, "select * from minutes")] == [
        ("2027-03-14T12:00:00Z", 30)
    ]


# --- The day files --------------------------------------------------------------------


def test_a_day_file_has_a_header_and_a_line_per_row(folder):
    store = Store(folder)
    store.add_row(a_row(NOON))
    store.add_row(a_row(at("12:00:10"), traffic=None))
    assert times(folder, "2027-03-14") == ["12:00:00", "12:00:10"]
    with day_file(folder, "2027-03-14").open(newline="") as file:
        header, first, second = csv.reader(file)
    assert ",".join(header) == HEADER
    assert first == [
        "2027-03-14T12:00:00Z", "20", "0", "0.5", "20", "2", "6.25", "20", "20", "",
        "50000000", "6000000", "1", "40000000", "5000000", "2",
    ]  # fmt: skip
    assert second == ["2027-03-14T12:00:10Z", "20", "0", "0.5", "20", "2", "6.25", "20", "20", "", *[""] * 6]
    store.close()


def test_a_new_utc_day_starts_a_new_file(folder):
    store = Store(folder)
    for start in (datetime(2027, 3, 14, 23, 59, 50, tzinfo=UTC), datetime(2027, 3, 15, tzinfo=UTC)):
        store.add_row(a_row(start))
    assert times(folder, "2027-03-14") == ["23:59:50"]
    assert times(folder, "2027-03-15") == ["00:00:00"]
    store.close()


def test_a_restart_within_a_day_goes_on_in_its_file(folder):
    for clock in ("12:00", "12:00:10"):
        store = Store(folder)
        store.add_row(a_row(at(clock)))
        store.close()
    assert times(folder, "2027-03-14") == ["12:00:00", "12:00:10"]


@pytest.mark.parametrize(
    ("left", "expected"),
    [
        pytest.param("", ["12:00:10"], id="an empty file"),
        pytest.param("time,gateway_se", ["12:00:10"], id="half a header"),
        pytest.param(HEADER + "\n", ["12:00:10"], id="only the header"),
        pytest.param(
            f"{HEADER}\n2027-03-14T11:59:50Z,20,0,0.5,20,0,6.0,20,0,7.0,1,1,0,1,1,0\n2027-03-14T12:00:00Z,20,0,0.",
            ["11:59:50", "12:00:10"],
            id="half a line",
        ),
    ],
)
def test_a_file_the_machine_stopped_in_the_middle_of_is_whole_again_after_the_next_row(left, expected, folder):
    day_file(folder, "2027-03-14").parent.mkdir(parents=True)
    day_file(folder, "2027-03-14").write_text(left)
    store = Store(folder)
    store.add_row(a_row(at("12:00:10")))
    assert times(folder, "2027-03-14") == expected
    store.close()


def test_a_day_files_modification_time_is_its_newest_rows(folder):
    last_of_the_year = datetime(2027, 12, 31, 23, 59, 50, tzinfo=UTC)
    store = Store(folder)
    store.add_row(a_row(last_of_the_year))
    assert times(folder, "2027-12-31") == ["23:59:50"]
    assert day_file(folder, "2027-12-31").stat().st_mtime == last_of_the_year.timestamp()
    store.add_row(a_row(last_of_the_year + timedelta(seconds=10)))
    assert day_file(folder, "2027-12-31").stat().st_mtime == last_of_the_year.timestamp()
    store.close()


def test_the_archive_rule_is_put_beside_the_day_files_at_each_start(folder):
    (folder / "detail").mkdir(parents=True)
    copy = folder / "detail" / "long-term.toml"
    copy.write_text('name = "an older version"\n')
    store = Store(folder)
    store.add_row(a_row(NOON))
    store.close()

    assert times(folder, "2027-03-14") == ["12:00:00"]
    assert copy.read_text() == (files("internet_watch") / "long-term.toml").read_text()
    rule = tomllib.loads(copy.read_text())
    holds = rule.pop("holds")
    assert rule == {
        "name": "internet-watch",
        "folder": "~/internet-watch/detail",
        "pattern": "internet-*.csv",
        "days": 90,
        "new_file_days": 1,
    }
    assert "\n" not in holds
    assert [file.name for file in (folder / "detail").iterdir() if fnmatch(file.name, rule["pattern"])] == [
        "internet-2027-03-14.csv"
    ]


def test_a_detail_folder_deleted_while_the_service_runs_is_made_again_with_the_rows_since(folder):
    store = Store(folder)
    store.add_row(a_row(NOON))
    shutil.rmtree(folder / "detail")
    store.add_row(a_row(at("12:00:10")))  # finds it gone
    store.add_row(a_row(at("12:00:20")))
    assert times(folder, "2027-03-14") == ["12:00:10", "12:00:20"]
    rule = folder / "detail" / "long-term.toml"
    assert rule.read_text() == (files("internet_watch") / "long-term.toml").read_text()
    store.close()


# --- A broken database -------------------------------------------------------------------


def broken_by_text(database) -> None:
    database.write_bytes(b"this is not a database\n" * 400)


def broken_by_damage(database) -> None:
    """Its first page is as it was; the rest is overwritten."""
    whole = database.read_bytes()
    assert len(whole) > 4096
    database.write_bytes(whole[:4096] + b"\xa5" * (len(whole) - 4096))


@pytest.mark.parametrize("break_it", [broken_by_text, broken_by_damage])
def test_a_broken_database_is_put_aside_under_a_dated_name_and_a_new_one_started(break_it, folder, caplog):
    Store(folder).close()
    database = folder / "minutes.sqlite"
    assert database.exists()
    break_it(database)
    broken = database.read_bytes()

    store = Store(folder, now=lambda: datetime(2027, 3, 14, 12, 34, 56, tzinfo=UTC))
    store.add_minute(a_minute(NOON))
    store.save_spell(LIMITED)
    assert store.spells() == [LIMITED]
    assert list(stored_minutes(folder)) == ["12:00"]
    store.close()
    assert [file.name for file in folder.glob("minutes-broken-*")] == ["minutes-broken-20270314T123456Z.sqlite"]
    assert (folder / "minutes-broken-20270314T123456Z.sqlite").read_bytes() == broken
    assert [record.levelname for record in caplog.records] == ["ERROR"]

    store = Store(folder)
    assert store.spells() == [LIMITED]
    store.close()
    assert len(list(folder.glob("minutes-broken-*"))) == 1


def test_what_a_broken_database_left_beside_it_doesnt_reach_the_new_one(folder):
    folder.mkdir(parents=True)
    for name in ("minutes.sqlite", "minutes.sqlite-wal", "minutes.sqlite-shm", "minutes.sqlite-journal"):
        (folder / name).write_bytes(b"this is not a database\n" * 400)
    for _ in range(2):  # the second start finds the new database in order
        store = Store(folder, now=lambda: NOON)
        store.save_spell(LIMITED)
        assert store.spells() == [LIMITED]
        store.close()
    aside = folder / "minutes-broken-20270314T120000Z.sqlite"
    assert aside.read_bytes() == b"this is not a database\n" * 400


def test_a_database_found_broken_while_the_service_runs_is_put_aside_and_the_minutes_go_into_a_new_one(folder):
    store = Store(folder, now=lambda: NOON)
    store.save_spell(OUTAGE)
    store.add_minute(a_minute(at("11:58")))
    broken_by_text(folder / "minutes.sqlite")
    for clock in ("11:59", "12:00", "12:01"):
        store.add_minute(a_minute(at(clock)))
    store.save_spell(LIMITED)

    assert store.spells() == [LIMITED, OUTAGE]
    assert list(stored_minutes(folder)) == ["11:59", "12:00", "12:01"]
    assert read_spells(folder) == [LIMITED, OUTAGE]
    assert (folder / "minutes-broken-20270314T120000Z.sqlite").read_bytes() == b"this is not a database\n" * 400
    assert len(list(folder.glob("minutes-broken-*"))) == 1
    store.close()


def deleted(database) -> None:
    database.unlink()


@pytest.mark.parametrize("lose_it", [broken_by_text, deleted])
def test_a_new_database_started_while_the_service_runs_has_every_spell(lose_it, folder):
    """So a restart takes up the one that runs, and the spells command still has them all. The
    minutes of before aren't brought back."""
    store = Store(folder)
    store.save_spell(OUTAGE)
    store.save_spell(LIMITED)
    store.add_minute(a_minute(at("12:02")))
    lose_it(folder / "minutes.sqlite")
    for clock in ("12:03", "12:04"):  # the first finds the old one lost, the second starts a new one
        store.add_minute(a_minute(at(clock)))

    assert read_spells(folder) == [LIMITED, OUTAGE]
    assert list(stored_minutes(folder)) == ["12:03", "12:04"]
    store.close()
    store = Store(folder)
    assert store.spells() == [LIMITED, OUTAGE]
    assert store.running_spell() == (LIMITED, [a_minute(at("12:03")), a_minute(at("12:04"))])
    store.close()


@pytest.mark.parametrize("lose_it", [broken_by_text, deleted])
def test_a_new_database_has_every_spell_also_when_the_disk_was_full_as_it_was_started(lose_it, folder):
    store = Store(folder)
    store.save_spell(OUTAGE)
    store.save_spell(LIMITED)
    lose_it(folder / "minutes.sqlite")
    store.add_minute(a_minute(at("12:03")))
    with full_disk():
        store.add_minute(a_minute(at("12:04")))
    store.add_minute(a_minute(at("12:05")))

    assert read_spells(folder) == [LIMITED, OUTAGE]
    assert list(stored_minutes(folder)) == ["12:03", "12:04", "12:05"]
    store.close()


# --- A database out of reach ----------------------------------------------------------------


def test_a_database_out_of_reach_at_the_start_joins_in_once_it_is_there(folder, tmp_path):
    """The disk was mounted late. The spell that ran when the service stopped was taken up by nobody,
    so it ended at its last bad minute."""
    before = Store(folder)
    before.save_spell(LIMITED)
    before.save_spell(OUTAGE)
    before.add_minute(a_minute(NOON))
    before.close()
    folder.rename(tmp_path / "away")
    folder.write_text("a file, so no folder can be made here")

    store = Store(folder)
    new = replace(LIMITED, start=at("14:00"), end=at("14:01"))
    store.add_minute(a_minute(at("14:00")))
    store.save_spell(new)
    assert (store.running_spell()[0], store.spells()) == (new, [new])

    folder.unlink()
    (tmp_path / "away").rename(folder)
    store.add_minute(a_minute(at("14:01")))
    expected = [replace(LIMITED, running=False), OUTAGE, new]
    assert store.spells() == expected
    assert read_spells(folder) == expected
    assert list(stored_minutes(folder)) == ["12:00", "14:00", "14:01"]
    store.close()


def test_a_database_someone_else_has_locked_is_written_once_it_is_free(folder):
    store = Store(folder)
    store.save_spell(LIMITED)
    with closing(sqlite3.connect(folder / "minutes.sqlite", isolation_level=None)) as other:
        other.execute("begin exclusive")
        store.add_minute(a_minute(NOON))
        store.add_minute(a_minute(at("12:01")))  # opens it anew, to find it still locked
        other.execute("rollback")
    store.add_minute(a_minute(at("12:02")))
    assert list(stored_minutes(folder)) == ["12:00", "12:01", "12:02"]
    assert read_spells(folder) == [LIMITED]
    assert list(folder.glob("minutes-broken-*")) == []
    store.close()


# --- A full disk -----------------------------------------------------------------------------


def test_what_a_full_disk_refused_is_written_in_order_once_there_is_room(folder, caplog):
    store = Store(folder)
    store.add_row(a_row(NOON))
    store.add_minute(a_minute(at("11:59")))
    with full_disk():
        store.add_row(a_row(at("12:00:10")))
        store.add_row(a_row(at("12:00:20")))
        store.add_minute(a_minute(NOON))
        store.save_spell(Spell(**{**vars(LIMITED), "end": at("12:01")}))
        store.save_spell(LIMITED)
    store.add_row(a_row(at("12:00:30")))
    store.add_minute(a_minute(at("12:01")))

    assert times(folder, "2027-03-14") == ["12:00:00", "12:00:10", "12:00:20", "12:00:30"]
    assert list(stored_minutes(folder)) == ["11:59", "12:00", "12:01"]
    assert store.spells() == [LIMITED]
    store.close()
    levels = [record.levelname for record in caplog.records]
    assert 1 <= levels.count("ERROR") <= 2  # once for each of the file and the database at most


def test_a_row_the_disk_took_half_of_is_written_whole_once(folder):
    store = Store(folder)
    store.add_row(a_row(NOON))
    assert times(folder, "2027-03-14") == ["12:00:00"]
    with full_disk(longest_file=day_file(folder, "2027-03-14").stat().st_size + 30):
        store.add_row(a_row(at("12:00:10")))
    store.add_row(a_row(at("12:00:20")))
    assert times(folder, "2027-03-14") == ["12:00:00", "12:00:10", "12:00:20"]
    store.close()


def test_the_service_runs_and_publishes_from_a_start_on_a_full_disk_and_keeps_all_of_it(folder):
    folder.mkdir(parents=True)
    publisher = Recorder()
    with full_disk():
        store = Store(folder)
        feed = Feed(Watch(SETTINGS, store, publisher))
        feed.minutes(2, lost=(42, 42), down=40)
        assert told(publisher.latest[0]) == [("limited", "12:00", "12:02", True)]
        assert [row.start for row, _ in publisher.rows][-1] == at("12:01:50")
    feed.minute()

    assert told(store.spells()) == [("limited", "12:00", "12:02", True)]
    assert list(stored_minutes(folder)) == ["11:59", "12:00", "12:01", "12:02"]
    assert len(times(folder, "2027-03-14")) == 4 * 6
    assert (folder / "detail/long-term.toml").read_text() == (files("internet_watch") / "long-term.toml").read_text()
    store.close()


def test_a_days_worth_is_kept_while_the_disk_is_full_and_the_oldest_goes_first(folder):
    store = Store(folder)
    store.add_row(a_row(NOON - timedelta(seconds=10)))
    store.add_minute(a_minute(NOON - timedelta(minutes=1)))
    with full_disk():
        store.save_spell(LIMITED)
        for n in range(8640 + 2):
            store.add_row(a_row(NOON + timedelta(seconds=10 * n)))
        for n in range(1440 + 2):
            store.add_minute(a_minute(NOON + timedelta(minutes=n)))
    store.add_row(a_row(NOON + timedelta(seconds=10 * 8642)))
    store.add_minute(a_minute(NOON + timedelta(minutes=1442)))

    rows = [f"{day}T{time}" for day in ("2027-03-14", "2027-03-15") for time in times(folder, day)]
    assert (rows[0], rows[1], rows[-1]) == ("2027-03-14T11:59:50", "2027-03-14T12:00:30", "2027-03-15T12:00:20")
    assert len(rows) == 1 + 8640
    minutes = [row["time"] for row in table(folder, "select time from minutes order by time")]
    assert (minutes[0], minutes[1], minutes[-1]) == (
        "2027-03-14T11:59:00Z", "2027-03-14T12:03:00Z", "2027-03-15T12:02:00Z",
    )  # fmt: skip
    assert len(minutes) == 1 + 1440
    assert store.spells() == [LIMITED]
    store.close()


# --- Read by the spells command --------------------------------------------------------------


def test_the_spells_can_be_read_while_the_service_has_the_store_open(folder):
    store = Store(folder)
    store.save_spell(LIMITED)
    store.save_spell(OUTAGE)
    assert read_spells(folder) == [LIMITED, OUTAGE]
    assert read_spells(folder, since=at("12:00:01")) == [OUTAGE]
    assert read_spells(folder, since=at("13:00")) == [OUTAGE]
    assert read_spells(folder, since=at("13:00:01")) == []
    store.add_minute(a_minute(NOON))  # the reader left nothing locked
    store.close()


def test_reading_the_spells_without_a_database_says_so_and_makes_nothing(folder):
    folder.mkdir(parents=True)
    with pytest.raises(StoreError, match=r"minutes\.sqlite"):
        read_spells(folder)
    assert list(folder.iterdir()) == []


def test_reading_the_spells_of_a_broken_database_says_so_and_leaves_it(folder):
    folder.mkdir(parents=True)
    broken_by_text(folder / "minutes.sqlite")
    with pytest.raises(StoreError, match=r"minutes\.sqlite"):
        read_spells(folder)
    assert [file.name for file in folder.iterdir()] == ["minutes.sqlite"]
    assert (folder / "minutes.sqlite").read_bytes() == b"this is not a database\n" * 400
