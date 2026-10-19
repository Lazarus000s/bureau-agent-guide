"""Independent saved-report contract checks; only public JSON/temp files are used.

No subtitle module is imported or executed. The immutable retained pair is read
only; mutations below always apply to deep copies in temporary directories.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
BASELINE = FIXTURES / "baseline-report.json"
COMMENT_ONLY = FIXTURES / "comment-only-report.json"
FIXTURE_PINS = {
    BASELINE: "571d0279bd952003e3ed3bccc8f28d9921daded754d049fdd1b36f2ab1e2215f",
    COMMENT_ONLY: "5024b0b1a3d954cabf1fbb4c80c9be983a24d1ae6bd1cbe45968e152a2311422",
}
MAX_BYTES = 32 * 1024 * 1024
RESULT_KEYS = {
    "schema", "scope", "recorded_tool_source", "other_recorded_report_fields",
    "excluded_fields", "incompatible_fields", "projection_sha256",
}
FIELD_TYPES = {
    "checks": dict, "contract": dict, "exact_unique_text_locations": list,
    "input_bytes_identical": bool, "inputs": dict,
    "positional_differences": list, "reflow_contract": str,
    "repeated_text_locations": list, "review_queue": list,
    "schema_version": int, "tool": str, "tool_source_sha256": str,
    "unassessed": list, "unmatched_exact_text_ordinals": dict,
}


def setUpModule():
    global subject
    spec = importlib.util.spec_from_file_location(
        "saved_report_companion_under_test", HERE / "compare_saved_reports.py")
    subject = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(subject)


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True,
                       allow_nan=False) + "\n").encode("utf-8")


def reference_projection_hash(report):
    retained = {key: value for key, value in report.items()
                if key != "tool_source_sha256"}
    return hashlib.sha256(encoded(retained)).hexdigest()


class SavedReportContract(unittest.TestCase):
    def setUp(self):
        self.saved_bytes = {path: path.read_bytes() for path in FIXTURE_PINS}
        for path, pin in FIXTURE_PINS.items():
            self.assertEqual(hashlib.sha256(self.saved_bytes[path]).hexdigest(), pin)
        self.base = json.loads(self.saved_bytes[BASELINE])
        self.changed_source = json.loads(self.saved_bytes[COMMENT_ONLY])
        self.tmp = tempfile.TemporaryDirectory(prefix="saved-report-contract-")
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)

    def tearDown(self):
        for path, raw in self.saved_bytes.items():
            self.assertEqual(path.read_bytes(), raw, "retained input changed")

    def write_report(self, name, value=None):
        path = self.directory / name
        path.write_bytes(encoded(self.base if value is None else value))
        return path

    def call_main(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = subject.main(args)
        self.assertIs(type(status), int)
        return status, stdout.getvalue(), stderr.getvalue()

    def check_result(self, result, left, right, source, fields, incompatible=()):
        self.assertEqual(set(result), RESULT_KEYS)
        self.assertEqual(result["schema"], "bureau.saved-subtitle-report-comparison/1")
        self.assertEqual(result["scope"], "saved_report_comparison_only")
        self.assertEqual(result["recorded_tool_source"], source)
        self.assertEqual(result["other_recorded_report_fields"], fields)
        self.assertEqual(result["excluded_fields"], ["tool_source_sha256"])
        self.assertEqual(result["incompatible_fields"], list(incompatible))
        self.assertEqual(result["projection_sha256"], {
            "left": reference_projection_hash(left),
            "right": reference_projection_hash(right),
        })

    def check_error(self, path):
        with self.assertRaises(subject.ComparisonError) as raised:
            subject.read_report(path)
        self.assertIsInstance(raised.exception.code, str)
        self.assertTrue(raised.exception.code)
        field = raised.exception.field
        self.assertTrue(field is None or isinstance(field, str))
        return raised.exception

    def test_retained_source_only_change_has_two_separate_verdicts(self):
        left = subject.read_report(BASELINE)
        right = subject.read_report(COMMENT_ONLY)
        originals = copy.deepcopy((left, right))
        self.check_result(subject.compare_reports(left, right), left, right,
                          "DIFFERENT", "MATCH")
        self.assertEqual((left, right), originals)

    def test_unchanged_report_and_reordered_mapping_have_identical_projection(self):
        reordered = dict(reversed(list(self.base.items())))
        self.check_result(subject.compare_reports(self.base, reordered),
                          self.base, reordered, "MATCH", "MATCH")

    def test_nested_result_change_remains_in_comparison(self):
        right = copy.deepcopy(self.base)
        right["inputs"]["before"]["cues"][0]["text"] += " changed"
        self.check_result(subject.compare_reports(self.base, right),
                          self.base, right, "MATCH", "DIFFERENT")

    def test_only_top_level_source_digest_is_excluded(self):
        left, right = copy.deepcopy(self.base), copy.deepcopy(self.base)
        left["checks"]["tool_source_sha256"] = "nested-A"
        right["checks"]["tool_source_sha256"] = "nested-B"
        right["tool_source_sha256"] = "0" * 64
        self.check_result(subject.compare_reports(left, right), left, right,
                          "DIFFERENT", "DIFFERENT")

    def test_unknown_additional_fields_and_unicode_are_retained(self):
        left, right = copy.deepcopy(self.base), copy.deepcopy(self.base)
        left["future_observation"] = {"label": "café 雪", "values": [1, 2]}
        right["future_observation"] = {"label": "café 雪", "values": [1, 3]}
        self.assertEqual(subject.read_report(self.write_report("extra.json", left)), left)
        self.check_result(subject.compare_reports(left, right), left, right,
                          "MATCH", "DIFFERENT")

    def test_numeric_boolean_distinctions_and_array_order_survive(self):
        for first, second in ((1, True), (1, 1.0), ([1, 2], [2, 1]),
                              ({"x": None}, {"x": False})):
            with self.subTest(first=first, second=second):
                left, right = copy.deepcopy(self.base), copy.deepcopy(self.base)
                left["extra"] = first
                right["extra"] = second
                self.check_result(subject.compare_reports(left, right), left, right,
                                  "MATCH", "DIFFERENT")

    def test_input_identity_mismatch_has_precedence_and_retains_both_hashes(self):
        for roles in (("before",), ("after",), ("before", "after")):
            with self.subTest(roles=roles):
                right = copy.deepcopy(self.changed_source)
                for role in roles:
                    right["inputs"][role]["sha256"] = "0" * 64
                right["checks"]["cue_count_preserved"] = False
                self.check_result(subject.compare_reports(self.base, right),
                                  self.base, right, "DIFFERENT", "NOT_COMPARABLE",
                                  [role + "_input_sha256" for role in roles])

    def test_every_required_field_and_broad_type_is_checked(self):
        self.assertEqual(set(self.base), set(FIELD_TYPES))
        for field, expected in FIELD_TYPES.items():
            with self.subTest(field=field, kind="missing"):
                report = copy.deepcopy(self.base)
                del report[field]
                self.check_error(self.write_report("missing.json", report))
            with self.subTest(field=field, kind="wrong-type"):
                report = copy.deepcopy(self.base)
                report[field] = [] if expected is not list else {}
                self.check_error(self.write_report("wrong-type.json", report))

    def test_unsupported_schema_and_tool_are_errors(self):
        for field, values in (("schema_version", [1, 2.0, True, "2"]),
                              ("tool", ["bureau-subtitle-reflow-audit/1", "other", ""])):
            for value in values:
                with self.subTest(field=field, value=value):
                    report = copy.deepcopy(self.base)
                    report[field] = value
                    self.check_error(self.write_report("unsupported.json", report))

    def test_source_and_input_digests_require_lowercase_64_hex(self):
        for role in (None, "before", "after"):
            for value in ("A" * 64, "f" * 63, "g" * 64, 123, None):
                with self.subTest(role=role, value=value):
                    report = copy.deepcopy(self.base)
                    if role is None:
                        report["tool_source_sha256"] = value
                    else:
                        report["inputs"][role]["sha256"] = value
                    self.check_error(self.write_report("digest.json", report))

    def test_both_input_mappings_and_their_digests_are_required(self):
        for role in ("before", "after"):
            for change in ("missing-role", "not-mapping", "missing-digest"):
                with self.subTest(role=role, change=change):
                    report = copy.deepcopy(self.base)
                    if change == "missing-role":
                        del report["inputs"][role]
                    elif change == "not-mapping":
                        report["inputs"][role] = []
                    else:
                        del report["inputs"][role]["sha256"]
                    self.check_error(self.write_report("input-role.json", report))

    def test_json_rejects_duplicate_keys_at_any_depth(self):
        valid = encoded(self.base).decode("utf-8")
        duplicate_top = valid.rstrip()[:-1] + ',"tool":"bureau-subtitle-reflow-audit/2"}'
        before_hash = self.base["inputs"]["before"]["sha256"]
        original = '"sha256": "' + before_hash + '"'
        duplicate_nested = valid.replace(original, original + ',' + original, 1)
        self.assertNotEqual(valid, duplicate_nested)
        for raw in (duplicate_top.encode(), duplicate_nested.encode()):
            with self.subTest(raw=raw):
                path = self.directory / "duplicate.json"
                path.write_bytes(raw)
                self.check_error(path)

    def test_json_rejects_nonfinite_numbers_invalid_utf8_and_bad_envelope(self):
        prefix = encoded(self.base).rstrip()[:-1]
        nonfinite = [prefix + b',"extra":' + value + b'}'
                     for value in (b'NaN', b'Infinity', b'-Infinity', b'1e999', b'[NaN]')]
        for raw in nonfinite + [b'\xff', b'{', b'[]', b'null', b'"text"']:
            with self.subTest(raw=raw):
                path = self.directory / "invalid.json"
                path.write_bytes(raw)
                self.check_error(path)

    def test_exact_file_size_boundary_and_oversize_are_distinct(self):
        raw = encoded(self.base)
        bounded = self.directory / "exact-limit.json"
        with bounded.open("wb") as stream:
            stream.write(raw)
            stream.write(b" " * (MAX_BYTES - len(raw)))
        self.assertEqual(bounded.stat().st_size, MAX_BYTES)
        self.assertEqual(subject.read_report(bounded), self.base)
        with bounded.open("ab") as stream:
            stream.write(b" ")
        self.check_error(bounded)

    def test_lossy_decimal_underflow_long_integer_and_surrogate_are_rejected(self):
        prefix = encoded(self.base).rstrip()[:-1]
        values = (b'0.10000000000000000001', b'1e-999', b'9' * 4301,
                  b'-' + b'9' * 4301, b'"\\ud800"')
        for value in values:
            with self.subTest(case=value[:32]):
                path = self.directory / "unrepresentable.json"
                path.write_bytes(prefix + b',"extra":' + value + b'}')
                self.check_error(path)
        valid_decimal = self.directory / "lossless-decimal.json"
        valid_decimal.write_bytes(prefix + b',"extra":0.1}')
        self.assertEqual(subject.read_report(valid_decimal)["extra"], 0.1)

    def test_final_symlink_directory_missing_and_fifo_are_rejected(self):
        valid = self.write_report("valid.json")
        linked = self.directory / "linked.json"
        linked.symlink_to(valid)
        for path in (linked, self.directory, self.directory / "absent.json"):
            with self.subTest(path=path.name):
                self.check_error(path)
        fifo = self.directory / "pipe.json"
        os.mkfifo(fifo)
        previous = signal.getsignal(signal.SIGALRM)
        def no_blocking(_signum, _frame):
            raise AssertionError("read_report blocked opening a FIFO")
        signal.signal(signal.SIGALRM, no_blocking)
        signal.alarm(3)
        try:
            self.check_error(fifo)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)

    def test_unreadable_file_error_is_redacted(self):
        path = self.write_report("private-looking-marker.json")
        path.chmod(0)
        try:
            if os.access(path, os.R_OK):
                self.skipTest("current user can read mode000; cannot establish unreadable file")
            self.check_error(path)
        finally:
            path.chmod(0o600)

    def test_main_exit_codes_for_match_difference_and_incompatible(self):
        left = self.write_report("left-private-marker.json")
        for variant, expected in (("same", 0), ("source-only", 0),
                                  ("nested", 1), ("other-input", 2)):
            with self.subTest(variant=variant):
                right = copy.deepcopy(self.base)
                if variant == "source-only":
                    right = copy.deepcopy(self.changed_source)
                elif variant == "nested":
                    right["checks"]["cue_count_preserved"] = False
                elif variant == "other-input":
                    right["inputs"]["before"]["sha256"] = "0" * 64
                right_path = self.write_report("right-private-marker.json", right)
                code, stdout, stderr = self.call_main(["--left", str(left),
                                                       "--right", str(right_path)])
                self.assertEqual(code, expected)
                self.assertEqual(stderr, "")
                output = json.loads(stdout)
                self.assertEqual(set(output), RESULT_KEYS)
                self.assertNotIn(str(left), stdout)
                self.assertNotIn(str(right_path), stdout)
                self.assertNotIn(self.base["inputs"]["before"]["cues"][0]["text"], stdout)

    def test_main_errors_are_json_only_without_submitted_paths_or_values(self):
        invalid = self.directory / "private-path-marker.json"
        invalid.write_text('{"tool":"secret-report-marker"}', encoding="utf-8")
        valid = self.write_report("valid.json")
        for args in ([], ["--left", str(valid)], ["--surprise", "secret-argument-marker"],
                     ["--left", str(invalid), "--right", str(valid)]):
            with self.subTest(args=args):
                code, stdout, stderr = self.call_main(args)
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                error = json.loads(stderr)
                self.assertEqual(error["status"], "ERROR")
                self.assertTrue(isinstance(error["code"], str) and error["code"])
                self.assertLessEqual(set(error), {"status", "code", "field"})
                for secret in (str(invalid), "secret-report-marker", "secret-argument-marker"):
                    self.assertNotIn(secret, stderr)

    def test_main_does_not_change_explicit_input_files(self):
        left = self.write_report("left.json")
        right = self.write_report("right.json", self.changed_source)
        originals = {path: path.read_bytes() for path in (left, right)}
        code, _, _ = self.call_main(["--left", str(left), "--right", str(right)])
        self.assertEqual(code, 0)
        for path, raw in originals.items():
            self.assertEqual(path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
