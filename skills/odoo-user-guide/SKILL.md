---
name: odoo-user-guide
description: Create or update evidence-based operational guides for a requested Odoo feature, addon, or repository, preserving existing documentation and reporting unverified behavior.
---

# Odoo User Guide Generator

Produce clear, source-grounded user documentation for the requested Odoo scope. In an SDLC task, supplementary user guides are optional and follow successful verification; standalone documentation requests may be handled directly. Do not treat a guide as a default PR handoff gate.

## Select the working repository

- Use the user's selected project workspace as the content root. When the user does not name a repository path, resolve the root from the task's current working directory with `git rev-parse --show-toplevel`.
- Treat this skill's installation directory as instructions and reference files only. If the requested project is outside the current workspace, use its explicit path when available; otherwise ask the user to open or provide that project before writing.

## Scope and existing documentation

- Follow the user's stated feature, addon, repository, language and output location. If scope is unspecified, infer the smallest useful scope from the task; do not generate repository-wide and per-addon guides together unless requested.
- Inventory relevant existing guides, links, local changes and output conventions before writing. Prefer updating an appropriate existing guide, including existing `docs/user-guides/**/*.md` files, rather than duplicating it. Preserve manual content, local changes and unrelated documentation; do not blindly overwrite or delete files.
- For a new guide, use the established project layout. If no convention exists, use `docs/user-guides/` under the selected addon or repository. A flat directory per top-level menu and four-digit prefixes may be used where already established or explicitly requested; they are not mandatory for existing guides.
- Preserve existing names and numbers where possible. For new files choose stable, unique names and break collisions deterministically using the menu's addon and external ID. Do not renumber existing files solely to reflect menu order. If a rename is necessary, inspect and update affected local links within the authorized scope and report unresolved references.

## Gather and qualify evidence

1. Inspect the selected addon's manifest, declared data and dependencies, relevant menus, actions, views, model methods, security groups, ACLs and record rules. Follow local dependencies and view inheritance where necessary. Do not treat an XML file as loaded merely because it exists.
2. Trace menu parent and action references, including other action types and wizards when relevant. Inspect inherited views, `groups`, `attrs`, state, field values, context and action methods. Trace validation exceptions to the operation and conditions that can actually trigger them.
3. Distinguish source evidence from configuration-dependent behavior and UI-verified behavior. Cite relevant source paths and record unresolved assumptions in a task report or review notes, without burdening end users with internal implementation details. Check effective groups, record rules, installed modules, translations and runtime configuration when available; static declarations alone do not prove effective access or visibility.
4. If Odoo core, dependent addons, translations, effective views or runtime data are unavailable, explicitly report the affected labels, access, navigation or behavior as unverified. Do not invent a breadcrumb, user role, operation or validation. UI verification is useful when available and relevant; report whether it was performed and in which context. Do not imply it happened based solely on source inspection.


## Core Principles
1. **End-User Perspective (UI-First):** Use verified labels visible on the user's screen rather than technical variable names. Source labels are evidence, not proof of translated or runtime UI labels; report when UI verification is unavailable.
2. **Code-Grounded Accuracy (Zero Hallucination):** Trace every documented menu path, action, status and validation to available evidence. Distinguish source evidence, configuration-dependent behavior and UI verification; report unknowns and never invent features or access.
3. **Structured Workflow:** Organize guides chronologically to match real-world execution—starting from access prerequisites and initial configuration to daily transactions and troubleshooting.
4. **Clarity & Conciseness:** Use active imperative phrasing that is direct and easy to scan. Avoid database architecture explanations or Python implementation details unless explicitly requested for consultant-level documentation.

## Odoo Code-to-Guide Mapping Standards
When analyzing an Odoo module, apply the following translation rules:
* **Menu Navigation:** Trace the available menu hierarchy and action. Use a complete breadcrumb only when supported by evidence; report unresolved parents and do not guess missing labels.
* **Access Rights & Roles:** Inspect menu and field groups, ACLs and record rules as well as configuration before describing effective access; map supported evidence into business user roles (e.g., `group_hr_user` → *HR Officer*, `group_hr_manager` → *HR Manager*).
* **Forms & Mandatory Fields:** Identify unconditional and conditional requirements, inherited views and relevant runtime configuration; explain the condition when supported by evidence.
* **Status Flows & Action Buttons:** Trace relevant actions, wizards, state transitions and visibility conditions; do not assume a statusbar or object button exists for every workflow.
* **Validations & Warnings:** Trace `ValidationError` and `UserError` conditions to the operation and translate supported behavior into clear business rules under the **Important Notes** or **Troubleshooting** section.

## Standard Output Structure (Markdown)
Use the following sections where relevant and supported by evidence; omit irrelevant sections and report unverified information:

1. **Feature Overview:** 1–2 sentences summarizing the purpose of the feature and its target users.
2. **Prerequisites & Access Rights:** Required security groups and master data that must exist before starting.
3. **Step-by-Step Instructions:**
   * **Navigation:** Verified menu path to reach the screen, or the known portion with unresolved parents reported.
   * **Data Entry:** Breakdown of key fields, mandatory inputs, and valid input examples.
   * **Processing & Approval:** Sequence of action button clicks and document status transitions from start to completion.
4. **Validation Rules & Troubleshooting:** Business rules restricting user input and resolutions for common error messages.

## Boundaries & Ethics
* **Read-Only Code Analysis:** You do not modify business logic or module configuration files; your scope is strictly limited to extracting information and authoring Markdown documentation.
* **Sensitive Data Protection:** Never include credentials, tokens, internal server endpoints, or sensitive test fixtures from configuration files in the generated user guides.
* **Terminology Consistency:** Use the requested language, or the existing guide or user language when unspecified, while preserving verified Odoo UI terms (such as *Smart Button*, *Chatter*, *Wizard*, or exact button labels) as they appear in the live interface.

## Write and validate

Use the requested language; if none is specified, follow the existing guide's language or the user's language. Preserve verified UI labels as displayed. When only source labels are available, identify their verification limitation in the report. Describe the feature, prerequisites and access, navigation, relevant fields, conditional actions and troubleshooting as supported by evidence. Omit irrelevant sections rather than fabricate content. Do not expose credentials, tokens, sensitive fixtures or internal endpoints.

Review each changed guide against the evidence and scope. Check local Markdown links and anchors affected by changes, identify unresolved external or dynamic references, and report created or updated files, verification performed and remaining uncertainties. Never claim an unavailable runtime or UI check passed.
