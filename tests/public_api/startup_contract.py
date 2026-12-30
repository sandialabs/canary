# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The ``import canary`` startup-latency contract.

Every ``.pyt`` test runs in a subprocess that does ``import canary``, so that import
loads only what a test uses: ``canary.directives`` and ``canary.get_instance()``.
Every other public name is imported on first use (``canary/__init__.py``).  These tests
keep heavy modules from creeping back onto that path.
"""

import importlib
import sys

# Heavy implementation modules that must NOT be imported merely by ``import
# canary``.  Each is only needed by the CLI, the scheduler/executor, or
# persistence -- never by a test script at import time.
LAZY_ONLY_MODULES = frozenset(
    {
        "_canary.app",
        "_canary.main",
        "_canary.workspace.workspace",
        "_canary.persistence.database",
        "_canary.generation.collect",
        "_canary.engine.selector",
        "_canary.execution.runtest",
        "_canary.execution.queue_executor",
        "_canary.util.xmlsafe",
        "_canary.util.serialize",
        "_canary.cli.run",
    }
)

# The only _canary modules ``import canary`` may load: the package, the logging setup
# its ``__init__`` does, and the hook decorator canary_pyt's hooks are marked with.
IMPORT_CANARY_LOADS = frozenset(
    {
        "_canary",
        "_canary.core",
        "_canary.core.error",
        "_canary.core.status",
        "_canary.plugins",
        "_canary.plugins.hookspec",
        "_canary.util",
        "_canary.util.logging",
        "_canary.util.rich",
        "_canary.util.time",
    }
)


def _fresh_import_canary():
    """Import ``canary`` from a clean module cache and return the new ``sys.modules``.

    Restores whatever was previously cached so later tests keep object identity
    with the live modules they imported at collection time.
    """

    def ours(name: str) -> bool:
        return name == "canary" or name.startswith("_canary")

    saved = {name: module for name, module in sys.modules.items() if ours(name)}
    try:
        for name in saved:
            sys.modules.pop(name, None)
        importlib.import_module("canary")
        return set(sys.modules)
    finally:
        # Every module of ours imported here belongs to the discarded packages.
        for name in [name for name in sys.modules if ours(name)]:
            sys.modules.pop(name)
        sys.modules.update(saved)


def test_heavy_modules_stay_off_the_eager_import_path():
    loaded = _fresh_import_canary()
    leaked = sorted(LAZY_ONLY_MODULES & loaded)
    assert not leaked, f"import canary eagerly loaded lazy-only modules: {leaked}"


def _loaded_by(code: str) -> list[str]:
    """The modules of ours, and the heavy third-party ones, that *code* leaves loaded."""
    import json
    import subprocess

    probe = (
        f"{code}\nimport json, sys\n"
        "ours = ('_canary', 'canary', 'jsonschema', 'yaml', 'psutil', 'pluggy')\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in ours)))\n"
    )
    cp = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    return json.loads(cp.stdout)


def test_import_canary_loads_only_what_a_test_uses():
    """``import canary`` and the directives load no _canary module beyond the allowlist."""
    loaded = _loaded_by("import canary\ncanary.directives.cpus(1)")
    extra = sorted(m for m in loaded if m.startswith("_canary") and m not in IMPORT_CANARY_LOADS)
    assert not extra, f"import canary loaded {extra}; import them where they are used"
    assert "jsonschema" not in loaded


def test_loading_the_plugins_does_not_import_the_application_layer():
    """Every worker and collection child loads the plugins; none of them runs a command.

    Subcommands and plugins import their application layer (``_canary.app``, the
    engine) where they use it, so loading them stays cheap in every process.
    """
    import subprocess

    code = (
        "import sys\n"
        "from _canary.plugins.pluginmanager import CanaryPluginManager\n"
        "CanaryPluginManager.factory()\n"
        "heavy = ('_canary.app', '_canary.engine')\n"
        "print(sorted(m for m in sys.modules if m.startswith(heavy)))\n"
    )
    cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert cp.stdout.strip() == "[]", cp.stdout


def test_import_canary_does_not_load_pyyaml_or_psutil():
    """Every test pays for ``import canary``; YAML and process sampling are used elsewhere.

    YAML goes through ``_canary.util.yaml_helper``, which imports PyYAML on first use.
    """
    import subprocess

    code = "import sys, canary\nprint(sorted({'yaml', 'psutil'} & set(sys.modules)))\n"
    cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert cp.stdout.strip() == "[]", cp.stdout


def test_loading_the_plugins_does_not_import_hpc_connect():
    """Only ``canary hpc run`` and ``canary hpc info`` talk to the scheduler backend.

    Every process loads the plugins, a batch (``canary_hpc.exec``) on the compute nodes
    included; ``hpc_connect`` (and the yaml and psutil it imports) loads only where it is
    used.
    """
    import subprocess

    code = (
        "import sys\n"
        "from _canary.plugins.pluginmanager import CanaryPluginManager\n"
        "CanaryPluginManager.factory()\n"
        "print('hpc_connect' in sys.modules)\n"
    )
    cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert cp.stdout.strip() == "False", cp.stdout
