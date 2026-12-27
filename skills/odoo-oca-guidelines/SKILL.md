---
name: odoo-oca-guidelines
description: Apply OCA contribution conventions when implementing or reviewing Odoo addons in OCA repositories, including module metadata, Python and XML, tests, dependencies, translations, commits, and pull requests.
---

# Odoo OCA Guidelines

Use this skill for work in an OCA addon repository or when the user asks for OCA contribution conventions. Follow the target repository's current instructions, CI configuration, and supported Odoo branch when they refine the general OCA guide. The linked guide identifies itself as dated 2018; verify version-sensitive APIs and workflow details against the target branch instead of copying historical examples.

## Workflow

1. Identify the repository, addon, target Odoo branch, and change type. Read applicable `AGENTS.md`, `CONTRIBUTING`, addon manifest, and CI or lint configuration. This step is complete when the repository's current rules and validation commands are clear.
2. Map every changed area to the relevant checklist below. Open the [official OCA contributing guide](https://github.com/OCA/odoo-community.org/blob/master/website/Contribution/CONTRIBUTING.rst) for detailed rules or sections this summary does not cover. This step is complete when each changed file has an applicable convention.
3. Make the smallest coherent change and include compatible tests, documentation, dependency declarations, and migrations where the change requires them. This step is complete when the implementation and its supporting files express the same behavior.
4. Run the target repository's checks for the selected Odoo branch. This step is complete when the required checks pass or every unavailable or failing check is reported with its evidence.
5. Review the diff against the checklist and report the change, test evidence, and unresolved issues. Do not claim a functional test or approval that did not occur.

## Addon structure and metadata

- Follow the repository's existing addon layout. Keep Python models, controllers, hooks, tests, data, demo data, views, and translations in their established directories; separate regular data from demo data.
- Use the repository's module naming conventions. OCA guidance uses singular names, `base_` for base modules, `l10n_<country>_` for localizations, and the extended module's name as a prefix when extending it.
- Keep `__manifest__.py` focused: remove empty keys, provide the required license and images metadata, identify OCA in the author, and use the repository's OCA URL convention for `website`. Match the manifest version to the Odoo major version and the module's release version.
- For breaking changes, include the migration support and user-facing migration notes required by the target branch and repository.
- Treat generated `README.rst` files as generated when the repository builds them from `readme/` sources. Edit the source sections instead.

## Dependencies

- Declare Python and binary dependencies in `external_dependencies` in the manifest. Explain installation of additional dependencies in the addon's Installation documentation.
- Put repository Python packages in the root `requirements.txt` when that is the repository convention. Use `oca_dependencies.txt` for OCA repository dependencies when the project uses it.
- Keep dependency bounds as loose as compatibility permits. Do not add exact pins to addon dependency declarations; use a lower bound only when required features need it, and justify an upper bound with a known incompatibility.
- Verify that Python dependencies are importable and binary dependencies are on `PATH` in the supported runtime.

## Python and Odoo behavior

- Follow the project's formatter and linter, PEP 8, and PyFlakes. Group imports by standard library, third-party packages, Odoo, Odoo addon imports, and relative local imports; sort within groups.
- Prefer readable code, descriptive `snake_case` names, and short docstrings that explain purpose. Comment on non-obvious decisions. Keep model classes in `UpperCamelCase` and constants in `UPPER_SNAKE_CASE`.
- Use the Odoo ORM for normal data access so access checks and transaction behavior apply. If raw SQL is necessary, bind values as parameters and explain why the ORM cannot express the operation. Never interpolate user-controlled values into SQL or manually commit an Odoo-managed transaction.
- Keep methods consistent with Odoo field roles, such as `_compute_<field>`, `_inverse_<field>`, `_search_<field>`, `_onchange_<field>`, and `_check_<constraint>`. Use `_id` and `_ids` suffixes for relational fields.
- Handle optional external imports deliberately. Report a clear diagnostic when the dependency is unavailable and document installation; do not silently swallow exceptions.
- Check the target Odoo version before using an API or idiom. The source guide contains legacy examples; use the current branch's API and established code patterns.

## XML, JavaScript, and CSS

- Name XML IDs by model and purpose, such as `<model>_view_<type>`, `<model>_action`, or `<model>_menu`. Omit the current module prefix from IDs declared by that module. Add a `_demo` suffix to demo record IDs.
- Prefer focused view inheritance and stable XPath targets. Avoid `position="replace"`; when replacement is necessary, explain the reason in an XML comment and use a priority that avoids conflicting inheritance.
- Follow the target repository's current JavaScript lint and asset conventions. Do not commit minified third-party JavaScript libraries.
- Prefix addon CSS classes with `o_<addon_name>`, use lowercase underscore names, prefer Bootstrap classes, and avoid IDs as styling selectors.

## Tests

- Pair bug fixes with a regression test that fails before the fix. Add tests for new behavior and cover relevant branches, access boundaries, and failure paths.
- Test with the least privileged user that can perform the operation. Use fixed dates and mock external services so results are repeatable.
- Check Odoo test helpers for state shared across subtests and recordsets that retain their original user, context, or `sudo` environment.
- Run the repository's documented test command for the affected addon and Odoo branch. Keep functional test evidence separate from static review evidence.

## Commits, pull requests, and review

- Follow the repository's current commit-title rules. OCA guidance favors a concise English, present-imperative summary and a body that names the affected addon and explains why the change is needed. Keep unrelated addons or concerns in separate logical changes.
- Describe the problem, solution, and verification in a pull request. Include a demo or reproduction steps when they help reviewers validate the behavior.
- Review correctness, addon compatibility, tests, documentation, dependencies, licensing, copyright, and authorship. State whether you performed code review, functional testing, or both.
- Leave maintainer-only decisions, approvals, merges, and repository-specific release steps to authorized maintainers.

## Translations

Use the OCA translation workflow for existing `.po` files; the guide assigns their maintenance to Weblate to avoid merge conflicts. New addon contributions may include initial translation files when the target repository requests them.
