"""The spells command, and what run says when it can't start."""

from __future__ import annotations

import csv
import io
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import EXAMPLE

from internet_watch.__main__ import main
from internet_watch.model import Spell
from internet_watch.store import Store

HEADER = [
    "Kind", "Start", "End", "Minutes", "Worst loss %", "Mean loss %",
    "Down max", "Down mean", "Up max", "Up mean", "PC share %", "Errors",
]  # fmt: skip
CSV_HEADER = (
    "kind,start,end,minutes,worst_loss_percent,mean_loss_percent,"
    "down_max_mbps,down_mean_mbps,up_max_mbps,up_mean_mbps,pc_share_percent,errors"
)


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def limited(start: str, end: str, running: bool = False) -> Spell:
    return Spell("limited", utc(start), utc(end), running, 40.04, 18.46, 110.0, 63.5, 11.0, 5.26, 78.9, 3)


def outage(start: str, end: str) -> Spell:
    return Spell("outage", utc(start), utc(end), False, 100.0, 100.0, None, None, None, None, None, None)


@pytest.fixture
def config(tmp_path):
    """The example's settings with their own data folder; the password files aren't there."""
    path = tmp_path / "config.toml"
    path.write_text(EXAMPLE.read_text().replace('"/data"', f'"{tmp_path}/data"'))
    return path


@pytest.fixture
def keep(tmp_path):
    def kept(*spells: Spell) -> None:
        store = Store(tmp_path / "data")
        for spell in spells:
            store.save_spell(spell)
        store.close()

    return kept


def cells(printed: str) -> list[list[str]]:
    return [re.split(r" {2,}", line.strip()) for line in printed.splitlines()]


def starts(printed: str) -> list[str]:
    return [line[1] for line in cells(printed)[1:]]


def test_spells_prints_a_table_oldest_first_in_swedish_time(config, keep, capsys):
    keep(
        limited("2027-07-14T22:10", "2027-07-14T22:12", running=True),
        outage("2027-01-14T11:00", "2027-01-14T11:05"),
    )
    assert main(["spells", str(config)]) == 0
    assert cells(capsys.readouterr().out) == [
        HEADER,
        ["outage", "2027-01-14 12:00 CET", "2027-01-14 12:05 CET", "5", "100.0", "100.0", *["-"] * 6],
        ["limited", "2027-07-15 00:10 CEST", "ongoing", "2", "40.0", "18.5", "110.0", "63.5", "11.0", "5.3", "78.9", "3"],
    ]  # fmt: skip


def test_spells_over_the_clock_changes_show_both_times_and_the_minutes_that_passed(config, keep, capsys):
    keep(
        limited("2027-03-28T00:58", "2027-03-28T01:03"),  # 02:00 becomes 03:00
        limited("2027-10-31T00:30", "2027-10-31T01:30"),  # 03:00 becomes 02:00
    )
    assert main(["spells", str(config)]) == 0
    assert [line[1:4] for line in cells(capsys.readouterr().out)[1:]] == [
        ["2027-03-28 01:58 CET", "2027-03-28 03:03 CEST", "5"],
        ["2027-10-31 02:30 CEST", "2027-10-31 02:30 CET", "60"],
    ]
    assert main(["spells", str(config), "--csv"]) == 0
    assert [line[1:4] for line in csv.reader(io.StringIO(capsys.readouterr().out))][1:] == [
        ["2027-03-28T01:58:00+01:00", "2027-03-28T03:03:00+02:00", "5"],
        ["2027-10-31T02:30:00+02:00", "2027-10-31T02:30:00+01:00", "60"],
    ]


def test_spells_as_csv(config, keep, capsys):
    keep(
        outage("2027-01-14T11:00", "2027-01-14T11:05"),
        limited("2027-07-14T22:10", "2027-07-14T22:12", running=True),
    )
    assert main(["spells", str(config), "--csv"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        CSV_HEADER,
        "outage,2027-01-14T12:00:00+01:00,2027-01-14T12:05:00+01:00,5,100.0,100.0,,,,,,",
        "limited,2027-07-15T00:10:00+02:00,,2,40.0,18.5,110.0,63.5,11.0,5.3,78.9,3",
    ]


def test_since_is_a_day_in_swedish_time(config, keep, capsys):
    keep(
        limited("2027-07-14T21:59", "2027-07-14T22:30"),  # 23:59 the day before, into the day
        limited("2027-07-14T22:00", "2027-07-14T22:01"),  # midnight
        limited("2027-12-01T23:30", "2027-12-01T23:31"),
    )
    assert main(["spells", str(config), "--since", "2027-07-15"]) == 0
    assert starts(capsys.readouterr().out) == ["2027-07-15 00:00 CEST", "2027-12-02 00:30 CET"]
    assert main(["spells", str(config), "--since", "2027-12-02", "--csv"]) == 0
    assert [line.split(",")[1] for line in capsys.readouterr().out.splitlines()[1:]] == ["2027-12-02T00:30:00+01:00"]


def test_without_spells_it_says_so(config, keep, capsys):
    keep()
    assert main(["spells", str(config)]) == 0
    assert capsys.readouterr().out == "No spells.\n"
    assert main(["spells", str(config), "--csv"]) == 0
    assert capsys.readouterr().out.splitlines() == [CSV_HEADER]


def test_without_a_database_spells_fails_and_makes_none(config, tmp_path, capsys):
    assert main(["spells", str(config)]) == 1
    said = capsys.readouterr()
    assert said.out == ""
    assert "minutes.sqlite" in said.err
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("command", ["run", "spells"])
def test_settings_that_cant_be_used_end_it_with_a_line_that_says_why(command, config, capsys):
    config.write_text(config.read_text().replace('time_zone = "Europe/Stockholm"', 'time_zone = "Nowhere"'))
    assert main([command, str(config)]) == 2
    said = capsys.readouterr().err.strip()
    assert "time_zone" in said
    assert "\n" not in said


def test_run_without_the_password_files_ends_with_a_line_that_names_one(config, capsys):
    assert main(["run", str(config)]) == 2
    said = capsys.readouterr().err.strip()
    assert "password" in said
    assert "\n" not in said


@pytest.mark.parametrize(
    "line",
    [[], ["spells"], ["run"], ["measure", "config.toml"], ["spells", "config.toml", "--since", "yesterday"]],
    ids=["nothing", "no settings for spells", "no settings for run", "another command", "a day that isn't one"],
)
def test_a_wrong_command_line_ends_with_2_and_the_usage(line, capsys):
    with pytest.raises(SystemExit) as ended:
        main(line)
    assert ended.value.code == 2
    assert "usage" in capsys.readouterr().err


# --- The script on the host --------------------------------------------------------------


@pytest.fixture
def script(tmp_path):
    """Runs the script with a docker that prints what it was asked, an argument per line, and
    ends with 3."""
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 3\n')
    docker.chmod(0o755)

    def run(*arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [Path(__file__).parent.parent / "internet-watch", *arguments],
            env={**os.environ, "PATH": f"{docker.parent}:{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            check=False,
        )

    return run


def test_the_script_runs_spells_in_the_container_with_the_arguments_as_they_are(script):
    ran = script("spells", "--csv", "--since", "a day")
    assert ran.stdout.splitlines() == [
        "exec", "internet-watch", "internet-watch", "spells", "/config/config.toml", "--csv", "--since", "a day",
    ]  # fmt: skip
    assert ran.returncode == 3  # docker's own


@pytest.mark.parametrize("arguments", [[], ["run"], ["--csv"]], ids=["nothing", "run", "an option first"])
def test_the_script_gives_its_usage_for_anything_else(arguments, script):
    ran = script(*arguments)
    assert (ran.returncode, ran.stdout) == (2, "")
    assert ran.stderr.startswith("usage: internet-watch spells")
