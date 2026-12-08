.. _migration:

Migration guide
===============

This page describes the steps needed to migrate across breaking changes. Each breaking
change in the `changelog`_ links to its section here.

.. _changelog: https://github.com/hetida/hdhelpers/blob/develop/CHANGELOG.md


.. _migration-unreleased:

Unreleased
----------

.. _migration-unreleased-inherited:

Inherited properties only on request, and with precedence
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Up to 0.1.0, ``get_metric_info``, ``get_singlets_metric_info``, ``get_series_info``,
``get_singlets_info`` and the model methods ``metric_info`` and ``metric_infos`` used the
properties a metric inherits as last resort by default. A property whose label coincided with a
metadata field, e.g. ``"name"`` or ``"unit"``, was silently shadowed by that field.

Now:

* These functions no longer use inherited properties by default (``include_inherited=False``).
  Calls reading a property this way, e.g. ``get_series_info(series, "Sohlhöhe")``, return None.
* With ``include_inherited=True``, in all getters an inherited property takes precedence over the
  metadata field of the same name. If both differ, an ``InheritedPropertyCollisionWarning`` is
  issued. Previously, the metadata field won.
* With ``include_inherited=True``, the label of an inherited property is no longer split at dots:
  ``"a.b"`` is the property labelled ``"a.b"``, not the field ``"b"`` of the property ``"a"``.
* New functions read only the inherited properties, see :ref:`metadata-inherited`.

Steps:

* Read inherited properties with the new functions:

  .. list-table::
     :header-rows: 1

     * - Before
       - After
     * - ``get_metric_info(multitsframe, "Kreislauf")``
       - ``get_inherited_property(multitsframe, "Kreislauf")``
     * - ``get_series_info(series, "Sohlhöhe")``
       - ``get_series_inherited_property(series, "Sohlhöhe")``
     * - ``get_singlets_metric_info(frame, "site")``
       - ``get_singlets_inherited_property(frame, "site")``
     * - ``meta.metric_info("site", metric_id)``
       - ``meta.inherited_property("site", metric_id)``
     * - ``meta.metric_infos("site")``
       - ``meta.inherited_properties("site")``
     * - ``get_metric_info(multitsframe, "inherited", include_inherited=False)``
       - ``get_all_inherited_properties(multitsframe)``

* Remove ``include_inherited=False`` where it only served to avoid inherited properties; it is
  the default now.
* Review calls with ``include_inherited=True``: If a property shares its label with a metadata
  field, the result changes to the property. The ``InheritedPropertyCollisionWarning`` points to
  such calls.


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
