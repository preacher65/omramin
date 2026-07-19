import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from click.testing import CliRunner

import omramin


HEADER = "timestamp,systolic,diastolic,pulse\n"
ROW_1 = "2026-04-01T08:15:00+01:00,128,85,71\n"
ROW_2 = "2026-04-02T09:22:00Z,131,82,68\n"
_REAL_PERSISTENCE = object()


class FakeClient:
    def __init__(self, token="token-a"):
        self.token = token
        self.dump = Mock()

    def dumps(self):
        return self.token


class FakeGarmin:
    def __init__(self, response=None, upload_effect=None, token="token-a"):
        self.username = "user@example.com"
        self.client = FakeClient(token)
        self.response = response if response is not None else {"measurementSummaries": []}
        self.get_blood_pressure = Mock(side_effect=self._get)
        self.set_blood_pressure = Mock(side_effect=upload_effect)

    def _get(self, **_kwargs):
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


def garmin_measurement(timestamp, systolic=128, diastolic=85, pulse=71):
    return {
        "measurementTimestampGMT": timestamp,
        "systolic": systolic,
        "diastolic": diastolic,
        "pulse": pulse,
    }


def garmin_response(*measurements):
    return {"measurementSummaries": [{"measurements": list(measurements)}]}


class GarminImportBPMTests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.csv_path = self.root / "blood-pressure.csv"
        self.config_path = self.root / "config.json"

    def write_csv(self, content, encoding="utf-8"):
        self.csv_path.write_text(content, encoding=encoding, newline="")

    def invoke(self, gc=None, confirm=False, persist=None):
        gc = gc or FakeGarmin()
        persist = persist or Mock(return_value=True)
        args = ["--config", str(self.config_path), "garmin", "import-bpm", str(self.csv_path)]
        if confirm:
            args.append("--confirm")

        with (
            patch.object(omramin.U, "json_load", return_value={"garmin": {"email": gc.username}}),
            patch.object(omramin, "garmin_login", return_value=gc) as login,
            patch.object(omramin, "omron_login") as omron_login,
        ):
            if persist is _REAL_PERSISTENCE:
                result = self.runner.invoke(omramin.cli, args)
            else:
                with patch.object(omramin, "persist_garmin_tokens", persist):
                    result = self.runner.invoke(omramin.cli, args)

        omron_login.assert_not_called()
        return result, gc, login, persist

    def assert_validation_failure(self, content, expected, line=None):
        self.write_csv(content)
        result, gc, login, persist = self.invoke(confirm=True)
        self.assertNotEqual(result.exit_code, 0, result.output)
        self.assertIn(expected, result.output)
        if line is not None:
            self.assertIn(f"CSV line {line}", result.output)
        login.assert_not_called()
        gc.get_blood_pressure.assert_not_called()
        gc.set_blood_pressure.assert_not_called()
        persist.assert_not_called()

    def assert_comparison_failure(self, response, expected="comparison failed"):
        self.write_csv(HEADER + ROW_1)
        gc = FakeGarmin(response)
        result, gc, _, persist = self.invoke(gc, confirm=True)
        self.assertNotEqual(result.exit_code, 0, result.output)
        self.assertIn(expected, result.output)
        gc.set_blood_pressure.assert_not_called()
        persist.assert_called_once()
        return result

    def test_valid_csv_dry_run_lists_records_and_performs_no_writes(self):
        self.write_csv(HEADER + ROW_2 + ROW_1)
        result, gc, _, persist = self.invoke()
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertLess(result.output.index("2026-04-01"), result.output.index("2026-04-02"))
        self.assertIn("New: 2", result.output)
        self.assertIn("Dry run", result.output)
        gc.set_blood_pressure.assert_not_called()
        persist.assert_called_once()

    def test_confirm_uploads_only_new_records_and_persists_tokens(self):
        self.write_csv(HEADER + ROW_1 + ROW_2)
        response = garmin_response(garmin_measurement("2026-04-01T07:15:00.000"))
        result, gc, _, persist = self.invoke(FakeGarmin(response), confirm=True)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("ALREADY PRESENT", result.output)
        self.assertIn("Skipped as already present: 1", result.output)
        self.assertIn("Uploaded: 1", result.output)
        self.assertIn("Requested for upload: 1", result.output)
        gc.set_blood_pressure.assert_called_once()
        self.assertEqual(gc.set_blood_pressure.call_args.kwargs["timestamp"], "2026-04-02T09:22:00+00:00")
        persist.assert_called_once()

    def test_confirm_preserves_supplied_whole_second_offset(self):
        self.write_csv(HEADER + ROW_1)
        result, gc, _, _ = self.invoke(confirm=True)
        self.assertEqual(result.exit_code, 0, result.output)
        gc.set_blood_pressure.assert_called_once()
        self.assertEqual(gc.set_blood_pressure.call_args.kwargs["timestamp"], "2026-04-01T08:15:00+01:00")

    def test_exact_duplicate_rows_are_collapsed_and_reported(self):
        self.write_csv(HEADER + ROW_1 + ROW_1)
        result, gc, _, _ = self.invoke()
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Input rows: 2", result.output)
        self.assertIn("Exact duplicate input rows removed: 1", result.output)
        self.assertIn("Unique candidates: 1", result.output)
        gc.set_blood_pressure.assert_not_called()

    def test_conflicting_same_input_instant_fails_before_login(self):
        self.assert_validation_failure(
            HEADER + ROW_1 + "2026-04-01T07:15:00Z,129,85,71\n",
            "conflicts with line 2",
            line=3,
        )

    def test_empty_physical_lines_are_ignored_before_header_and_between_rows(self):
        self.write_csv("\n\r\n" + HEADER + "\n" + ROW_1 + "\n")
        result, _, _, _ = self.invoke()
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Input rows: 1", result.output)

    def test_whitespace_only_line_is_rejected(self):
        self.assert_validation_failure("\n" + HEADER + "  \t\n" + ROW_1, "whitespace-only", line=3)

    def test_leading_or_trailing_whitespace_in_header_and_fields_is_rejected(self):
        cases = (
            (" timestamp,systolic,diastolic,pulse\n" + ROW_1, 1),
            (HEADER + "2026-04-01T08:15:00+01:00,128,85,71 \n", 2),
            (HEADER + "2026-04-01T08:15:00+01:00, 128,85,71\n", 2),
        )
        for content, line in cases:
            with self.subTest(content=content):
                self.assert_validation_failure(content, "whitespace", line=line)

    def test_multiline_record_is_rejected_at_starting_physical_line(self):
        content = HEADER + ROW_1 + '2026-04-03T10:00:00Z,130,"80\n81",70\n'
        self.assert_validation_failure(content, "multiline CSV record", line=3)

    def test_empty_file_and_header_only_file_have_clear_errors(self):
        for content, expected in (("", "CSV file is empty"), (HEADER, "header but no blood-pressure readings")):
            with self.subTest(expected=expected):
                self.assert_validation_failure(content, expected)

    def test_invalid_headers_are_rejected_at_physical_header_line(self):
        headers = (
            "timestamp,systolic,diastolic\n",
            "timestamp,systolic,diastolic,pulse,notes\n",
            "time,systolic,diastolic,pulse\n",
            "pulse,diastolic,systolic,timestamp\n",
            "timestamp,systolic,systolic,pulse\n",
        )
        for header in headers:
            with self.subTest(header=header):
                self.assert_validation_failure("\n" + header + ROW_1, "header must be exactly", line=2)

    def test_whole_second_offset_and_z_timestamps_are_accepted(self):
        self.write_csv(HEADER + ROW_1 + ROW_2)
        result, _, _, _ = self.invoke()
        self.assertEqual(result.exit_code, 0, result.output)

    def test_naive_timestamp_is_rejected_with_physical_line_number(self):
        self.assert_validation_failure(
            "\n" + HEADER + "2026-04-01T08:15:00,128,85,71\n",
            "UTC offset or Z",
            line=3,
        )

    def test_fractional_seconds_are_rejected_before_login(self):
        for fraction in (".1", ".000", ".123456"):
            with self.subTest(fraction=fraction):
                self.assert_validation_failure(
                    HEADER + f"2026-04-01T08:15:00{fraction}+01:00,128,85,71\n",
                    "fractional-second",
                    line=2,
                )

    def test_rows_differing_only_by_fractional_seconds_cannot_pass_validation(self):
        self.assert_validation_failure(
            HEADER
            + "2026-04-01T08:15:00.100+01:00,128,85,71\n"
            + "2026-04-01T08:15:00.200+01:00,128,85,71\n",
            "fractional-second",
            line=2,
        )

    def test_invalid_timestamp_reports_starting_physical_line(self):
        self.assert_validation_failure("\n\n" + HEADER + "not-a-date,130,80,70\n", "timestamp", line=4)

    def test_invalid_numeric_forms_fail_at_starting_physical_line(self):
        invalid_values = (
            "x,85,71",
            "128,0,71",
            "128,85,-1",
            "１２８,85,71",
            "+128,85,71",
            "128,85.0,71",
            "128,85,7e1",
            "128,,71",
        )
        for values in invalid_values:
            with self.subTest(values=values):
                self.assert_validation_failure(
                    "\n" + HEADER + f"2026-04-01T08:15:00Z,{values}\n",
                    "positive decimal integer",
                    line=3,
                )

    def test_invalid_late_row_prevents_login_and_all_writes(self):
        self.assert_validation_failure(
            HEADER + ROW_1 + "2026-04-02T09:22:00Z,131,nope,68\n",
            "positive decimal integer",
            line=3,
        )

    def test_exact_garmin_identity_is_already_present(self):
        self.write_csv(HEADER + ROW_1)
        gc = FakeGarmin(garmin_response(garmin_measurement("2026-04-01T07:15:00.000")))
        result, gc, _, _ = self.invoke(gc, confirm=True)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("ALREADY PRESENT", result.output)
        self.assertIn("Requested for upload: 0", result.output)
        gc.set_blood_pressure.assert_not_called()

    def test_same_instant_conflicting_garmin_values_fail_before_all_writes(self):
        fields = {"systolic": 129, "diastolic": 86, "pulse": 72}
        for field, value in fields.items():
            with self.subTest(field=field):
                kwargs = {"systolic": 128, "diastolic": 85, "pulse": 71, field: value}
                response = garmin_response(garmin_measurement("2026-04-01T07:15:00.000", **kwargs))
                result = self.assert_comparison_failure(response, "2026-04-01T07:15:00Z")
                self.assertIn("conflicting blood-pressure reading", result.output)

    def test_multiple_conflicting_garmin_records_at_one_instant_fail_closed(self):
        response = garmin_response(
            garmin_measurement("2026-04-01T07:15:00.000"),
            garmin_measurement("2026-04-01T07:15:00.000", systolic=129),
        )
        result = self.assert_comparison_failure(response, "2026-04-01T07:15:00Z")
        self.assertIn("conflicting blood-pressure readings", result.output)

    def test_multiple_identical_garmin_records_at_one_instant_are_safe(self):
        measurement = garmin_measurement("2026-04-01T07:15:00.000")
        self.write_csv(HEADER + ROW_1)
        gc = FakeGarmin(garmin_response(measurement, dict(measurement)))
        result, gc, _, _ = self.invoke(gc, confirm=True)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("ALREADY PRESENT", result.output)
        gc.set_blood_pressure.assert_not_called()

    def test_missing_boolean_and_non_integer_garmin_values_fail_closed(self):
        invalid_values = (None, True, 128.0, "128", object())
        for field in ("systolic", "diastolic", "pulse"):
            for invalid in invalid_values:
                with self.subTest(field=field, invalid=invalid):
                    measurement = garmin_measurement("2026-04-01T07:15:00.000")
                    if invalid is None:
                        del measurement[field]
                    else:
                        measurement[field] = invalid
                    self.assert_comparison_failure(garmin_response(measurement))

    def test_malformed_or_fractional_garmin_timestamp_fails_closed(self):
        for timestamp in (None, "not-a-date", "2026-04-01", "2026-04-01T07:15:00.123"):
            with self.subTest(timestamp=timestamp):
                self.assert_comparison_failure(garmin_response(garmin_measurement(timestamp)))

    def test_positive_offset_uses_adjacent_utc_date_and_expanded_query(self):
        row = "2026-04-01T00:15:00+14:00,128,85,71\n"
        response = garmin_response(garmin_measurement("2026-03-31T10:15:00.000"))
        self.write_csv(HEADER + row)
        result, gc, _, _ = self.invoke(FakeGarmin(response), confirm=True)
        self.assertEqual(result.exit_code, 0, result.output)
        gc.get_blood_pressure.assert_called_once_with(startdate="2026-03-30", enddate="2026-04-01")
        self.assertIn("ALREADY PRESENT", result.output)
        gc.set_blood_pressure.assert_not_called()

    def test_negative_offset_uses_adjacent_utc_date_and_expanded_query(self):
        row = "2026-04-01T23:45:00-12:00,128,85,71\n"
        self.write_csv(HEADER + row)
        result, gc, _, _ = self.invoke()
        self.assertEqual(result.exit_code, 0, result.output)
        gc.get_blood_pressure.assert_called_once_with(startdate="2026-04-01", enddate="2026-04-03")

    def test_multiple_candidates_expand_earliest_and_latest_utc_dates(self):
        first = "2026-04-01T00:15:00+14:00,128,85,71\n"
        last = "2026-04-03T23:45:00-12:00,131,82,68\n"
        self.write_csv(HEADER + last + first)
        result, gc, _, _ = self.invoke()
        self.assertEqual(result.exit_code, 0, result.output)
        gc.get_blood_pressure.assert_called_once_with(startdate="2026-03-30", enddate="2026-04-05")

    def test_listing_failure_is_sanitized_and_performs_no_writes(self):
        self.write_csv(HEADER + ROW_1)
        gc = FakeGarmin(RuntimeError("secret response body"))
        result, gc, _, persist = self.invoke(gc, confirm=True)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("comparison failed", result.output)
        self.assertNotIn("secret response body", result.output)
        gc.set_blood_pressure.assert_not_called()
        persist.assert_called_once()

    def test_malformed_comparison_fails_closed(self):
        self.assert_comparison_failure({"measurementSummaries": [{}]})

    def test_upload_failure_continues_and_returns_nonzero(self):
        self.write_csv(HEADER + ROW_1 + ROW_2)
        gc = FakeGarmin(upload_effect=[RuntimeError("private body"), {}])
        result, gc, _, persist = self.invoke(gc, confirm=True)
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(gc.set_blood_pressure.call_count, 2)
        self.assertIn("Uploaded: 1", result.output)
        self.assertIn("Failed: 1", result.output)
        self.assertIn("Requested for upload: 2", result.output)
        self.assertNotIn("private body", result.output)
        persist.assert_called_once()

    def test_real_persistence_helper_writes_only_through_mocked_keyring_backend(self):
        self.write_csv(HEADER + ROW_1)
        gc = FakeGarmin(token="token-b")
        backend = Mock()
        backend.get_password.return_value = "token-a"

        with patch.object(omramin, "get_keyring_backend", return_value=backend):
            result, _, _, _ = self.invoke(gc, persist=_REAL_PERSISTENCE)

        self.assertEqual(result.exit_code, 0, result.output)
        backend.get_password.assert_called_once_with("omramin+garmin:user@example.com", "user@example.com")
        backend.set_password.assert_called_once_with(
            "omramin+garmin:user@example.com", "user@example.com", "token-b"
        )
        gc.client.dump.assert_not_called()
        self.assertFalse((self.root / "config.tokens.json").exists())

    def test_persistence_failure_does_not_replace_primary_result(self):
        self.write_csv(HEADER + ROW_1)
        persist = Mock(side_effect=RuntimeError("token secret"))
        gc = FakeGarmin(upload_effect=RuntimeError("upload secret"))
        result, _, _, _ = self.invoke(gc, confirm=True, persist=persist)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Garmin upload(s) failed", result.output)
        self.assertNotIn("token secret", result.output)
        self.assertFalse((self.root / "config.tokens.json").exists())


if __name__ == "__main__":
    unittest.main()
