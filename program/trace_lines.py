"""Sends each line of main.py that runs, and the variables each line changes, to the caller."""
import inspect
import os
import sys
import types

LINE_LIMIT = 10_000
VALUE_LIMIT = 100

ESCAPES = str.maketrans({"\\": "\\\\", "\t": "\\t", "\n": "\\n", "\r": "\\r"})

# Imported modules and defined functions and classes sit in the module's
# variables too, but they aren't values the student set.
HIDDEN_TYPES = (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, type)

GENERATOR_FLAGS = inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR


class Scope:
    """One run of a function, or of the module. It remembers the line it is on
    and its variables as they were when it last looked, so the next look can
    tell what that line changed."""

    def __init__(self, line, variables):
        self.line = line
        self.variables = variables
        self.raising = None


class TraceLines:
    def __init__(self, calls, path):
        self.calls = calls
        self.path = path
        self.lines = 0
        self.stopped = False
        # A generator's frame starts again at each value it yields, and keeps its scope.
        self.generators = {}

    def start(self):
        sys.settrace(self.enter)

    def record(self, name, *fields):
        line = "\t".join(["@" + name, *(str(field).translate(ESCAPES) for field in fields)])
        os.write(self.calls, (line + "\n").encode("utf-8", "replace"))

    def enter(self, frame, event, arg):
        if self.stopped or frame.f_code.co_filename != self.path:
            return None

        scope = self.generators.get(frame) or self.enter_scope(frame)

        def trace(frame, event, arg):
            if self.stopped:
                return None
            if event == "line":
                self.start_line(scope, frame)
            elif event == "exception":
                scope.raising = arg[1]
            elif event == "return":
                self.leave(scope, frame)
            return trace

        return trace

    def enter_scope(self, frame):
        # A lambda or a generator expression written on the line that calls it
        # runs as part of that line.
        caller_line = frame.f_back.f_lineno if frame.f_back else None
        scope = Scope(caller_line if caller_line == frame.f_lineno else None, {})
        if frame.f_code.co_name != "<module>":
            for name, value in self.variables_in(frame).items():
                self.record("variable_changed", frame.f_lineno, name, value)
                scope.variables[name] = value
        if frame.f_code.co_flags & GENERATOR_FLAGS:
            self.generators[frame] = scope
        return scope

    def start_line(self, scope, frame):
        scope.raising = None
        self.record_changes(scope, frame)

        self.lines += 1
        if self.lines > LINE_LIMIT:
            return self.stop(frame.f_lineno)

        if scope.line != frame.f_lineno:
            self.record("line_started", frame.f_lineno)
        scope.line = frame.f_lineno

    # The last line of a function has no line after it, so its changes are
    # sent as it returns. The module's last line is sent only when the
    # program ends without an error.
    def leave(self, scope, frame):
        if frame.f_code.co_name == "<module>" and not self.finished_cleanly(scope.raising):
            return
        self.record_changes(scope, frame)

    def finished_cleanly(self, error):
        return error is None or (isinstance(error, SystemExit) and error.code in (None, 0))

    def record_changes(self, scope, frame):
        variables = self.variables_in(frame)
        for name, value in variables.items():
            if scope.variables.get(name) != value:
                self.record("variable_changed", scope.line, name, value)
        scope.variables.update(variables)

    def stop(self, line):
        self.stopped = True
        sys.settrace(None)
        self.record("lines_stopped", line)

    def variables_in(self, frame):
        variables = {}
        for name, value in frame.f_locals.items():
            if name.startswith("__") or name.startswith(".") or isinstance(value, HIDDEN_TYPES):
                continue
            try:
                variables[name] = repr(value)[:VALUE_LIMIT]
            except Exception:
                variables[name] = "?"
        return variables
