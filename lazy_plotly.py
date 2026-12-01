"""Memory savers for chart commands.

Plotly is only imported the first time a chart is drawn, instead of at startup.
After each chart is saved, kaleido's background Chromium process is shut down,
so it doesn't sit in RAM between charts (it restarts on its own next time).
"""
import importlib


class _LazyModule:
    def __init__(self, name):
        self._name = name
        self._mod = None

    def __getattr__(self, attr):
        if self._mod is None:
            self._mod = importlib.import_module(self._name)
        return getattr(self._mod, attr)


px = _LazyModule('plotly.express')
go = _LazyModule('plotly.graph_objects')


def write_png(fig, path, **kwargs):
    """fig.write_image(...), then stop the kaleido renderer to free its memory."""
    try:
        fig.write_image(path, **kwargs)
    finally:
        try:
            import plotly.io as pio
            scope = getattr(getattr(pio, 'kaleido', None), 'scope', None)
            shutdown = getattr(scope, '_shutdown_kaleido', None)
            if shutdown:
                shutdown()
        except Exception:
            pass
