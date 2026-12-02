# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Canary plugin system.

The pluggy-based extension machinery: the hook specifications
(:mod:`~_canary.plugins.hookspec`), the built-in hook implementations
(:mod:`~_canary.plugins.hooks`), the plugin manager that discovers and
registers plugins (:mod:`~_canary.plugins.pluginmanager`), and the loader for
directory-scoped ``canaryconf.py`` plugins (:mod:`~_canary.plugins.canaryconf`).

Normal project-local hook modules can be loaded explicitly with ``-p`` or by
the single-module autoload convention: ``./canaryhooks.py`` in the invocation
directory, or an importable ``canaryhooks`` module on ``PYTHONPATH``.  Those apply
to every job; a ``canaryconf.py`` applies only to jobs in its directory and below.  The
public ``canary.hookimpl``/``canary.hookspec`` decorators and
``canary.CanaryPluginManager`` are re-exported from here.
"""
