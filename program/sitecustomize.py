"""Python runs this before main.py, because bin/run-program.sh puts this folder on PYTHONPATH."""
import os

from trace_lines import TraceLines

TraceLines(os.open(os.environ["INTEROP_CALLS"], os.O_WRONLY), os.path.abspath("main.py")).start()
