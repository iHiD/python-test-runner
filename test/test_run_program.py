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
LAUNCHED = "@launched\ttests.results_per_test\ttests.task_ids\tprograms.stdout\tprograms.stdout_per_line"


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


def test_calls_arrive_with_their_lines_and_replies_reach_the_program():
    calls, stdout, _, returncode = run_program(["ok", "ok\ttrue", "ok", "ok\tfalse", "ok"])

    assert calls == [
        LAUNCHED, "program_started\t1", "@stdout_written\t3\tStarting\\n",
        "can_move\t4", "move\t5", "can_move\t4", "turn_left\t6", "@stdout_written\t7\tFinished\\n",
    ]
    assert stdout == ""
    assert returncode == 0


def test_a_failed_call_stops_the_program():
    calls, stdout, _, returncode = run_program(["ok", "ok\ttrue", "error\thit_wall"])

    assert calls == [LAUNCHED, "program_started\t1", "@stdout_written\t3\tStarting\\n", "can_move\t4", "move\t5"]
    assert stdout == ""
    assert returncode == 1


def test_the_exit_code_is_the_programs():
    _, _, _, returncode = run_program([], main="from maze import *\n\nraise SystemExit(7)\n")

    assert returncode == 7


def test_a_syntax_error_is_reported_as_python_reports_it():
    calls, _, stderr, returncode = run_program([], main="from maze import *\n\nmove(\n")

    assert calls == [LAUNCHED]
    assert "SyntaxError" in stderr
    assert returncode == 1


def test_a_print_from_a_function_names_the_line_inside_the_function():
    main = "from maze import *\n\ndef walk():\n    print('walking')\n    move()\n\nwalk()\n"
    calls, _, _, _ = run_program(["ok"], main=main)

    assert calls == [LAUNCHED, "program_started\t1", "@stdout_written\t4\twalking\\n", "move\t5"]


def test_two_prints_on_one_line_are_sent_whole_and_in_order():
    main = "from maze import *\n\nprint('a', 1, sep='\\t'); move(); print('b', end='')\n"
    calls, _, _, _ = run_program(["ok"], main=main)

    assert calls == [LAUNCHED, "program_started\t1", "@stdout_written\t3\ta\\t1\\n", "move\t3", "@stdout_written\t3\tb"]


def test_a_write_to_sys_stdout_is_sent_with_its_line():
    main = "import sys\nfrom maze import *\n\nsys.stdout.write('one\\\\two')\n"
    calls, stdout, _, _ = run_program([], main=main)

    assert calls == [LAUNCHED, "program_started\t2", "@stdout_written\t4\tone\\\\two"]
    assert stdout == ""


def test_output_the_runner_cant_see_stays_on_the_programs_output():
    main = (
        "import os, subprocess, sys\nfrom maze import *\n\n"
        "print('to stderr', file=sys.stderr)\nsys.stdout.buffer.write(b'bytes\\n')\nsys.stdout.buffer.flush()\n"
        "os.write(1, b'fd\\n')\nsubprocess.run(['echo', 'child'])\n"
    )
    calls, stdout, stderr, _ = run_program([], main=main)

    assert calls == [LAUNCHED, "program_started\t2"]
    assert stdout == "bytes\nfd\nchild\n"
    assert stderr == "to stderr\n"

