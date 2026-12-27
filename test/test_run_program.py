"""Checks that bin/run-program.sh runs a program that talks to a caller over two named pipes."""
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = Path(__file__).with_name("program-maze")
LAUNCHED = "@launched\ttests.results_per_test\ttests.task_ids\tprograms.stdout\tprograms.executed_lines"
TRACE_EVENTS = ("@line_started\t", "@variable_changed\t", "@lines_stopped\t")


def run_program(replies, main=None):
    """Stand in for the caller: answer each call with the next reply, and return what happened."""
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        solution = directory / "solution"
        shutil.copytree(PROGRAM, solution)
        if main is not None:
            (solution / "main.py").write_text(main)

        calls_path, replies_path = directory / "calls", directory / "replies"
        os.mkfifo(calls_path)
        os.mkfifo(replies_path)
        env = dict(os.environ, INTEROP_CALLS=str(calls_path), INTEROP_REPLIES=str(replies_path),
                   PYTHONDONTWRITEBYTECODE="1")
        process = subprocess.Popen(
            ["sh", str(ROOT / "bin/run-program.sh"), str(solution)],
            env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

        # Opening the pipes this way never waits for the program to open its ends.
        calls_pipe = os.open(calls_path, os.O_RDONLY | os.O_NONBLOCK)
        replies_pipe = os.open(replies_path, os.O_RDWR)
        calls, unread, replies = [], b"", iter(replies)
        while True:
            finished = process.poll() is not None
            select.select([calls_pipe], [], [], 0.05)
            try:
                chunk = os.read(calls_pipe, 4096)
            except BlockingIOError:
                chunk = b""
            *lines, unread = (unread + chunk).split(b"\n")
            for line in lines:
                calls.append(line.decode())
                if not line.startswith(b"@"):
                    os.write(replies_pipe, (next(replies, "ok") + "\n").encode())
            if finished and not chunk:
                break
            if not chunk:
                time.sleep(0.01)
        os.close(calls_pipe)
        os.close(replies_pipe)

        stdout, stderr = process.communicate(timeout=10)
        return calls, stdout, stderr, process.returncode


def without_lines(calls):
    return [call for call in calls if not call.startswith(TRACE_EVENTS)]


def test_calls_arrive_with_their_lines_and_replies_reach_the_program():
    calls, stdout, _, returncode = run_program(["ok", "ok\ttrue", "ok", "ok\tfalse", "ok"])

    assert without_lines(calls) == [LAUNCHED, "program_started\t1", "can_move\t4", "move\t5", "can_move\t4", "turn_left\t6"]
    assert stdout == "Starting\nFinished\n"
    assert returncode == 0


def test_a_failed_call_stops_the_program():
    calls, stdout, _, returncode = run_program(["ok", "ok\ttrue", "error\thit_wall"])

    assert without_lines(calls) == [LAUNCHED, "program_started\t1", "can_move\t4", "move\t5"]
    assert stdout == "Starting\n"
    assert returncode == 1


def test_the_exit_code_is_the_programs():
    _, _, _, returncode = run_program([], main="from maze import *\n\nraise SystemExit(7)\n")

    assert returncode == 7


def test_a_syntax_error_is_reported_as_python_reports_it():
    calls, _, stderr, returncode = run_program([], main="from maze import *\n\nmove(\n")

    assert calls == [LAUNCHED]
    assert "SyntaxError" in stderr
    assert returncode == 1


def test_each_line_is_sent_before_it_runs_with_the_variables_it_changed():
    main = """from maze import *

def walk(steps):
    for step in range(steps):
        move()
    walked = steps * 2

def next_count(n):
    return n + 1

total = next_count(2)
walk(total)
turn_left()
"""
    calls, _, _, returncode = run_program([], main=main)

    assert calls == [
        LAUNCHED,
        "@line_started\t1", "program_started\t1",
        "@line_started\t3", "@line_started\t8", "@line_started\t11",
        "@variable_changed\t8\tn\t2", "@line_started\t9",
        "@variable_changed\t11\ttotal\t3", "@line_started\t12",
        "@variable_changed\t3\tsteps\t3",
        "@line_started\t4", "@variable_changed\t4\tstep\t0", "@line_started\t5", "move\t5",
        "@line_started\t4", "@variable_changed\t4\tstep\t1", "@line_started\t5", "move\t5",
        "@line_started\t4", "@variable_changed\t4\tstep\t2", "@line_started\t5", "move\t5",
        "@line_started\t4", "@line_started\t6", "@variable_changed\t6\twalked\t6",
        "@line_started\t13", "turn_left\t13",
    ]
    assert returncode == 0


def test_the_last_lines_changes_are_sent_when_the_program_ends():
    calls, _, _, _ = run_program([], main="from maze import *\n\nname = 'a\\tb'\n")

    assert calls[-1] == "@variable_changed\t3\tname\t'a\\\\tb'"


def test_the_last_lines_changes_are_not_sent_after_an_error():
    calls, _, _, returncode = run_program([], main="from maze import *\n\nx = 1\nx = 1 / 0\n")

    assert calls[-2:] == ["@variable_changed\t3\tx\t1", "@line_started\t4"]
    assert returncode == 1


def test_a_generator_expression_runs_as_part_of_its_line():
    calls, _, _, _ = run_program([], main="from maze import *\n\nsquares = list(n * n for n in range(2))\n")

    assert calls[3:] == [
        "@line_started\t3", "@variable_changed\t3\tn\t0", "@variable_changed\t3\tn\t1",
        "@variable_changed\t3\tsquares\t[0, 1]",
    ]


def test_lines_stop_being_sent_after_ten_thousand():
    calls, _, _, returncode = run_program([], main="from maze import *\n\nfor i in range(20000):\n    pass\nturn_left()\n")

    assert len([call for call in calls if call.startswith("@line_started")]) == 10_000
    assert calls[-2:] == ["@lines_stopped\t4", "turn_left\t5"]
    assert returncode == 0
