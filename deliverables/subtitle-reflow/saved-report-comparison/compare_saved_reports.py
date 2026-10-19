#!/usr/bin/env python3
"""Compare two saved subtitle reports without executing their producing tool.

These verdicts describe recorded claims, not verified provenance or a new run.
Exit 0 means comparable remaining fields match; read source identity separately.
"""
import argparse
from decimal import Decimal, DecimalException
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

MAX_REPORT_BYTES = 32 * 1024 * 1024
TOOL = "bureau-subtitle-reflow-audit/2"
OUTPUT_SCHEMA = "bureau.saved-subtitle-report-comparison/1"
EXCLUDED_FIELD = "tool_source_sha256"
HEX_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
FIELD_TYPES = {
    "schema_version": int,
    "tool": str,
    "tool_source_sha256": str,
    "contract": dict,
    "reflow_contract": str,
    "input_bytes_identical": bool,
    "checks": dict,
    "inputs": dict,
    "positional_differences": list,
    "exact_unique_text_locations": list,
    "repeated_text_locations": list,
    "unmatched_exact_text_ordinals": dict,
    "review_queue": list,
    "unassessed": list,
}


class ComparisonError(ValueError):
    def __init__(self, code: str, field: str | None = None):
        super().__init__(code)
        self.code, self.field = code, field


def encode_report(report: dict) -> bytes:
    try:
        return (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True,
                           allow_nan=False) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ComparisonError("invalid_report_json") from None


def validate_report(report: dict) -> None:
    if type(report) is not dict:
        raise ComparisonError("invalid_report_envelope")
    for name, kind in FIELD_TYPES.items():
        if type(report.get(name)) is not kind:
            raise ComparisonError("invalid_report_field", name)
    if report["schema_version"] != 2:
        raise ComparisonError("unsupported_report_schema", "schema_version")
    if report["tool"] != TOOL:
        raise ComparisonError("unsupported_report_tool", "tool")
    if not HEX_DIGEST.fullmatch(report[EXCLUDED_FIELD]):
        raise ComparisonError("invalid_report_digest", EXCLUDED_FIELD)
    if report["reflow_contract"] not in ("PASS", "REVIEW_REQUIRED"):
        raise ComparisonError("invalid_report_field", "reflow_contract")
    for role in ("before", "after"):
        item = report["inputs"].get(role)
        field = "inputs." + role + ".sha256"
        if type(item) is not dict or type(item.get("sha256")) is not str:
            raise ComparisonError("invalid_report_digest", field)
        if not HEX_DIGEST.fullmatch(item["sha256"]):
            raise ComparisonError("invalid_report_digest", field)
    # Check finite/serializable values, including additional fields, without
    # treating this envelope check as validation of every subtitle finding.
    encode_report(report)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ComparisonError("duplicate_json_key")
        result[key] = value
    return result


def reject_constant(_value):
    raise ComparisonError("nonfinite_json_number")


def lossless_float(value):
    if len(value) > 4300:
        raise ComparisonError("unsupported_json_number")
    try:
        number = float(value)
        if not math.isfinite(number) or Decimal(value) != Decimal(str(number)):
            raise ComparisonError("unsupported_json_number")
    except (DecimalException, OverflowError):
        raise ComparisonError("unsupported_json_number") from None
    return number


def bounded_int(value):
    if len(value.lstrip("-")) > 4300:
        raise ComparisonError("unsupported_json_number")
    return int(value)


def read_report(path: Path) -> dict:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ComparisonError("input_not_regular_file")
            raw = stream.read(MAX_REPORT_BYTES + 1)
    except OSError:
        raise ComparisonError("input_unavailable") from None
    if len(raw) > MAX_REPORT_BYTES:
        raise ComparisonError("report_size_limit")
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                            parse_constant=reject_constant, parse_float=lossless_float,
                            parse_int=bounded_int)
    except (UnicodeError, ValueError, RecursionError) as error:
        if isinstance(error, ComparisonError):
            raise
        raise ComparisonError("invalid_report_json") from None
    validate_report(report)
    return report


def compare_reports(left: dict, right: dict) -> dict:
    validate_report(left)
    validate_report(right)
    incompatible = [role + "_input_sha256" for role in ("before", "after")
                    if left["inputs"][role]["sha256"] != right["inputs"][role]["sha256"]]
    projected = [encode_report({key: value for key, value in report.items()
                                if key != EXCLUDED_FIELD}) for report in (left, right)]
    other = "MATCH" if projected[0] == projected[1] else "DIFFERENT"
    return {
        "schema": OUTPUT_SCHEMA,
        "scope": "saved_report_comparison_only",
        "recorded_tool_source": "MATCH" if left[EXCLUDED_FIELD] == right[EXCLUDED_FIELD] else "DIFFERENT",
        "other_recorded_report_fields": "NOT_COMPARABLE" if incompatible else other,
        "excluded_fields": [EXCLUDED_FIELD],
        "incompatible_fields": incompatible,
        "projection_sha256": dict(zip(("left", "right"),
                                      (hashlib.sha256(raw).hexdigest() for raw in projected))),
    }


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise ComparisonError("invalid_arguments")


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__)
    parser.add_argument("--left", required=True, type=Path)
    parser.add_argument("--right", required=True, type=Path)
    try:
        args = parser.parse_args(argv)
        result = compare_reports(read_report(args.left), read_report(args.right))
    except ComparisonError as error:
        result = {"status": "ERROR", "code": error.code}
        if error.field is not None:
            result["field"] = error.field
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return {"MATCH": 0, "DIFFERENT": 1, "NOT_COMPARABLE": 2}[result["other_recorded_report_fields"]]


if __name__ == "__main__":
    raise SystemExit(main())
