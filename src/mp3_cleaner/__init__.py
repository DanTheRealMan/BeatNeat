"""Compatibility imports for shipped migrations and installer recovery.

Do not extend __path__ into beatneat. Loading application modules twice would
create a second ORM registry, settings cache and writer lock.
"""

from beatneat import __version__ as __version__
