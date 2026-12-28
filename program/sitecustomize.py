"""Python runs this before main.py, because bin/run-program.sh puts this folder on PYTHONPATH."""
import os

from stdout_per_line import StdoutPerLine
from trace_lines import TraceLines

if "INTEROP_CALLS" in os.environ:
    StdoutPerLine(os.open(os.environ["INTEROP_CALLS"], os.O_WRONLY), os.path.abspath("main.py")).start()
    TraceLines(os.open(os.environ["INTEROP_CALLS"], os.O_WRONLY), os.path.abspath("main.py")).start()
