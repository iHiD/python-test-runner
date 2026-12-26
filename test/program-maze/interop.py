import os
import sys

_calls = open(os.environ["INTEROP_CALLS"], "w")
_replies = open(os.environ["INTEROP_REPLIES"], "r")


def _text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def exec(name, *args):
    frame = sys._getframe(1)
    while frame is not None and os.path.basename(frame.f_code.co_filename) != "main.py":
        frame = frame.f_back
    line = frame.f_lineno if frame else 0
    _calls.write("\t".join([name, str(line), *map(_text, args)]) + "\n")
    _calls.flush()

    status, _, value = _replies.readline().rstrip("\n").partition("\t")
    if status == "done":
        sys.exit(0)
    if status != "ok":
        sys.exit(1)
    return value


exec("program_started")
