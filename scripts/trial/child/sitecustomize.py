"""Python runs this before anything else of a trial process: the walls go up first.

``child`` is the first folder of ``PYTHONPATH`` in every trial process (``isolation.
trial_environment``), so the window, its worker processes and the made-up servers all pass here.
Outside the trial (without ``BEATNEAT_TRIAL_DATA``) this file does nothing.
"""

import os
import sys

if os.environ.get("BEATNEAT_TRIAL_DATA"):
    try:
        from scripts.trial import isolation, mood_stand_in

        isolation.enter()
        mood_stand_in.watch_for_imports()
    except BaseException as problem:
        # Python would go on after an error in this file. The trial must not.
        try:
            print(f"The trial's walls are not up: {problem!r}", file=sys.stderr, flush=True)
        finally:
            os._exit(70)
