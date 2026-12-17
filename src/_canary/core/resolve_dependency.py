# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Dependency resolution: match :class:`~_canary.core.jobspec_ir.DependencySelector` patterns to spec IDs.

The entry point is :func:`resolve`, which accepts a mixed list of already-resolved
:class:`~_canary.core.jobspec.JobSpec` objects and unresolved
:class:`~_canary.core.jobspec_ir.JobSpecIR` objects, matches each IR spec's dependency
patterns against the full collection, and returns a fully resolved list of
``JobSpec`` objects in topological order.

Internally, :class:`DependencyResolver` matches the patterns against prebuilt indexes and
then finalises each IR spec via :meth:`~_canary.core.jobspec_ir.JobSpecIR.finalize` in
topological order.
"""

import bisect
import fnmatch
import functools
import re
import shlex
from collections import defaultdict
from dataclasses import dataclass
from graphlib import CycleError
from graphlib import TopologicalSorter
from typing import TYPE_CHECKING
from typing import Sequence

from .jobspec import JobSpec
from .jobspec_ir import JobSpecIR
from .jobspec_ir import match_keys

if TYPE_CHECKING:
    from .jobspec_ir import DependencySelector


@dataclass(frozen=True, slots=True)
class ResolveContext:
    """Pre-built lookup indexes used during pattern matching.

    Attributes:
        matchable_specs: All specs (IR + resolved) eligible to be matched as
            dependency targets.
        unique_name_idx: Mapping of spec ID → spec ID (identity lookup for
            full-ID matches).
        non_unique_idx: Mapping of name/family/file_path → list of spec IDs
            (used when a pattern matches by name rather than ID).
        spec_map: Mapping of spec ID → spec object for O(1) retrieval.
        owners: Mapping of each name a pattern is matched against
            (:func:`~_canary.core.jobspec_ir.match_keys`) → positions in
            ``matchable_specs`` of the specs having it.
        keys: The keys of ``owners``, sorted, so that a glob's literal prefix
            narrows the names it is tried on.
        rkeys: The keys of ``owners`` reversed, sorted, for a glob's literal suffix.
    """

    matchable_specs: list["JobSpecIR | JobSpec"]
    unique_name_idx: dict[str, str]
    non_unique_idx: dict[str, list[str]]
    spec_map: dict[str, "JobSpecIR | JobSpec"]
    owners: dict[str, list[int]]
    keys: list[str]
    rkeys: list[str]


_GLOB_START = re.compile(r"[*?[]")
_GLOB_END = re.compile(r"[*?[\]]")


@functools.lru_cache(maxsize=4096)
def _compile_glob(pattern: str) -> "re.Pattern[str]":
    return re.compile(fnmatch.translate(pattern))


def _leading_literal(text: str, special: "re.Pattern[str]") -> str:
    found = special.search(text)
    return text if found is None else text[: found.start()]


def _glob_positions(pattern: str, ctx: ResolveContext) -> set[int]:
    """Positions in ``ctx.matchable_specs`` of the specs with a name *pattern* matches.

    Only the names starting with the glob's literal prefix, or ending with its literal
    suffix, whichever is longer, are tried.  The suffix ends at a ``]`` too: read from
    the right, a ``]`` may close a character class.
    """
    prefix = _leading_literal(pattern, _GLOB_START)
    if prefix == pattern:
        return set(ctx.owners.get(pattern, ()))
    rsuffix = _leading_literal(pattern[::-1], _GLOB_END)
    keys, literal, flip = (ctx.keys, prefix, False)
    if len(rsuffix) > len(prefix):
        keys, literal, flip = (ctx.rkeys, rsuffix, True)
    match = _compile_glob(pattern).match
    found: set[int] = set()
    for i in range(bisect.bisect_left(keys, literal), len(keys)):
        key = keys[i]
        if not key.startswith(literal):
            break
        if flip:
            key = key[::-1]
        if match(key):
            found.update(ctx.owners[key])
    return found


def _find_matching_specs(
    dp: "DependencySelector", source_spec: "JobSpecIR", ctx: ResolveContext
) -> list["JobSpecIR | JobSpec"]:
    """Return all specs that match *dp*'s pattern, excluding *source_spec* itself.

    Tries exact-name lookup first (O(1)) before falling back to glob matching
    over all matchable specs.  Multiple space-separated patterns in
    ``dp.pattern`` are evaluated independently and their results merged.

    Args:
        dp: The dependency selector containing the pattern and ``expects`` count.
        source_spec: The spec that owns this dependency (excluded from matches).
        ctx: Pre-built lookup context.

    Returns:
        Deduplicated list of matching specs in encounter order.
    """
    matches: set[str] = set()
    matched_specs: list["JobSpecIR | JobSpec"] = []

    try:
        patterns = shlex.split(dp.pattern)
    except ValueError as exc:
        source = getattr(source_spec, "fullname", source_spec.id)
        raise UnresolvedDependenciesErrors(
            [f"{source}: invalid dependency pattern {dp.pattern!r}: {exc}"]
        ) from exc

    # Everything the whole selector matches (see DependencySelector.matches), in
    # encounter order: tried for each pattern no name matches exactly.
    fallback: list["JobSpecIR | JobSpec"] | None = None
    for pattern in patterns:
        matched_this_pattern: bool = False
        # Check exact matches first before resorting to glob matching
        candidates: list["JobSpecIR | JobSpec"] = []
        if pattern in ctx.unique_name_idx:
            spec_id = ctx.unique_name_idx[pattern]
            candidates.append(ctx.spec_map[spec_id])
        elif pattern in ctx.non_unique_idx:
            spec_ids = ctx.non_unique_idx[pattern]
            candidates.extend([ctx.spec_map[spec_id] for spec_id in spec_ids])

        for spec in candidates:
            if spec.id != source_spec.id and spec.id not in matches:
                matches.add(spec.id)
                matched_specs.append(spec)
                matched_this_pattern = True

        if not matched_this_pattern:
            if fallback is None:
                found = set(ctx.owners.get(dp.pattern, ()))
                for p in patterns:
                    found |= _glob_positions(p, ctx)
                fallback = [ctx.matchable_specs[i] for i in sorted(found)]
            for spec in fallback:
                if spec.id == source_spec.id or spec.id in matches:
                    continue
                matches.add(spec.id)
                matched_specs.append(spec)

    return matched_specs


def _resolve_spec(
    spec: "JobSpecIR", ctx: ResolveContext
) -> tuple[list[str], list[tuple[int, list[str]]], list[str]]:
    """Match each of *spec*'s selectors: its upstream ids, the ids per selector, and errors.

    An upstream matched by more than one selector is listed once.  The selectors must
    agree on ``when``: which one should decide is the author's to say.
    """
    flat: list[str] = []
    groups: list[tuple[int, list[str]]] = []
    errors: list[str] = []
    selected_by: dict[str, "DependencySelector"] = {}
    for i, dp in enumerate(spec.dependencies):
        dep_ids = [d.id for d in _find_matching_specs(dp, spec, ctx)]
        errors.extend(_decorate_dependency_errors(spec, dp.verify(len(dep_ids))))
        groups.append((i, dep_ids))
        for dep_id in dep_ids:
            first = selected_by.setdefault(dep_id, dp)
            if first is dp:
                flat.append(dep_id)
            elif _condition(first.when) != _condition(dp.when):
                name = ctx.spec_map[dep_id].display_name()
                errors.extend(
                    _decorate_dependency_errors(
                        spec,
                        [
                            f"{first.pattern!r} (when={first.when}) and {dp.pattern!r} "
                            f"(when={dp.when}) in {spec.file_path} both match {name}; "
                            "make them agree, or keep the upstream out of one of them"
                        ],
                    )
                )
    return flat, groups, errors


def _condition(when: str) -> str:
    return "always" if when == "*" else when


def _resolve_dependencies(
    specs_to_resolve: list["JobSpecIR"], ctx: ResolveContext
) -> tuple[dict[str, list[str]], dict[str, list[tuple[int, list[str]]]], list[str]]:
    """Resolve dependency patterns for *specs_to_resolve*.

    Args:
        specs_to_resolve: IR specs whose dependencies need resolution.
        ctx: Pre-built lookup context.

    Returns:
        A three-tuple of:
        - ``edges_by_id``: ``{spec_id: [dep_id, ...]}`` flat dependency lists.
        - ``groups_by_id``: ``{spec_id: [(dep_index, [dep_id, ...]), ...]}``
          grouped by dependency selector index.
        - ``errors``: List of error strings from :meth:`~_canary.core.jobspec_ir.DependencySelector.verify`.
    """
    edges_by_id: dict[str, list[str]] = {}
    groups_by_id: dict[str, list[tuple[int, list[str]]]] = {}
    errors: list[str] = []

    for spec in specs_to_resolve:
        if not spec.dependencies:
            edges_by_id[spec.id] = []
            groups_by_id[spec.id] = []
            continue

        flat, groups, errs = _resolve_spec(spec, ctx)
        errors.extend(errs)
        edges_by_id[spec.id] = flat
        groups_by_id[spec.id] = groups

    return edges_by_id, groups_by_id, errors


class DependencyResolver:
    """Stateful resolver that builds lookup indexes once and resolves many IR specs.

    Useful when resolution needs to be performed in multiple passes (e.g. when
    new IR specs are added incrementally).

    Args:
        specs: The full collection of specs (IR + already-resolved) to use as
            the dependency match pool.
    """

    def __init__(self, specs: list["JobSpecIR | JobSpec"]) -> None:
        self.specs = specs
        self.ctx = self._build_context(specs)

    @staticmethod
    def _build_context(specs: list["JobSpecIR | JobSpec"]) -> ResolveContext:
        """Build the :class:`ResolveContext` lookup tables from *specs*."""
        ir_specs: list[JobSpecIR] = []
        resolved_specs: list[JobSpec] = []
        spec_map: dict[str, JobSpecIR | JobSpec] = {}

        unique_name_idx: dict[str, str] = {}
        non_unique_idx: dict[str, list[str]] = defaultdict(list)

        for spec in specs:
            spec_map[spec.id] = spec
            if isinstance(spec, JobSpec):
                resolved_specs.append(spec)
            else:
                ir_specs.append(spec)

            unique_name_idx[spec.id] = spec.id
            non_unique_idx[spec.name].append(spec.id)
            non_unique_idx[spec.family].append(spec.id)
            non_unique_idx[str(spec.file_path)].append(spec.id)

        matchable_specs = ir_specs + resolved_specs
        owners: dict[str, list[int]] = defaultdict(list)
        for i, spec in enumerate(matchable_specs):
            for key in match_keys(spec):
                owners[key].append(i)
        return ResolveContext(
            matchable_specs,
            unique_name_idx,
            non_unique_idx,
            spec_map,
            dict(owners),
            sorted(owners),
            sorted(key[::-1] for key in owners),
        )

    def resolve(
        self, ir_specs: list["JobSpecIR"]
    ) -> tuple[dict[str, list[str]], dict[str, list[tuple[int, list[str]]]], list[str]]:
        """Resolve dependency patterns for *ir_specs*.

        Args:
            ir_specs: The IR specs to resolve (must be a subset of the specs
                passed to the constructor).

        Returns:
            The same three-tuple as :func:`_resolve_dependencies`.
        """
        return _resolve_dependencies(ir_specs, self.ctx)


def resolve(specs: Sequence["JobSpecIR | JobSpec"]) -> list["JobSpec"]:
    """Resolve all dependency patterns and return fully constructed ``JobSpec`` objects.

    This is the primary entry point for dependency resolution.  It:

    1. Separates already-resolved ``JobSpec`` objects from unresolved
       ``JobSpecIR`` objects.
    2. IR specs with no dependencies are finalised immediately.
    3. :class:`DependencyResolver` matches patterns for the remaining IR specs.
    4. IR specs are finalised in topological order so that upstream
       dependencies are available as ``JobSpec`` objects when a downstream
       spec calls :meth:`~_canary.core.jobspec_ir.JobSpecIR.finalize`.

    Args:
        specs: Mixed sequence of ``JobSpec`` and ``JobSpecIR`` objects.

    Returns:
        All specs as fully resolved ``JobSpec`` objects in topological order.

    Raises:
        UnresolvedDependenciesErrors: If any dependency patterns could not be
            matched according to their ``expects`` constraints.
    """
    # Separate specs into resolved and IR, and build a spec_map
    ir_specs: list[JobSpecIR] = []
    resolved_specs: list[JobSpec] = []
    spec_map: dict[str, JobSpecIR | JobSpec] = {}

    for spec in specs:
        if isinstance(spec, JobSpec):
            resolved_specs.append(spec)
        elif not spec.dependencies:
            # no dependencies -> can finalize immediately
            spec = spec.finalize({}, [])
            resolved_specs.append(spec)
        else:
            ir_specs.append(spec)
        spec_map[spec.id] = spec

    # Build initial dependency graph from already-resolved specs
    graph: dict[str, list[str]] = {
        r.id: [d.spec.id for d in r.dependencies] for r in resolved_specs
    }

    # Resolve dependency patterns for all IR specs
    resolver = DependencyResolver(list(specs))
    edges_by_id, groups_by_id, errors = resolver.resolve(ir_specs)

    for spec_id, edges in edges_by_id.items():
        graph[spec_id] = edges
    # Ensure every node is present in graph
    for spec in specs:
        graph.setdefault(spec.id, [])

    if errors:
        raise UnresolvedDependenciesErrors(errors)

    # Topologically finalize IR specs
    lookup: dict[str, JobSpec] = {}
    ts = TopologicalSorter(graph)
    try:
        ts.prepare()
    except CycleError as exc:
        cycle = exc.args[1] if len(exc.args) > 1 else []
        if not isinstance(cycle, list):
            cycle = []
        names = []
        for spec_id in cycle:
            node = spec_map.get(spec_id)
            if node is None:
                names.append(str(spec_id))
                continue
            names.append(getattr(node, "fullname", getattr(node, "name", str(spec_id))))
        raise UnresolvedDependenciesErrors(
            [f"Dependency cycle detected: {' -> '.join(names)}"]
        ) from exc

    while ts.is_active():
        ids = ts.get_ready()
        for id in ids:
            node = spec_map[id]
            if isinstance(node, JobSpec):
                lookup[id] = node
            else:
                assert isinstance(node, JobSpecIR)
                lookup[id] = node.finalize(lookup, groups_by_id.get(id, []))
        ts.done(*ids)

    return list(lookup.values())


class UnresolvedDependenciesErrors(Exception):
    """Raised when one or more dependency patterns could not be matched.

    Attributes:
        errors: List of individual error messages, one per failed pattern.
    """

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("\n".join(errors))


def _decorate_dependency_errors(source_spec: "JobSpecIR", errors: list[str]) -> list[str]:
    source = getattr(source_spec, "fullname", source_spec.id)
    return [f"{source}: {error}" for error in errors]
