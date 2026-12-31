# jira-field-drift

Detect breaking changes in Jira field metadata before they break dbt models, dashboards, or warehouse pipelines.

Jira administrators can rename, remove, or change the type of a custom field. Those configuration changes can silently invalidate downstream data assumptions. `jira-field-drift` stores a minimal snapshot of field metadata and compares it with a later snapshot.

## What it detects

- removed fields — **breaking**
- field type changes — **breaking**
- array item type changes, such as a multi-select of options becoming a list of strings — **breaking**
- custom type changes — **breaking**
- removed select-list options — **breaking**
- removed field contexts — **breaking**
- field renames — warning
- field key changes — warning
- renamed or disabled select-list options — warning
- new fields — informational
- lock state changes (a field becoming managed by Jira or an app, or being released) — informational
- new or re-enabled options, and new or renamed contexts — informational

Array item type, key, lock state, contexts and options are only compared when both snapshots recorded them, so a snapshot taken by an older release, or without contexts, does not produce false drift. Contexts and options are matched by their Jira IDs, so a renamed option is reported as a rename rather than as a removal plus an addition. Child options of cascading selects are shown with their parent, for example `EMEA / France`.

It reads field metadata only. It never fetches Jira issues, comments, attachments, or user data.

## Quick start: try it without Jira

Clone the repository and install the project into a virtual environment:

```bash
git clone https://github.com/asharma3227/jira-field-drift.git
cd jira-field-drift
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

Then run the synthetic example. It needs no Jira account or credentials:

```bash
jira-field-drift check examples/baseline-fields.json examples/current-fields.json
```

Expected result:

```text
INFO     customfield_10003: added: Risk score
BREAKING customfield_10001: type changed from option to array
WARNING  customfield_10002: renamed from Data domain to Data product
BREAKING customfield_10002: option removed: Legacy (context: Default Configuration Scheme for Data domain)
INFO     customfield_10002: option added: Support (context: Default Configuration Scheme for Data domain)
WARNING  customfield_10002: option renamed from Sales to Sales and Marketing (context: Default Configuration Scheme for Data domain)
WARNING  customfield_10002: option disabled: Operations (context: Default Configuration Scheme for Data domain)
Summary: 2 breaking, 3 warning, 2 info
```

The command returns exit code `2` when breaking drift is detected. This is deliberate: a CI job can fail before an incompatible Jira schema reaches a warehouse or dashboard.

## Installation

```bash
pip install jira-field-drift
```

The PyPI package will be available after the first package release. Until then, install directly from GitHub:

```bash
pip install 'git+https://github.com/asharma3227/jira-field-drift.git'
```

## Capture a Jira Cloud snapshot

Create a Jira API token and provide it through environment variables. Do not commit the token or snapshots from an internal Jira site.

```bash
export JIRA_BASE_URL="https://your-site.atlassian.net"
export JIRA_EMAIL="you@example.com"
read -s "JIRA_API_TOKEN?Paste Jira API token: "
export JIRA_API_TOKEN
echo

jira-field-drift snapshot --output jira-fields-baseline.json
```

To also capture custom field contexts and their select-list options, add `--include-options`:

```bash
jira-field-drift snapshot --include-options --output jira-fields-baseline.json
```

This reads `GET /rest/api/3/field/{fieldId}/context` for every custom field, and `GET /rest/api/3/field/{fieldId}/context/{contextId}/option` for every context of a select list, multi-select, radio button, checkbox or cascading select field, following pagination. That is at least one extra request per custom field, so it takes longer on large sites, and Jira only allows it for accounts with the Administer Jira global permission. A field for which Jira answers `404` when its contexts or options are read (for example, a context deleted while the snapshot runs) is saved without contexts and skipped by context comparisons. Capture the baseline and later snapshots the same way, because contexts are only compared when both snapshots include them.

`JIRA_BASE_URL` must start with `https://`; the CLI refuses plain HTTP because the API token is sent with every request.

Rate-limited (`429`) and temporarily failing (`500`, `502`, `503`, `504`) requests, requests that get no response within 30 seconds, and dropped connections are retried up to three times. The CLI waits for the `Retry-After` header when Jira sends one, and otherwise backs off for 1, 2 and 4 seconds; if Jira asks for a wait longer than 60 seconds the command stops with an error instead.

The command calls Jira Cloud's `GET /rest/api/3/field` endpoint and persists only these fields: ID, name, schema type, array item type, custom type, custom ID, key, and lock state; with `--include-options` it adds context IDs and names, and option IDs, values, disabled flags and parent option IDs. Jira returns fields visible to the authenticated user; use a consistent service account for meaningful comparisons. See the [Atlassian API documentation](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-fields/).

Snapshots are written in format version 2. Version 1 snapshots, written by earlier versions of jira-field-drift, can still be used as a baseline. In version 2 a field may also carry a `contexts` array holding each context's ID and name and its options' ID, value, disabled flag and parent option ID, as in the files under `examples/`. A field without `contexts` was captured without context data.

## Compare snapshots

```bash
jira-field-drift check jira-fields-baseline.json jira-fields-current.json
echo $? # 0: no breaking changes; 2: breaking changes found; 1: the check could not run (including invalid arguments)
```

To compare a baseline with Jira as it is now, without writing a current snapshot to disk, use `--live` instead of a second file. It reads the same `JIRA_*` environment variables as `snapshot`, and fetches contexts and options too when the baseline includes them (which needs the Administer Jira permission):

```bash
jira-field-drift check jira-fields-baseline.json --live
```

Renames are warnings because Jira keeps the field ID, but they still break anything that refers to a field by its display name, such as JQL filters, dashboards or column mappings. To fail on warnings as well, use `--fail-on warning`:

```bash
jira-field-drift check baseline.json current.json --fail-on warning
```

`--fail-on` accepts `breaking` (the default) or `warning`. Informational changes such as new fields never fail the check.

### Watch only the fields you depend on

A large site has hundreds of fields, and most of them are irrelevant to a given pipeline. List the fields your models read in a text file, one field ID or name per line, and pass it with `--watch`. Names are matched case-insensitively against both snapshots, so a watched field is still followed after a rename; blank lines and lines starting with `#` are ignored.

```text
# fields used by the warehouse
customfield_10001
Data product
```

```bash
jira-field-drift check baseline.json current.json --watch warehouse-fields.txt
```

Only changes to watched fields are reported or affect the exit code. Entries that match no field in either snapshot are listed in a warning on stderr, because they usually mean a typo.

### Accept drift that has been reviewed

Once a change has been handled downstream, list it in an accepted-drift file so later checks stop failing on it while still catching anything new. Each entry needs `field_id` and `kind` (see the JSON report below) and may add `context_id`, `option_id`, `before` and `after` to pin the exact change; an entry only suppresses changes that match every value it gives. `reason` is free text for reviewers and is ignored when matching. See [`examples/accepted-drift.json`](examples/accepted-drift.json):

```json
{
  "accepted": [
    {
      "field_id": "customfield_10002",
      "kind": "renamed",
      "before": "Data domain",
      "after": "Data product",
      "reason": "Renamed with the data product rollout; dashboards updated"
    }
  ]
}
```

```bash
jira-field-drift check examples/baseline-fields.json examples/current-fields.json --accept examples/accepted-drift.json
```

Accepted changes are left out of the report and the exit code, and counted instead (`Accepted: 2 reviewed changes not shown`). Entries that no longer match any change are listed in a warning on stderr so the file can be kept tidy. `--accept` and `--watch` can be combined.

### Output formats

Use `--format json` to integrate with CI or an orchestration system:

```bash
jira-field-drift check baseline.json current.json --format json
```

The report contains per-severity counts and one entry per change; changes suppressed by `--accept` are listed separately under `accepted` and counted in `summary.accepted`. `kind` identifies the rule that matched, and `before`/`after` hold the compared values, so tools do not need to parse `message`. For the examples, the report starts like this (abridged to two of the seven changes):

```json
{
  "summary": {"breaking": 2, "warning": 3, "info": 2, "total": 7, "accepted": 0},
  "changes": [
    {
      "severity": "breaking",
      "field_id": "customfield_10001",
      "message": "type changed from option to array",
      "kind": "type_changed",
      "field_name": "Customer tier",
      "before": "option",
      "after": "array",
      "context_id": null,
      "option_id": null
    },
    {
      "severity": "breaking",
      "field_id": "customfield_10002",
      "message": "option removed: Legacy (context: Default Configuration Scheme for Data domain)",
      "kind": "option_removed",
      "field_name": "Data product",
      "before": "Legacy",
      "after": null,
      "context_id": "10201",
      "option_id": "10112"
    }
  ],
  "accepted": []
}
```

`kind` is one of `field_removed`, `field_added`, `type_changed`, `item_type_changed`, `custom_type_changed`, `renamed`, `key_changed`, `lock_changed`, `context_removed`, `context_added`, `context_renamed`, `option_removed`, `option_added`, `option_renamed`, `option_disabled` or `option_enabled`. `field_name` is the current name, or the last known name for a removed field. `context_id` and `option_id` identify the context and option for context and option changes and are `null` otherwise.

Use `--format markdown` for a table that reads well in a pull request comment or a CI job summary, with the most severe changes first. In GitHub Actions:

```bash
jira-field-drift check baseline.json current.json --format markdown >> "$GITHUB_STEP_SUMMARY"
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Run the test suite with:

```bash
pytest
```

## Privacy and security

- The CLI reads configuration from environment variables, never command-line arguments.
- API tokens are never written to snapshots or output, and are only ever sent over HTTPS to `JIRA_BASE_URL`. Redirects are reported as errors rather than followed, so the token cannot be forwarded to another host.
- Snapshot files named `jira-fields*.json`, as in the commands above, are ignored by Git by default; only the synthetic examples are tracked. Use that naming (or add your own pattern to `.gitignore`) for real snapshots.
- A snapshot may contain internal field names. Review it before sharing or committing it.
- `check --live` keeps Jira's current configuration in memory, so only the reviewed baseline needs to be stored.

## Scope

jira-field-drift inspects field-level metadata and, when a snapshot includes them, custom field contexts and their select-list options. It does not inspect which projects or issue types a context applies to, screen mappings, or issue data.

## License

MIT. Copyright 2026 A Sharma 32.
