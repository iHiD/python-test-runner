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
LAUNCHED = "@launched\ttests.results_per_test\ttests.task_ids\tprograms.stdout\tprograms.structured_errors"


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

    assert calls == [LAUNCHED, "program_started\t1", "can_move\t4", "move\t5", "can_move\t4", "turn_left\t6"]
    assert stdout == "Starting\nFinished\n"
    assert returncode == 0


def test_a_failed_call_stops_the_program():
    calls, stdout, _, returncode = run_program(["ok", "ok\ttrue", "error\thit_wall"])

    assert calls == [LAUNCHED, "program_started\t1", "can_move\t4", "move\t5"]
    assert stdout == "Starting\n"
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

    error = calls[2].split("\t")
    assert error[:4] == ["@error_raised", "runtime", "3", "TypeError"]
    assert "start_column" not in error
    assert calls[3:] == ["@error_frame_added\t3\tmain.py\t"]
    assert returncode == 1


def test_a_field_with_a_tab_or_a_new_line_is_escaped():
    calls, _, _, _ = run_program([], main='raise ValueError("a\\tb\\nc\\\\d")\n')

    assert calls[1].split("\t")[4] == "a\\tb\\nc\\\\d"


def test_a_failed_call_and_an_exit_send_no_error():
    failed, _, _, _ = run_program(["ok", "ok\ttrue", "error\thit_wall"])
    exited, _, _, _ = run_program([], main="raise SystemExit(7)\n")

    assert not [call for call in failed + exited if call.startswith("@error")]
