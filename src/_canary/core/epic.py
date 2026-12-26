# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import dataclasses

#: What an epic holds: ``("tag", name)``, ``("job", id)`` or ``("epic", id)``.
Member = tuple[str, str]


@dataclasses.dataclass
class Epic:
    """A question, and references to the tags, jobs and epics that bear on it."""

    id: str
    title: str
    description: str
    members: list[Member]
    created: str
    edited: str | None = None  # when the description last changed
