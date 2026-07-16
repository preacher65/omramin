import unittest
from unittest.mock import Mock, call, patch

from click.testing import CliRunner

import omramin


_UNSET = object()


class FakeClient:
    def __init__(self, token="token-a"):
        self.token = token
        self.dump = Mock()

    def dumps(self):
        return self.token


class FakeGarmin:
    def __init__(self, records=None, response=_UNSET):
        self.username = "user@example.com"
        self.client = FakeClient()
        if response is _UNSET:
            response = {"measurementSummaries": [{"measurements": records or []}]}
        self.get_blood_pressure = Mock(return_value=response)
        self.delete_blood_pressure = Mock(return_value={})


class GarminDeleteBpmCommandTests(unittest.TestCase):
    CONFIG_PATH = "config.json"
    START = "2026-04-01"
    END = "2026-07-13"
    SAFE_FAILURE = "Unable to safely retrieve Garmin blood-pressure records; nothing was deleted."

    @staticmethod
    def _record(version, timestamp, systolic=120, diastolic=80, pulse=60):
        return {
            "version": version,
            "measurementTimestampLocal": timestamp,
            "measurementTimestampGMT": timestamp,
            "systolic": systolic,
            "diastolic": diastolic,
            "pulse": pulse,
        }

    def _args(self, *extra):
        return [
            "--config",
            self.CONFIG_PATH,
            "garmin",
            "delete-bpm",
            "--from",
            self.START,
            "--to",
            self.END,
            *extra,
        ]

    def _invoke(self, gc, *extra):
        with (
            patch.object(omramin, "garmin_login", return_value=gc),
            patch.object(omramin, "persist_garmin_tokens") as persist_tokens,
        ):
            result = CliRunner().invoke(omramin.cli, self._args(*extra))
        return result, persist_tokens

    def _assert_unsafe_response(self, response):
        gc = FakeGarmin(response=response)

        result, persist_tokens = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(self.SAFE_FAILURE, result.output)
        gc.delete_blood_pressure.assert_not_called()
        persist_tokens.assert_called_once_with(self.CONFIG_PATH, gc.username, gc)

    def test_dry_run_lists_records_and_does_not_delete(self):
        gc = FakeGarmin(
            [
                self._record("one", "2026-04-01T08:15:00", 121, 81, 61),
                self._record("two", "2026-07-13T19:45:00", 122, 82, 62),
            ]
        )

        result, persist_tokens = self._invoke(gc)

        self.assertEqual(result.exit_code, 0, result.output)
        gc.get_blood_pressure.assert_called_once_with(startdate=self.START, enddate=self.END)
        gc.delete_blood_pressure.assert_not_called()
        self.assertIn("2026-04-01T08:15:00 | systolic=121 | diastolic=81 | pulse=61", result.output)
        self.assertIn("2026-07-13T19:45:00 | systolic=122 | diastolic=82 | pulse=62", result.output)
        self.assertIn("Dry run: 2 Garmin blood-pressure record(s) found; nothing was deleted.", result.output)
        persist_tokens.assert_called_once_with(self.CONFIG_PATH, gc.username, gc)

    def test_confirm_deletes_exactly_the_fetched_records(self):
        gc = FakeGarmin(
            [
                self._record("one", "2026-04-02T08:15:00"),
                self._record("two", "2026-07-12T19:45:00"),
            ]
        )

        result, persist_tokens = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            gc.delete_blood_pressure.call_args_list,
            [
                call(version="one", cdate="2026-04-02"),
                call(version="two", cdate="2026-07-12"),
            ],
        )
        self.assertIn("Deletion summary: requested=2, deleted=2, failed=0", result.output)
        persist_tokens.assert_called_once_with(self.CONFIG_PATH, gc.username, gc)

    def test_positive_integer_version_is_listed_and_deleted_as_decimal_string(self):
        gc = FakeGarmin([self._record(123, "2026-04-02T08:15:00")])

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("2026-04-02T08:15:00", result.output)
        gc.delete_blood_pressure.assert_called_once_with(version="123", cdate="2026-04-02")

    def test_millisecond_timestamp_is_displayed_and_used_for_deletion_date(self):
        gc = FakeGarmin([self._record("one", "2026-04-02T08:15:00.123")])

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("2026-04-02T08:15:00.123", result.output)
        gc.delete_blood_pressure.assert_called_once_with(version="one", cdate="2026-04-02")

    def test_boundaries_are_inclusive_and_outside_records_are_excluded(self):
        gc = FakeGarmin(
            [
                self._record("before", "2026-03-31T23:59:59"),
                self._record("start", "2026-04-01T00:00:00"),
                self._record("end", "2026-07-13T23:59:59"),
                self._record("after", "2026-07-14T00:00:00"),
            ]
        )

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            gc.delete_blood_pressure.call_args_list,
            [
                call(version="start", cdate=self.START),
                call(version="end", cdate=self.END),
            ],
        )
        self.assertIn("Deletion summary: requested=2, deleted=2, failed=0", result.output)

    def test_duplicate_version_across_summaries_is_displayed_and_deleted_once(self):
        response = {
            "measurementSummaries": [
                {"measurements": [self._record("duplicate", "2026-04-02T08:15:00")]},
                {"measurements": [self._record("duplicate", "2026-04-02T09:15:00")]},
            ]
        }
        gc = FakeGarmin(response=response)

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        gc.delete_blood_pressure.assert_called_once_with(version="duplicate", cdate="2026-04-02")
        self.assertEqual(result.output.count("systolic="), 1)
        self.assertIn("Deletion summary: requested=1, deleted=1, failed=0", result.output)

    def test_duplicate_version_with_conflicting_local_dates_fails_closed(self):
        response = {
            "measurementSummaries": [
                {"measurements": [self._record("duplicate", "2026-04-02T08:15:00")]},
                {"measurements": [self._record("duplicate", "2026-04-03T08:15:00")]},
            ]
        }

        self._assert_unsafe_response(response)

    def test_gmt_only_record_fails_closed(self):
        metric = self._record("one", "2026-04-02T08:15:00Z")
        del metric["measurementTimestampLocal"]

        self._assert_unsafe_response({"measurementSummaries": [{"measurements": [metric]}]})

    def test_missing_or_invalid_local_timestamp_fails_closed(self):
        missing = self._record("missing", "2026-04-02T08:15:00")
        missing["measurementTimestampLocal"] = ""
        invalid = self._record("invalid", "not-a-timestamp")

        for metric in (missing, invalid):
            with self.subTest(metric=metric["version"]):
                self._assert_unsafe_response({"measurementSummaries": [{"measurements": [metric]}]})

    def test_missing_invalid_type_empty_or_whitespace_version_fails_closed(self):
        missing = self._record("placeholder", "2026-04-02T08:15:00")
        del missing["version"]

        metrics = [
            missing,
            self._record(None, "2026-04-02T08:15:00"),
            self._record(True, "2026-04-02T08:15:00"),
            self._record(1.0, "2026-04-02T08:15:00"),
            self._record({}, "2026-04-02T08:15:00"),
            self._record(object(), "2026-04-02T08:15:00"),
            self._record("", "2026-04-02T08:15:00"),
            self._record("   ", "2026-04-02T08:15:00"),
        ]

        for metric in metrics:
            with self.subTest(metric=metric):
                self._assert_unsafe_response({"measurementSummaries": [{"measurements": [metric]}]})

    def test_leading_or_trailing_whitespace_version_fails_closed(self):
        for version in (" version", "version "):
            with self.subTest(version=version):
                metric = self._record(version, "2026-04-02T08:15:00")
                self._assert_unsafe_response({"measurementSummaries": [{"measurements": [metric]}]})

    def test_negative_integer_version_fails_closed(self):
        metric = self._record(-1, "2026-04-02T08:15:00")

        self._assert_unsafe_response({"measurementSummaries": [{"measurements": [metric]}]})

    def test_integer_and_string_with_same_deletion_value_fail_closed(self):
        response = {
            "measurementSummaries": [
                {
                    "measurements": [
                        self._record(1, "2026-04-02T08:15:00"),
                        self._record("1", "2026-04-02T08:15:00"),
                    ]
                }
            ]
        }

        self._assert_unsafe_response(response)

    def test_duplicate_integer_version_on_same_date_is_deleted_once(self):
        response = {
            "measurementSummaries": [
                {"measurements": [self._record(123, "2026-04-02T08:15:00")]},
                {"measurements": [self._record(123, "2026-04-02T09:15:00")]},
            ]
        }
        gc = FakeGarmin(response=response)

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        gc.delete_blood_pressure.assert_called_once_with(version="123", cdate="2026-04-02")
        self.assertEqual(result.output.count("systolic="), 1)

    def test_duplicate_integer_version_with_conflicting_dates_fails_closed(self):
        response = {
            "measurementSummaries": [
                {"measurements": [self._record(123, "2026-04-02T08:15:00")]},
                {"measurements": [self._record(123, "2026-04-03T08:15:00")]},
            ]
        }

        self._assert_unsafe_response(response)

    def test_malformed_top_level_response_fails_closed(self):
        for response in (None, [], "invalid"):
            with self.subTest(response=response):
                self._assert_unsafe_response(response)

    def test_measurement_summaries_must_be_a_list(self):
        for summaries in (None, {}, "invalid"):
            with self.subTest(summaries=summaries):
                self._assert_unsafe_response({"measurementSummaries": summaries})

    def test_measurements_must_be_a_list(self):
        for measurements in (None, {}, "invalid"):
            with self.subTest(measurements=measurements):
                self._assert_unsafe_response({"measurementSummaries": [{"measurements": measurements}]})

    def test_summaries_and_measurements_must_be_dictionaries(self):
        responses = (
            {"measurementSummaries": ["invalid"]},
            {"measurementSummaries": [{"measurements": ["invalid"]}]},
        )

        for response in responses:
            with self.subTest(response=response):
                self._assert_unsafe_response(response)

    def test_both_date_options_are_required(self):
        runner = CliRunner()

        for args, missing_option in (
            (["garmin", "delete-bpm", "--to", self.END], "--from"),
            (["garmin", "delete-bpm", "--from", self.START], "--to"),
        ):
            with self.subTest(missing_option=missing_option):
                with patch.object(omramin, "garmin_login") as garmin_login:
                    result = runner.invoke(omramin.cli, args)

                self.assertEqual(result.exit_code, 2)
                self.assertIn(f"Missing option '{missing_option}'", result.output)
                garmin_login.assert_not_called()

    def test_reversed_range_is_rejected_before_login(self):
        with patch.object(omramin, "garmin_login") as garmin_login:
            result = CliRunner().invoke(
                omramin.cli,
                ["garmin", "delete-bpm", "--from", self.END, "--to", self.START],
            )

        self.assertEqual(result.exit_code, 2)
        self.assertIn("Invalid date range", result.output)
        garmin_login.assert_not_called()

    def test_invalid_date_is_rejected_before_login(self):
        with patch.object(omramin, "garmin_login") as garmin_login:
            result = CliRunner().invoke(
                omramin.cli,
                ["garmin", "delete-bpm", "--from", "not-a-date", "--to", self.END],
            )

        self.assertEqual(result.exit_code, 2)
        self.assertIn("Invalid date format", result.output)
        garmin_login.assert_not_called()

    def test_empty_result_succeeds_and_deletes_nothing(self):
        gc = FakeGarmin()

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 0, result.output)
        gc.delete_blood_pressure.assert_not_called()
        self.assertIn("Deletion summary: requested=0, deleted=0, failed=0", result.output)

    def test_individual_failure_is_reported_and_remaining_records_are_deleted(self):
        gc = FakeGarmin(
            [
                self._record("one", "2026-04-02T08:15:00"),
                self._record("two", "2026-04-03T08:15:00"),
            ]
        )
        gc.delete_blood_pressure.side_effect = [RuntimeError("sensitive response"), {}]

        result, _ = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(gc.delete_blood_pressure.call_count, 2)
        self.assertIn(
            "Failed to delete Garmin blood-pressure record at 2026-04-02T08:15:00 (RuntimeError)",
            result.output,
        )
        self.assertNotIn("sensitive response", result.output)
        self.assertIn("Deleted Garmin blood-pressure record at 2026-04-03T08:15:00", result.output)
        self.assertIn("Deletion summary: requested=2, deleted=1, failed=1", result.output)

    def test_listing_exception_is_sanitized_and_persists_tokens(self):
        gc = FakeGarmin()
        gc.get_blood_pressure.side_effect = RuntimeError("secret token cookie response body")

        result, persist_tokens = self._invoke(gc, "--confirm")

        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(self.SAFE_FAILURE, result.output)
        self.assertNotIn("secret token cookie response body", result.output)
        gc.delete_blood_pressure.assert_not_called()
        persist_tokens.assert_called_once_with(self.CONFIG_PATH, gc.username, gc)

    def test_listing_exception_after_rotation_persists_refreshed_tokens(self):
        gc = FakeGarmin()

        def rotate_then_fail(*_args, **_kwargs):
            gc.client.token = "token-b"
            raise RuntimeError("secret response body")

        gc.get_blood_pressure.side_effect = rotate_then_fail

        with (
            patch.object(omramin, "garmin_login", return_value=gc),
            patch.object(omramin, "load_service_tokens", return_value="token-a"),
            patch.object(omramin, "save_service_tokens", return_value=True) as save_tokens,
        ):
            result = CliRunner().invoke(omramin.cli, self._args("--confirm"))

        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(self.SAFE_FAILURE, result.output)
        self.assertNotIn("secret response body", result.output)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", gc.username, "token-b")
        gc.client.dump.assert_not_called()

    def test_persistence_failure_does_not_replace_sanitized_listing_failure(self):
        gc = FakeGarmin()
        gc.client.token = "token-b"
        gc.get_blood_pressure.side_effect = RuntimeError("secret response body")

        with (
            patch.object(omramin, "garmin_login", return_value=gc),
            patch.object(omramin, "load_service_tokens", return_value="token-a"),
            patch.object(omramin, "save_service_tokens", return_value=False) as save_tokens,
        ):
            result = CliRunner().invoke(omramin.cli, self._args("--confirm"))

        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(self.SAFE_FAILURE, result.output)
        self.assertNotIn("secret response body", result.output)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", gc.username, "token-b")

    def test_login_failure_performs_no_deletion(self):
        with (
            patch.object(omramin, "garmin_login", return_value=None),
            patch.object(omramin, "persist_garmin_tokens") as persist_tokens,
        ):
            result = CliRunner().invoke(omramin.cli, self._args("--confirm"))

        self.assertEqual(result.exit_code, 1)
        self.assertIn("Failed to login to Garmin Connect", result.output)
        persist_tokens.assert_not_called()

    def test_refreshed_tokens_are_persisted_after_listing_without_external_token_file(self):
        gc = FakeGarmin([self._record("one", "2026-04-02T08:15:00")])
        gc.client.token = "token-b"

        with (
            patch.object(omramin, "garmin_login", return_value=gc),
            patch.object(omramin, "load_service_tokens", return_value="token-a"),
            patch.object(omramin, "save_service_tokens", return_value=True) as save_tokens,
        ):
            result = CliRunner().invoke(omramin.cli, self._args())

        self.assertEqual(result.exit_code, 0, result.output)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", gc.username, "token-b")
        gc.client.dump.assert_not_called()

    def test_deletion_failure_does_not_prevent_refreshed_token_persistence(self):
        gc = FakeGarmin([self._record("one", "2026-04-02T08:15:00")])
        gc.client.token = "token-b"
        gc.delete_blood_pressure.side_effect = RuntimeError("delete failed")

        with (
            patch.object(omramin, "garmin_login", return_value=gc),
            patch.object(omramin, "load_service_tokens", return_value="token-a"),
            patch.object(omramin, "save_service_tokens", return_value=True) as save_tokens,
        ):
            result = CliRunner().invoke(omramin.cli, self._args("--confirm"))

        self.assertEqual(result.exit_code, 1, result.output)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", gc.username, "token-b")
        gc.client.dump.assert_not_called()

    def test_command_never_contacts_omron(self):
        gc = FakeGarmin()

        with (
            patch.object(omramin, "garmin_login", return_value=gc),
            patch.object(omramin, "persist_garmin_tokens"),
            patch.object(omramin, "omron_login") as omron_login,
        ):
            result = CliRunner().invoke(omramin.cli, self._args())

        self.assertEqual(result.exit_code, 0, result.output)
        omron_login.assert_not_called()


if __name__ == "__main__":
    unittest.main()
