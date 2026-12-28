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
LAUNCHED = "@launched\ttests.results_per_test\ttests.task_ids\tprograms.stdout\tprograms.executed_lines\tprograms.structured_errors\tprograms.stdout_per_line"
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

    assert without_lines(calls) == [
        LAUNCHED, "program_started\t1", "@stdout_written\t3\tStarting\\n",
        "can_move\t4", "move\t5", "can_move\t4", "turn_left\t6", "@stdout_written\t7\tFinished\\n",
    ]
    assert stdout == ""
    assert returncode == 0


def test_a_failed_call_stops_the_program():
    calls, stdout, _, returncode = run_program(["ok", "ok\ttrue", "error\thit_wall"])

    assert without_lines(calls) == [LAUNCHED, "program_started\t1", "@stdout_written\t3\tStarting\\n", "can_move\t4", "move\t5"]
    assert stdout == ""
    assert returncode == 1


def test_the_exit_code_is_the_programs():
    _, _, _, returncode = run_program([], main="from maze import *\n\nraise SystemExit(7)\n")

    assert returncode == 7


def test_a_syntax_error_is_reported_as_python_reports_it():
    calls, _, stderr, returncode = run_program([], main="from maze import *\n\nmove(\n")

    raw = '  File "main.py", line 3\\n    move(\\n        ^\\nSyntaxError: \'(\' was never closed'
    assert calls == [LAUNCHED, f"@error_raised\tsyntax\t3\tSyntaxError\t'(' was never closed\tfile\tmain.py\tstart_column\t5\traw\t{raw}"]
    assert stderr.endswith("SyntaxError: '(' was never closed\n")
    assert returncode == 1


def test_an_exception_is_sent_with_the_places_in_main_py_that_led_to_it():
    main = "from maze import *\n\ndef walk(steps):\n    move()\n    return 10 // steps\n\ndef start():\n    return walk(0)\n\nstart()\n"
    calls, _, stderr, returncode = run_program(["ok", "ok"], main=main)
    calls = without_lines(calls)

    error = calls[3].split("\t")
    assert calls[:3] == [LAUNCHED, "program_started\t1", "move\t4"]
    assert error[:7] == ["@error_raised", "runtime", "5", "ZeroDivisionError", "division by zero", "file", "main.py"]
    assert error[7:13] == ["start_column", "12", "end_line", "5", "end_column", "23"]
    assert error[13] == "raw"
    assert error[14].startswith('Traceback (most recent call last):\\n  File "main.py", line 10, in <module>')
    assert calls[4:] == ["@error_frame_added\t5\tmain.py\twalk", "@error_frame_added\t8\tmain.py\tstart",
                         "@error_frame_added\t10\tmain.py\t"]
    assert "run_program.py" not in stderr
    assert stderr.endswith("ZeroDivisionError: division by zero\n")
    assert returncode == 1


def test_an_exception_in_the_library_is_placed_on_the_line_of_main_py_that_called_it():
    calls, _, _, returncode = run_program(["ok"], main="import interop\n\ninterop.exec(1)\n")
    calls = without_lines(calls)

    error = calls[2].split("\t")
    assert error[:4] == ["@error_raised", "runtime", "3", "TypeError"]
    assert "start_column" not in error
    assert calls[3:] == ["@error_frame_added\t3\tmain.py\t"]
    assert returncode == 1


def test_a_field_with_a_tab_or_a_new_line_is_escaped():
    calls, _, _, _ = run_program([], main='raise ValueError("a\\tb\\nc\\\\d")\n')
    calls = without_lines(calls)

    assert calls[1].split("\t")[4] == "a\\tb\\nc\\\\d"


def test_a_failed_call_and_an_exit_send_no_error():
    failed, _, _, _ = run_program(["ok", "ok\ttrue", "error\thit_wall"])
    exited, _, _, _ = run_program([], main="raise SystemExit(7)\n")

    assert not [call for call in failed + exited if call.startswith("@error")]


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
    calls = [call for call in calls if not call.startswith("@error")]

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


def test_a_print_from_a_function_names_the_line_inside_the_function():
    main = "from maze import *\n\ndef walk():\n    print('walking')\n    move()\n\nwalk()\n"
    calls, _, _, _ = run_program(["ok"], main=main)

    assert without_lines(calls) == [LAUNCHED, "program_started\t1", "@stdout_written\t4\twalking\\n", "move\t5"]


def test_two_prints_on_one_line_are_sent_whole_and_in_order():
    main = "from maze import *\n\nprint('a', 1, sep='\\t'); move(); print('b', end='')\n"
    calls, _, _, _ = run_program(["ok"], main=main)

    assert without_lines(calls) == [LAUNCHED, "program_started\t1", "@stdout_written\t3\ta\\t1\\n", "move\t3", "@stdout_written\t3\tb"]


def test_a_write_to_sys_stdout_is_sent_with_its_line():
    main = "import sys\nfrom maze import *\n\nsys.stdout.write('one\\\\two')\n"
    calls, stdout, _, _ = run_program([], main=main)

    assert without_lines(calls) == [LAUNCHED, "program_started\t2", "@stdout_written\t4\tone\\\\two"]
    assert stdout == ""


def test_output_the_runner_cant_see_stays_on_the_programs_output():
    main = (
        "import os, subprocess, sys\nfrom maze import *\n\n"
        "print('to stderr', file=sys.stderr)\nsys.stdout.buffer.write(b'bytes\\n')\nsys.stdout.buffer.flush()\n"
        "os.write(1, b'fd\\n')\nsubprocess.run(['echo', 'child'])\n"
    )
    calls, stdout, stderr, _ = run_program([], main=main)

    assert without_lines(calls) == [LAUNCHED, "program_started\t2"]
    assert stdout == "bytes\nfd\nchild\n"
    assert stderr == "to stderr\n"
