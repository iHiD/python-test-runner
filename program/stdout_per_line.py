"""Sends each print of the program to the caller, with the line of main.py that printed it."""
import builtins
import io
import os
import sys

ESCAPES = str.maketrans({"\\": "\\\\", "\t": "\\t", "\n": "\\n", "\r": "\\r"})


class Stdout(io.TextIOBase):
    """Stands in for sys.stdout. Each write is sent to the caller as one event,
    and the text no longer goes to the program's output. A write to the real
    output's buffer or file descriptor, and a subprocess's output, still do."""

    def __init__(self, real, send):
        self.real = real
        self.send = send

    def write(self, text):
        if not isinstance(text, str):
            raise TypeError(f"write() argument must be str, not {type(text).__name__}")
        if text:
            self.send(text)
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        pass

    def writable(self):
        return True

    def isatty(self):
        return False

    def fileno(self):
        return self.real.fileno()

    @property
    def encoding(self):
        return self.real.encoding

    @property
    def errors(self):
        return self.real.errors

    @property
    def buffer(self):
        return self.real.buffer


class StdoutPerLine:
    def __init__(self, calls, path):
        self.calls = calls
        self.path = path

    def start(self):
        self.stdout = Stdout(sys.stdout, self.record)
        sys.stdout = self.stdout
        print_ = builtins.print

        # print writes its arguments, the separators and the end one at a
        # time, so it is run into a buffer first and its text is sent whole.
        def print_whole(*args, sep=" ", end="\n", file=None, flush=False):
            if file is None:
                file = sys.stdout
            if file is not self.stdout:
                return print_(*args, sep=sep, end=end, file=file, flush=flush)
            text = io.StringIO()
            print_(*args, sep=sep, end=end, file=text)
            self.stdout.write(text.getvalue())

        builtins.print = print_whole

    def line(self):
        frame = sys._getframe(2)
        while frame is not None and frame.f_code.co_filename != self.path:
            frame = frame.f_back
        return frame.f_lineno if frame is not None else ""

    def record(self, text):
        fields = ["@stdout_written", str(self.line()), text.translate(ESCAPES)]
        data = ("\t".join(fields) + "\n").encode("utf-8", "replace")
        while data:
            data = data[os.write(self.calls, data):]
