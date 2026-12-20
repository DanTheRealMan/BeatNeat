"""Migration 0182 must consult the very same installer and its sandbox."""

import sys

from beatneat.installer import system as system

sys.modules[__name__ + ".system"] = system
