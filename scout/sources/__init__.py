"""Source plugins: one module per page format.

The core asks `pick` for the plugin of a page and gets a `Draft` back from its `read`. To add a
format, write its module and add it to `PLUGINS`; nothing else in scout names a site.
"""

from scout.sources import ats, company_site, greenhouse, indeed, solactive, standard, workday
from scout.sources.base import Draft, Plugin, SourceError, host_of

__all__ = ["DEFAULT", "PLUGINS", "Draft", "Plugin", "SourceError", "name", "pick"]

# The first plugin that handles the host reads the page. `company_site` is last because its hosts
# come from a list the user edits: a format with its own plugin wins over an entry there.
PLUGINS: tuple[Plugin, ...] = (indeed, greenhouse, workday, solactive, ats, company_site)
DEFAULT: Plugin = standard


def pick(url: str) -> Plugin:
    host = host_of(url)
    return next((plugin for plugin in PLUGINS if plugin.handles(host)), DEFAULT)


def name(plugin: Plugin) -> str:
    """`scout.sources.indeed` -> `indeed`, for reasons and logs."""
    return plugin.__name__.rpartition(".")[2]
