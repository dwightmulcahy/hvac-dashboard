"""Info-screen plugins for the kiosk. One folder per plugin — see docs/PLUGINS.md."""


class PluginError(Exception):
    """Raise from fetch() with a message that is safe to show on the kiosk (no keys, no URLs)."""
