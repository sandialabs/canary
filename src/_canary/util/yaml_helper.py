# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The YAML functions canary uses, importing PyYAML on first use.

PyYAML takes ~12 ms to import, and every canary process (the CLI, each worker, each
test's ``import canary``) imports the modules that read or write YAML; most never touch
a YAML file.  Import this module ``as yaml`` and call it as you would PyYAML.
"""

from typing import Any


class YAMLError(Exception):
    """The text is not valid YAML (raised from PyYAML's ``yaml.YAMLError``)."""


def safe_load(stream: Any) -> Any:
    import yaml

    try:
        return yaml.safe_load(stream)
    except yaml.YAMLError as e:
        raise YAMLError(str(e)) from e


def safe_dump(data: Any, stream: Any = None, **kwargs: Any) -> Any:
    import yaml

    return yaml.safe_dump(data, stream, **kwargs)


def dump(data: Any, stream: Any = None, **kwargs: Any) -> Any:
    import yaml

    return yaml.dump(data, stream, **kwargs)
