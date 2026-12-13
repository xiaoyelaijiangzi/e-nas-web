"""Console-free NAS startup with persistent output and error logs."""

from datetime import datetime
import os
from pathlib import Path
import runpy
import sys
import traceback


def main():
    work = Path(__file__).resolve().parent
    server = work / "nas_web_v2.py"
    os.chdir(work)
    if str(work) not in sys.path:
        sys.path.insert(0, str(work))
    previous_stdout, previous_stderr = sys.stdout, sys.stderr
    with (work / "nas-server.log").open("a", encoding="utf-8", errors="backslashreplace", buffering=1) as output, (
        work / "nas-server-error.log"
    ).open("a", encoding="utf-8", errors="backslashreplace", buffering=1) as errors:
        # pythonw has no console, so its default stdout/stderr can be None.
        # Install real streams before loading the unchanged web application.
        sys.stdout, sys.stderr = output, errors
        try:
            print(f"{datetime.now().astimezone().isoformat()} [START] NAS background pid={os.getpid()}")
            if not server.is_file():
                raise FileNotFoundError("NAS web application is missing.")
            arguments = sys.argv[1:]
            if arguments == ["--check"]:
                print("[CHECK] Console-free startup, log streams and application path are ready; web server was not started.")
                return 0
            if arguments:
                raise ValueError("Unexpected NAS startup arguments.")
            runpy.run_path(str(server), run_name="__main__")
            return 0
        except SystemExit as error:
            if error.code is None:
                return 0
            if isinstance(error.code, int):
                return error.code
            print(str(error.code), file=errors)
            return 1
        except BaseException:
            traceback.print_exc(file=errors)
            return 1
        finally:
            output.flush()
            errors.flush()
            sys.stdout, sys.stderr = previous_stdout, previous_stderr


if __name__ == "__main__":
    raise SystemExit(main())
