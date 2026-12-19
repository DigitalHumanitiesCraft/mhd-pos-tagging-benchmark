"""Commands to try models on the researcher's own data (`try`, `try --gold`).

The commands of this module are added to the main program by
cli.register_groups. Heavy imports (model adapters, pandas-like tables, the
corpus) belong inside each command, so `mhd-bench --help` stays fast.
"""

from __future__ import annotations

import click


@click.group()
def group() -> None:
    """Holder of the commands of this module. It is never run itself."""
