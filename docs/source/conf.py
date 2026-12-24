# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import re
import shutil
import sys
from importlib import resources
from pathlib import Path

import canary

docs_source_dir = os.path.dirname(__file__)

os.environ["CANARY_MAKE_DOCS"] = "1"

# The doc-run cache only spares local rebuilds; published docs show the current code's output.
if os.environ.get("READTHEDOCS"):
    os.environ["DOCRUN_REFRESH_CACHE"] = "1"

sys.path.insert(0, str(Path(__file__).parent / "lib/python"))

project = "canary"
copyright = "2024, National Technology & Engineering Solutions of Sandia, LLC (NTESS)"
author = "National Technology & Engineering Solutions of Sandia, LLC (NTESS)"

version = re.sub(r"\+.*$", r"", canary.version)
release = canary.version

extensions = [
    "sphinx.ext.todo",
    "sphinx.ext.autodoc",
    "sphinx.ext.mathjax",
    "sphinx.ext.napoleon",
    "sphinx_design",
    "sphinxext.docrun",
    "sphinxext.imagesvg",
]
autodoc_member_order = "bysource"
autodoc_default_options = {"ignore-module-all": True}
autodoc_mock_imports = ["flux"]
autodoc_typehints = "none"
autodoc_typehints_format = "fully-qualified"
python_use_unqualified_type_names = False
autodoc_type_aliases = {"type": "builtins.type"}
nitpick_ignore_regex = [
    (
        "py:class",
        r"(abc\.ABC|argparse\.(Action|ArgumentParser|RawTextHelpFormatter|_SubParsersAction)|"
        r"concurrent\.futures\.ProcessPoolExecutor|dict\[str|docutils\..*|enum\.(Enum|IntEnum)|"
        r"json\.(JSONDecodeError|JSONEncoder)|jsonschema\.SchemaError|logging(\..+)?|multiprocessing(\..+)?|"
        r"pathlib(\._local)?\.Path|pluggy\._manager\.PluginManager|rich\.(console\.Group|live\.Live)|"
        r"schema\.Schema|sqlite3\.(Error|OperationalError)|string\.Template|threading\.Thread|"
        r"xml\.dom\.minidom\.Document)",
    ),
    (
        "py:class",
        r"('JobView'|A request id|A route parameter|Category|DependencyResolver|Entries marking a directory as a job ID's anchor|"
        r"EventBus|Fields a request may not set|Full job name|Non-empty when the user submitted the run prompt|"
        r"Outcome|PartialSpec|RequestNode|ResultsView|Rows a Rich table spends on its own frame regardless|"
        r"Resources by type|RunOptions|RunProgress|RunProgressView|RunRequest|SchemaError|Set in a job's environment|Short job name|Status|The file this configuration was saved to|"
        r"The shared inbox is sticky|The test|ViewManager|ViewManifestEntry|ViewSettings|Workspace|WorkspaceDatabase|body length|canary\.(CanarySubcommand|Config|Job|JobSpec|TestMultiInstance)|"
        r"canary_hpc\.batchspec\.BatchJob|enums|environ|exe|loaded from|optional|permission bits|pydantic\.main\.BaseModel|result)",
    ),
    (
        "py:class",
        r"_canary\.(app\.(pathspec\.RequestNode|run\.RunOptions)|core\.status\.(Category|Outcome)|events\..+|"
        r"persistence\.database\.(NotASelection|PartialSpec)|resource_pool\.rpool\.(NodeRequest|ResourcePool)|tui\.(progress\.RunProgress|state\.ExplorerState)|"
        r"util\.(conditional\.(Conditional|T)|field\.(R|T)|level_graph\.(LevelGraph|T)|multiprocessing\.FSQueue|reducer\.(R|Reducer|T))|"
        r"view\.(ViewManifestEntry|ViewSettings)|workspace\.view\.(ViewManifestEntry|ViewSettings))",
    ),
    ("py:func", r"(json\.(dump|dumps|load|loads)|fnmatch\.fnmatchcase)"),
    (
        "py:func",
        r"(_canary\.(app\.(pathspec\.classify_pathspec|run\.run|run_in_subprocess)|core\.job\.find_cache_dir)|"
        r"_resolve_dependencies_serial|canary\.Config\.getoption|canary_runtest_rebaseline|"
        r"classify_pathspec|cli\.argparsing\.Parser\.add_(argument|command)|Collector\.add_(generator|skip_dirs)|"
        r"get_(category|default_outcome|event_bus|possible_outcomes)|math\.isclose|"
        r"_canary\.app\.pathspec\.resolve_pathspec|_canary\.cli\.argparsing\.Parser\.add_argument|_canary\.util\.filesystem\.locked_file|"
        r"canary\.get_instance|collect_specs|resolve|run)",
    ),
    (
        "py:meth",
        r"(BaseJob\.display_name|FAILED|Job\.run|JobReconstructor\.(find|find_job|find_jobspec|find_specids|load_jobs)|"
        r"ParameterSet|ResourcePool\.fill|ResourceQueue\._update_costs_locked|ResourceQueueExecutor\.notify_listeners|SUCCESS|SpecSelector\.(apply_selection_rules|select|select_from_specs|select_from_tag)|"
        r"Status\.set|TIMEOUT|BatchJob\.wall_limit|ViewSettings\.include_job|Workspace\.(create|info|load|tag_info)|"
        r"WorkspaceDatabase\.(get_partial_specs|get_result_history|get_results|put_results)|_canary\.persistence\.database\.WorkspaceDatabase\.put_results|"
        r"_reconstruct_results|begin|connect|consume_(edit|rerun)_request|create|end|finish|handle_key|load|on_event|put_results|"
        r"resolve_spec_ids|scroll_log|set|snapshot|start|update_log|wall_limit)",
    ),
    (
        "py:attr",
        r"(EDITOR|RunOptions\.tag|_staged|_started|_submitted|code|flush_interval|lock_file|only|running|status_filter|visible_jobs|when)",
    ),
    (
        "py:data",
        r"(COMMAND_GROUPS|FALSE_WORDS|LOG_LEVELS|NODE|RESOURCE_POOL|STRATEGIES|TRUE_WORDS|_canary\.cli\.argparsing\.COMMAND_GROUPS|sections|sys\.argv)",
    ),
    (
        "py:exc",
        r"(DatabaseVersionError|FileNotExecutableError|NotASelection|UnresolvedDependenciesErrors|sqlite3\.Error)",
    ),
    ("py:mod", r"(_canary\.(app\.run|events|service\.fs|tui)|jsonschema|psutil)"),
    ("py:obj", r"_canary\.util\.(conditional\.T|field\.(R|T)|level_graph\.T|reducer\.(R|T))"),
]

templates_path = ["_templates"]
add_module_names = False
napoleon_numpy_docstring = False

language = "python"
exclude_patterns: list[str] = ["_archive/**"]

html_theme = "pydata_sphinx_theme"
html_logo = "static/Canary_icon3_color_800.svg"

html_static_path = []

html_sidebars = {"index": ["search-button-field"], "**": ["search-button-field", "sidebar-nav-bs"]}

html_theme_options = {
    "navigation_depth": 4,
    "show_toc_level": 1,
    "github_url": "https://github.com/sandialabs/canary",
    "navbar_start": ["navbar-logo"],
    "navbar_end": ["theme-switcher", "navbar-icon-links"],
    "logo": {"text": f"canary {version}"},
    "navbar_persistent": [],
    "secondary_sidebar_items": ["page-toc"],
}

docrun_command_substitutions = {"examples": str(resources.files("canary").joinpath("examples"))}

todo_include_todos = True

os.environ["COLIFY_SIZE"] = "25x120"
os.environ["COLUMNS"] = "120"
os.environ["ARGPARSE_WRITER_WIDTH"] = "120"


def extract_changelog_synopsis(text: str) -> str:
    """Extract the top-level Synopsis section from a monthly changelog."""
    lines = text.splitlines()

    start = None

    for i in range(len(lines) - 1):
        heading = lines[i].strip()
        underline = lines[i + 1].strip()

        if heading == "Synopsis" and underline and set(underline) == {"-"}:
            start = i + 2
            break

    if start is None:
        return ""

    end = len(lines)

    for i in range(start, len(lines) - 1):
        heading = lines[i].strip()
        underline = lines[i + 1].strip()

        if heading and underline and set(underline) == {"-"}:
            end = i
            break

    return "\n".join(lines[start:end]).strip()


def ensure_changelog_history() -> None:
    """Ensure the changelog history page is generated.

    Generates docs/source/changelogs/history.rst if it does not exist, or if
    CANARY_DOCS_REGENERATE_CHANGELOG_HISTORY is set.
    """
    changelog_dir = Path(docs_source_dir) / "changelogs"
    history_file = changelog_dir / "history.rst"

    regenerate = os.getenv("CANARY_DOCS_REGENERATE_CHANGELOG_HISTORY") is not None

    if history_file.exists() and not regenerate:
        return

    changelog_dir.mkdir(parents=True, exist_ok=True)

    changelog_re = re.compile(r"changelog-(\d{4}-\d{2})\.rst$")

    changelogs = []

    for path in changelog_dir.glob("changelog-????-??.rst"):
        match = changelog_re.match(path.name)
        if not match:
            continue

        month = match.group(1)
        text = path.read_text(encoding="utf-8")
        synopsis = extract_changelog_synopsis(text)

        if not synopsis:
            synopsis = "No synopsis found."

        changelogs.append((month, path.stem, synopsis))

    changelogs.sort(reverse=True)

    lines = ["Changelog history", "=================", ""]

    if not changelogs:
        lines.extend(["No monthly changelogs are available.", ""])
    else:
        for month, docname, synopsis in changelogs:
            lines.extend(
                [
                    month,
                    "-" * len(month),
                    "",
                    synopsis,
                    "",
                    f":doc:`Full changelog <{docname}>`",
                    "",
                ]
            )

    print(f"Generating changelog history in {history_file}")
    history_file.write_text("\n".join(lines), encoding="utf-8")


def ensure_command_reference() -> None:
    """Ensure command reference documentation is generated.

    Generates command reference pages if they don't exist, or if
    CANARY_DOCS_REGENERATE_COMMANDS is set.
    """
    from _canary.cli.commands import make_commands_docs

    user_dir = Path(docs_source_dir) / "reference"
    command_dir = user_dir / "commands"

    regenerate = os.getenv("CANARY_DOCS_REGENERATE_COMMANDS") is not None
    command_ref_exists = command_dir.exists() and (command_dir / "index.rst").exists()

    if regenerate or not command_ref_exists:
        command_dir.mkdir(parents=True, exist_ok=True)
        make_commands_docs(prefix=str(user_dir))


def ensure_pyt_directives() -> None:
    from canary_pyt import make_directives_docs

    user_dir = Path(docs_source_dir) / "reference"
    directive_dir = user_dir / "directives"

    regenerate = os.getenv("CANARY_DOCS_REGENERATE_DIRECTIVES") is not None
    directive_ref_exists = directive_dir.exists() and (directive_dir / "index.rst").exists()

    if regenerate or not directive_ref_exists:
        directive_dir.mkdir(parents=True, exist_ok=True)
        make_directives_docs(prefix=str(user_dir))


def ensure_api_docs() -> None:
    from make_api_docs import make_api_docs

    api_docs_dir = Path(docs_source_dir) / "api-docs"

    regenerate = os.getenv("CANARY_DOCS_REGENERATE_API_DOCS") is not None
    api_ref_exists = api_docs_dir.exists() and (api_docs_dir / "index.rst").exists()

    if regenerate or not api_ref_exists:
        make_api_docs(prefix=docs_source_dir)


def ensure_rst_headings() -> None:
    from fix_rst_heading import fix_roots

    fix_roots([Path(docs_source_dir)])


def ensure_clean_examples() -> None:
    root = Path(str(resources.files("canary").joinpath("examples")))
    if not root.exists():
        return
    for dirname, dirs, _ in os.walk(root):
        if Path(dirname).name in (".canary", "TestResults"):
            shutil.rmtree(dirname)
            del dirs[:]


ensure_clean_examples()
ensure_command_reference()
ensure_pyt_directives()
ensure_api_docs()
ensure_rst_headings()
