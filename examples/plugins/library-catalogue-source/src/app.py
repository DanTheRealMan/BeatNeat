"""The component's entry point: the world's ``handle`` forwards to the plugin, which asks the app
through the world's ``host``. componentize-py builds this module (``app``)."""

import wit_world
from library_catalogue_source import PLUGIN

PLUGIN.bind(wit_world.host)


class WitWorld(wit_world.WitWorld):
    def handle(self, frame: str) -> str:
        return PLUGIN.handle(frame)
