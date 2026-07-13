import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

import omramin
import omronconnect as OC


class OmronConnect2DateFilterTests(unittest.TestCase):
    START = 1_000_000
    INSIDE = 1_500_000
    END = 2_000_000

    @staticmethod
    def _bp_record(measurement_date: int) -> dict:
        return {
            "userNumberInDevice": 1,
            "measurementDate": measurement_date,
            "isManualEntry": 0,
            "systolic": 120,
            "diastolic": 80,
            "pulse": 60,
            "timeZone": 0,
            "irregularHB": 0,
            "movementDetect": 0,
            "cuffWrapDetect": 1,
        }

    @staticmethod
    def _scale_record(measurement_date: int) -> dict:
        return {
            "userNumberInDevice": 1,
            "measurementDate": measurement_date,
            "isManualEntry": 0,
            "weight": 75.0,
            "weightInLbs": 0.0,
            "timeZone": 0,
            "bmiValue": 23.0,
            "bodyFatPercentage": 20.0,
            "restingMetabolism": 1_700.0,
            "skeletalMusclePercentage": 40.0,
            "visceralFatLevel": 8.0,
        }

    def _get_measurements(self, category: OC.DeviceCategory, records: list[dict], start: int, end: int):
        client = object.__new__(OC.OmronConnect2)
        fetch = Mock(return_value=records)
        if category == OC.DeviceCategory.BPM:
            client.get_bp_measurements = fetch
        else:
            client.get_weighins = fetch

        device = OC.OmronDevice(
            name="Test device",
            macaddr="00:11:22:33:44:55",
            category=category,
            user=1,
        )
        measurements = client.get_measurements(device, searchDateFrom=start, searchDateTo=end)
        fetch.assert_called_once_with(lastSyncedTime=start)
        return measurements

    def _assert_inclusive_range(self, category: OC.DeviceCategory, record_factory) -> None:
        dates = [self.START - 1, self.START, self.INSIDE, self.END, self.END + 1]
        records = [record_factory(measurement_date) for measurement_date in dates]

        measurements = self._get_measurements(category, records, self.START, self.END)

        self.assertEqual(
            [measurement.measurementDate for measurement in measurements],
            [self.START, self.INSIDE, self.END],
        )

    def test_blood_pressure_range_boundaries_are_inclusive(self) -> None:
        self._assert_inclusive_range(OC.DeviceCategory.BPM, self._bp_record)

    def test_scale_range_boundaries_are_inclusive(self) -> None:
        self._assert_inclusive_range(OC.DeviceCategory.SCALE, self._scale_record)

    def test_april_measurement_does_not_reach_upload_processing_for_july_range(self) -> None:
        start = int(datetime(2026, 7, 6, tzinfo=timezone.utc).timestamp() * 1000)
        end = int(datetime(2026, 7, 13, 23, 59, 59, tzinfo=timezone.utc).timestamp() * 1000)
        april = int(datetime(2026, 4, 10, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)
        july = int(datetime(2026, 7, 10, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)

        measurements = self._get_measurements(
            OC.DeviceCategory.BPM,
            [self._bp_record(april), self._bp_record(july)],
            start,
            end,
        )
        self.assertEqual([measurement.measurementDate for measurement in measurements], [july])

        add_measurement = Mock()
        handler = omramin.MeasurementSyncHandler(
            fetch_garmin_data=Mock(),
            delete_measurement=Mock(),
            add_measurement=add_measurement,
            measurement_type=OC.BPMeasurement,
            delete_key_field="version",
            log_name="blood pressure",
        )
        july_utc = datetime.fromtimestamp(july / 1000, tz=timezone.utc)
        garmin_data = {"july-version": f"{july_utc.date().isoformat()}:{july_utc.timestamp()}"}

        omramin.sync_measurements(garmin_data, measurements, handler, omramin.Options())

        add_measurement.assert_not_called()


if __name__ == "__main__":
    unittest.main()
