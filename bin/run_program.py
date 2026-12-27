"""Run a student's main.py, and send its error to the caller as data if it fails.

The caller's calls pipe is in INTEROP_CALLS. Python still prints the error to the
error output, without this file's frames, and the program exits with code 1.
"""
import os
import sys
import traceback
import types

MAIN = "main.py"


def escape(field):
    return (str(field).replace("\\", "\\\\").replace("\t", "\\t")
            .replace("\n", "\\n").replace("\r", "\\r"))


def send(name, *fields):
    calls = os.environ.get("INTEROP_CALLS")
    if not calls:
        return
    with open(calls, "w") as pipe:
        pipe.write("\t".join(["@" + name, *map(escape, fields)]) + "\n")


def raise_error(kind, line, error, raw, **details):
    raw = raw.replace(os.getcwd() + os.sep, "")
    pairs = [field for name, value in details.items() if value for field in (name, value)]
    send("error_raised", kind, line or "", type(error).__name__,
         error.msg if isinstance(error, SyntaxError) else str(error), "file", MAIN, *pairs, "raw", raw.rstrip("\n"))


def report_syntax_error(error):
    raw = "".join(traceback.format_exception_only(error))
    spans = error.end_lineno and error.end_offset and (error.end_lineno, error.end_offset) > (error.lineno, error.offset)
    sys.stderr.write(raw)
    raise_error("syntax", error.lineno, error, raw, start_column=error.offset,
                end_line=spans and error.end_lineno, end_column=spans and error.end_offset)


# A traceback starts at this file's frame. Python prints it from the first frame in the student's file.
def student_traceback(traceback_, path):
    while traceback_ and traceback_.tb_frame.f_code.co_filename != path:
        traceback_ = traceback_.tb_next
    return traceback_


def report_runtime_error(error, path):
    tb = student_traceback(error.__traceback__, path)
    raw = "".join(traceback.format_exception(type(error), error, tb))
    sys.stderr.write(raw)

    frames = traceback.extract_tb(tb)
    stack = [frame for frame in reversed(frames) if frame.filename == path]
    innermost = frames[-1] if frames else None
    details = {}
    if innermost and innermost.filename == path and innermost.colno is not None:
        details = {"start_column": innermost.colno + 1, "end_line": innermost.end_lineno,
                   "end_column": innermost.end_colno + 1}
    raise_error("runtime", stack[0].lineno if stack else None, error, raw, **details)
    for frame in stack:
        send("error_frame_added", frame.lineno, MAIN, "" if frame.name == "<module>" else frame.name)


def main():
    path = os.path.abspath(MAIN)
    sys.argv = [MAIN]
    sys.path[0] = os.path.dirname(path)
    with open(path, "rb") as file:
        source = file.read()

    try:
        code = compile(source, path, "exec")
    except SyntaxError as error:
        report_syntax_error(error)
        sys.exit(1)

    module = types.ModuleType("__main__")
    module.__file__ = path
    sys.modules["__main__"] = module
    try:
        exec(code, module.__dict__)
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as error:
        report_runtime_error(error, path)
        sys.exit(1)


main()
