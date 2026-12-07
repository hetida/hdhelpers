.. _migration:

Migration guide
===============

This page describes the steps needed to migrate across breaking changes. Each breaking
change in the `changelog`_ links to its section here.

.. _changelog: https://github.com/hetida/hdhelpers/blob/develop/CHANGELOG.md


.. _migration-0.1.0:

0.1.0
-----

.. _migration-0.1.0-conventions:

Only current metadata conventions, no glom specs
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Up to 0.0.9, the getters also read older metadata layouts and accepted arbitrary glom specs
(e.g. ``Coalesce(...)``) as field arguments. Since 0.1.0, only metadata following the current
`hetida designer metadata conventions`_ is read, and fields are plain field names or dotted
paths. Invalid metadata is ignored and getters return their documented defaults.

Steps:

* Replace glom specs by field names or dotted paths, e.g. ``"sensor.model"``. Fallbacks like
  ``Coalesce("display_name", "name")`` are built into the dedicated getters, e.g.
  :func:`hdhelpers.metadata.get_display_names`.
* Remove ``glom`` imports used for hdhelpers calls.
* Make sure the producers of your data attach metadata following the current conventions.
  :func:`hdhelpers.metadata.read_metadata` with ``required=True`` raises a
  :class:`hdhelpers.metadata.MetadataConventionError` listing the issues of invalid metadata.

.. _hetida designer metadata conventions: https://hetida.github.io/hetida-designer/user_guide/attached_metadata/


.. _migration-0.1.0-plotly:

Plotly is optional
~~~~~~~~~~~~~~~~~~

Plotly is no longer installed with hdhelpers. Without it, the core metadata and time zone
functionality works, but the plotting helpers raise an ``ImportError``.

Steps:

* Install the extra if you use the plotting helpers::

    pip install "hdhelpers[plotting]"
