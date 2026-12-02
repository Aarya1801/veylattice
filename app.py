"""Streamlit entry point for Veylattice (``streamlit run app.py``).

The user interface is implemented in :mod:`veylattice.ui` (Phase 5). This module
is the documented entry point; it delegates all rendering to the UI package,
which talks only to :class:`~veylattice.service.InvestigationService`.
"""

from __future__ import annotations

from veylattice.ui import main

# ``streamlit run app.py`` (and ``AppTest.from_file("app.py")``) execute this file
# as a script, so the UI is rendered by a single top-level call.
main()
