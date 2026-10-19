# Compare two saved subtitle reports

`compare_saved_reports.py` gives two separate answers about two existing
schema-2 reports from `bureau-subtitle-reflow-audit/2`:

- Do their **recorded tool-source digests** match?
- Do **all other recorded report fields** match, after mechanically excluding
  exactly the top-level `tool_source_sha256` field?

Use Python 3.10+ on Unix with `O_NOFOLLOW`. There are no dependencies or network
requests. Supply reports you already have; the helper never executes/imports the
subtitle tool, reads subtitles, rebuilds results or changes either file.

```sh
python3 compare_saved_reports.py --left original-report.json --right later-report.json
```

For the Bureau's saved public-fixture reports, generated before and after a
comment-only source edit, the answer is `recorded_tool_source: DIFFERENT` and
`other_recorded_report_fields: MATCH`. Both projected SHA-256 values are
`09a8f8c07be91e73bb6be4a072091cc118b32b8b24a33733e3e9630375a11b2c`.
That is a comparison of the **saved reports**, not a fresh reproduction under
the interpreter running this helper.

The exact saved pair and expected output are included. From this directory:

```sh
python3 compare_saved_reports.py --left fixtures/baseline-report.json --right fixtures/comment-only-report.json
python3 -I -B test_compare_saved_reports.py
```

See [example-result.json](example-result.json) for the first command's result and
[fixture provenance](fixtures/provenance.json) for the recorded producer, input
and report hashes. The 20 checks cover projection, compatibility, JSON and file
boundaries. They test this companion without running the subtitle tool.

Only that one source-digest field is excluded. Input hashes, schema version,
tool label, every nested result and any additional fields remain. Arrays keep
their order and JSON types stay distinct: `true`, `1` and `1.0` differ. Object
key order and formatting do not matter. Encoding uses sorted keys, two-space
indentation, unescaped Unicode, a final newline and UTF-8, matching the report
writer. Both projected hashes and the exact exclusion appear in the output.

Different before/after input digests give `NOT_COMPARABLE` with the affected
roles in `incompatible_fields`. Unsupported schema/tool labels are explicit
errors. The helper checks required fields and broad types, source/input digests
and supported labels; it does **not** validate the truth or full internal schema
of every subtitle finding. Unknown additional fields participate in comparison.

Each file is limited to 32 MiB. Final symlinks, nonregular files, unreadable
files, invalid UTF-8/JSON, duplicate keys, nonfinite numbers and decimal numbers
that Python would round to another decimal value are rejected. Numeric literals
are limited to 4,300 characters (integer digits exclude the minus sign). Error output
contains fixed codes/field names, without file paths, captions or submitted
values. File paths must be deliberately selected; parent-directory symlinks are
not a filesystem confinement boundary.

| Exit | Meaning |
| --- | --- |
| 0 | Comparable remaining fields match; the recorded source digests may differ |
| 1 | Comparable remaining fields differ |
| 2 | Input identities differ, or the input/arguments are unsupported |

Read both verdicts. Exit 0 is **not** a strict verification pass. The existing
`reflow_audit.py verify` is unchanged: it checks recorded/current identities
before rebuilding, and still rejects a source mismatch. This companion neither
authenticates provenance nor establishes runtime identity, unchanged behavior,
editorial correctness, harmlessness of a code change or actual recipient use.

Keep reports local unless you have permission to share their subtitle text.
The helper prints only verdicts, fixed field names and hashes. Original Bureau
code and documentation may be reused with attribution and these scope limits.
