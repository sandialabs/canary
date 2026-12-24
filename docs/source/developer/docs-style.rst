.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _docs-style:

Documentation style guide
=========================

The Canary manual is a technical reference written by people for people.  A reader
should be able to look up exactly how something behaves, and the page should read as
if a colleague who knows Canary well wrote it down for them.  The tutorial
(:doc:`/start/tutorial/first-test`) and :doc:`/running/run` show the voice this guide
describes.

Where pages go
--------------

The manual is organized by what the reader is trying to do, not by how Canary is
built.

``start/``
   What Canary is, installing it, and the tutorial.
``concepts/``
   The ideas a user needs to hold in their head: jobs, sessions, workspaces, statuses,
   resources, configuration.  Explain; don't list every option.
``writing/``
   Writing test and job files: ``.pyt`` files, parameters, dependencies, baselines.
``running/``
   Finding, selecting, and running jobs, locally or through a scheduler.
``results/``
   Status, logs, queries, measurements, and debugging failures.
``integrations/``
   CMake/CTest, VVTest, CDash, and GitLab.
``reports/``
   Report formats.
``automation/``
   Scripting, the request server, agents, and extending Canary for a project.
``reference/``
   Command, directive, configuration, and API reference.  Much of it is generated.
``developer/``
   How Canary itself is built, and how to work on it.

Pick one home for each topic and link to it from elsewhere.  Two pages that explain
the same behavior will drift apart.

Canary is one product
---------------------

Outside ``developer/`` and ``automation/extending/``, describe what Canary does, not
which package does it.  Users install Canary; they don't need to know that ``canary
hpc`` or ``.vvt`` support lives in a separate package in the source tree.

- Don't say "extension", "plugin", or "bundled package" about built-in behavior, and
  don't name ``canary_hpc``, ``canary_cmake``, ``canary_vvtest`` and so on.  Write
  "Canary can submit jobs through a scheduler", not "the ``canary_hpc`` extension
  adds scheduler support".
- Don't name hook functions (``canary_runtest_start`` and so on) except where the
  reader is writing a hook: ``canaryconf.py`` pages and ``automation/extending/``.
- Name a module when the reader has to import it, and say no more about it.  A
  ``.pyt`` file imports its directives from ``canary_pyt``::

     import canary
     import canary_pyt

     canary_pyt.directives.keywords("fast")

  That is the API; present it as the module ``.pyt`` files use.  Don't use
  ``canary.directives``, which is kept only for backward compatibility.
- The developer guide is where package layout, entry points, hookspecs, and the split
  between ``_canary``, ``canary`` and the ``canary_*`` packages are explained.

Words for things
----------------

- A *test file* defines work, and a *job* is what runs.  Use "job" even when the job is a test:
  "the jobs that failed", not "the tests that failed".  Don't write "test case", "test instance"
  or "job file".
- A *job specification* is a job's stored description.  Users rarely need the word.

Voice
-----

- Write plain declarative sentences in the present tense: "``canary run`` creates a
  session", not "``canary run`` will create a session" or "``canary run`` allows you to
  create a session".
- Address the reader as "you" when telling them to do something.  Use the imperative
  for steps: "Run ``canary status --group`` to group the failures by cause."
- Say exactly what happens, with names, values, and defaults.  "A job that runs past
  its timeout is killed and given the status ``timeout``" beats "Canary handles
  timeouts gracefully".
- When a rule is surprising, give the reason in a sentence.  "Canary imports the file
  to read its directives, so keep the body under ``if __name__ == "__main__"``."
- Keep paragraphs short and prefer one example to three sentences of description.
- Let the content decide the shape of the page.  A page about one option can be three
  paragraphs and an example.

Avoid these patterns, which make a page read like a template rather than a manual:

- Stock section titles that could head any page: "What It Does", "What It Does Not
  Change", "Key Features", "Purpose", "First Commands", "Operational Model",
  "Extension Purpose", "How It Works".  Name the section after its content: "Batch
  sizes", "How jobs are packed into batches".
- Selling the feature: "powerful", "seamless", "robust", "easily", "simply", "This is
  the right workflow when…", "a good fit for…".
- Bulleted lists of bold labels followed by colons ("**Detection**: …") used in place
  of sentences.  Use a list for real lists of parallel items, a table for options, and
  prose for explanation.
- Rhetorical framing: "If your first question is …", "Think of it as …", "In short, …".
- Restating the title in the first sentence, or ending with a summary of what the page
  just said.
- Title Case headings.  Use sentence case: "Running jobs on a scheduler".

Page layout
-----------

The prose on a page is conversational; the frame around it is consistent, so a reader
always knows where to look.  Every guide page (everything outside ``start/tutorial/``
and ``reference/``) opens the same way:

.. code-block:: rst

   Running jobs on a scheduler
   ===========================

   Canary can pack the selected jobs into batches and submit each batch to a
   scheduler such as Slurm, PBS, or Flux.  Use this when jobs need more resources
   than the machine you are on, or when your site requires work to go through a
   queue.

   :Commands: :ref:`canary hpc run <canary-hpc>`, :ref:`canary log <canary-log>`
   :Configuration: :ref:`timeout <config-timeout>`
   :See also: :doc:`/running/flux/index`, :doc:`/concepts/resources`

The summary says what the page covers and when you would use it.  The field list
points to the reference entries the page relies on; use only the fields that apply
(``Commands``, ``Directives``, ``Configuration``, ``Environment``, ``API``,
``See also``) and keep them in that order.

The body then follows the order a reader needs:

1. The common case, as a runnable example.
2. Variants and options, each under a heading that names it.
3. Caveats and limits, stated where they apply.  Collect them under "Limitations" only
   if there are several.

A topic with several pages (HPC, CMake, VVTest, CDash) has an index page that carries
the summary and field list, followed by a ``toctree`` of its pages in reading order.
Start with the task most readers came for and end with debugging and limitations.

Reference entries are uniform.  A directive, command, or configuration-section entry
gives its syntax, its arguments with types and defaults, what it does, and an example,
always in that order and under the same headings.

Tutorial chapters are narrative and skip the field list; they end with "See also".

Examples
--------

- Prefer ``doc-run`` blocks to hand-written console output.  They run the command when
  the docs build, so the output shown is real and stays current.  Output that can't be
  produced in the docs build (a scheduler, a remote service) goes in a
  ``code-block:: console`` and should be copied from a real run.
- Use the packaged examples.  They live in ``src/canary/examples``, are installed with
  Canary, and are fetched with ``canary fetch examples``.  In the manual they are
  available as ``/examples/...`` for ``literalinclude``, and as ``$examples`` in
  ``doc-run`` scripts.
- Keep commands copy-pastable, with realistic paths and values.  Every option shown
  must exist.  Write ``canary ...``, not ``python -m canary ...``, unless module
  execution is the point.

Markup
------

- Use reStructuredText headings, with ``=`` for the page title, ``-`` for sections,
  and ``~`` for subsections.
- Link to pages with ``:doc:`` and absolute paths (``:doc:`/results/query```), so
  links survive pages moving within a section.  Use ``:ref:`` for labeled anchors
  within pages.  Give new labels specific names (``hpc-batch-timeouts``, not
  ``timeouts``).
- Link to commands, directives, and API objects with the generated reference targets
  (``:ref:`canary run <canary-run>```, ``:func:`canary_pyt.directives.parameterize```)
  rather than repeating their option lists.
- Use literal markup for commands, options, paths, environment variables, and values:
  ````canary run -k fast````.

Validation
----------

- Run ``bin/check-docs`` before submitting documentation changes, and fix every
  warning.  ``bin/check-docs-strict`` also checks cross-references.
- ``canary docs build`` works only from a source checkout, since the manual sources
  are not installed with Canary.
