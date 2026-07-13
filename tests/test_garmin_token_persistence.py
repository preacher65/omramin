import inspect
import types
import unittest
from unittest.mock import Mock, patch

import omramin


class TokenClient:
    def __init__(self, token):
        self.token = token
        self.dump = Mock()

    def dumps(self):
        return self.token


class FakeGarmin:
    def __init__(self, email, token, rotate_to=None):
        self.username = email
        self.client = TokenClient(token)
        self.rotate_to = rotate_to
        self.login_tokenstore = None

    def login(self, tokenstore=None):
        self.login_tokenstore = tokenstore
        if tokenstore is not None:
            self.client.token = tokenstore
        if self.rotate_to is not None:
            self.client.token = self.rotate_to


class GarminTokenPersistenceTests(unittest.TestCase):
    CONFIG_PATH = "config.json"
    EMAIL = "user@example.com"
    TOKEN_A = "token-a"
    TOKEN_B = "token-b"

    def setUp(self):
        self.config = {"garmin": {"email": self.EMAIL, "is_cn": False}}

    def _cached_login(self, fake_gc, stored_token=TOKEN_A):
        with (
            patch.object(omramin.U, "json_load", return_value=self.config),
            patch.object(omramin, "_E", return_value=None),
            patch.object(omramin, "load_service_tokens", return_value=stored_token),
            patch.object(omramin.GC, "Garmin", return_value=fake_gc),
            patch.object(omramin, "save_service_tokens") as save_tokens,
        ):
            result = omramin.garmin_login(self.CONFIG_PATH)
        return result, save_tokens

    def _run_sync(self, fake_gc, sync_side_effect, save_tokens=None):
        config = {
            "garmin": {"email": self.EMAIL, "is_cn": False},
            "omron": {"devices": [{"name": "device"}]},
        }
        ctx = types.SimpleNamespace(obj={"config_path": self.CONFIG_PATH})
        sync_callback = inspect.unwrap(omramin.sync_device.callback)
        save_tokens = save_tokens or Mock(return_value=True)

        with (
            patch.object(omramin.U, "json_load", return_value=config),
            patch.object(omramin, "calculate_date_range_from_options", return_value=(1, 2)),
            patch.object(omramin, "filter_devices", return_value=config["omron"]["devices"]),
            patch.object(omramin, "garmin_login", return_value=fake_gc),
            patch.object(omramin, "omron_login", return_value=Mock()),
            patch.object(omramin.OC, "OmronDevice", return_value=Mock()),
            patch.object(omramin, "omron_sync_device_to_garmin", side_effect=sync_side_effect),
            patch.object(omramin, "load_service_tokens", return_value=self.TOKEN_A),
            patch.object(omramin, "save_service_tokens", save_tokens),
        ):
            result = sync_callback(ctx, (), None, 0, None, None, False, False)

        return result, save_tokens

    def test_cached_login_without_token_change_does_not_write_keyring(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A)

        result, save_tokens = self._cached_login(gc)

        self.assertIs(result, gc)
        save_tokens.assert_not_called()

    def test_cached_login_saves_rotated_token(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A, rotate_to=self.TOKEN_B)

        result, save_tokens = self._cached_login(gc)

        self.assertIs(result, gc)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL, self.TOKEN_B)

    def test_second_process_loads_token_saved_by_first_process(self):
        stored = {"token": self.TOKEN_A}
        clients = [
            FakeGarmin(self.EMAIL, self.TOKEN_A, rotate_to=self.TOKEN_B),
            FakeGarmin(self.EMAIL, self.TOKEN_A),
        ]

        def load_tokens(*_args, **_kwargs):
            return stored["token"]

        def save_tokens(_config_path, _service, _email, tokendata):
            stored["token"] = tokendata
            return True

        with (
            patch.object(omramin.U, "json_load", return_value=self.config),
            patch.object(omramin, "_E", return_value=None),
            patch.object(omramin, "load_service_tokens", side_effect=load_tokens),
            patch.object(omramin, "save_service_tokens", side_effect=save_tokens),
            patch.object(omramin.GC, "Garmin", side_effect=clients),
        ):
            first = omramin.garmin_login(self.CONFIG_PATH)
            second = omramin.garmin_login(self.CONFIG_PATH)

        self.assertEqual(first.client.token, self.TOKEN_B)
        self.assertEqual(second.login_tokenstore, self.TOKEN_B)
        self.assertEqual(stored["token"], self.TOKEN_B)

    def test_login_then_sync_does_not_persist_rotated_token_twice(self):
        stored = {"token": self.TOKEN_A}
        writes = []
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A, rotate_to=self.TOKEN_B)
        config = {
            "garmin": {"email": self.EMAIL, "is_cn": False},
            "omron": {"devices": [{"name": "device"}]},
        }
        ctx = types.SimpleNamespace(obj={"config_path": self.CONFIG_PATH})
        sync_callback = inspect.unwrap(omramin.sync_device.callback)

        def load_tokens(*_args, **_kwargs):
            return stored["token"]

        def save_tokens(_config_path, _service, _email, tokendata):
            writes.append(tokendata)
            stored["token"] = tokendata
            return True

        with (
            patch.object(omramin.U, "json_load", return_value=config),
            patch.object(omramin, "_E", return_value=None),
            patch.object(omramin, "load_service_tokens", side_effect=load_tokens),
            patch.object(omramin, "save_service_tokens", side_effect=save_tokens),
            patch.object(omramin.GC, "Garmin", return_value=gc),
        ):
            logged_in_gc = omramin.garmin_login(self.CONFIG_PATH)

            with (
                patch.object(omramin, "calculate_date_range_from_options", return_value=(1, 2)),
                patch.object(omramin, "filter_devices", return_value=config["omron"]["devices"]),
                patch.object(omramin, "garmin_login", return_value=logged_in_gc),
                patch.object(omramin, "omron_login", return_value=Mock()),
                patch.object(omramin.OC, "OmronDevice", return_value=Mock()),
                patch.object(omramin, "omron_sync_device_to_garmin"),
            ):
                sync_callback(ctx, (), None, 0, None, None, False, False)

        self.assertEqual(stored["token"], self.TOKEN_B)
        self.assertEqual(writes, [self.TOKEN_B])

    def test_cached_authentication_failure_persists_only_credential_login_tokens(self):
        cached_gc = FakeGarmin(self.EMAIL, self.TOKEN_A)
        cached_gc.login = Mock(
            side_effect=omramin.GC.GarminConnectAuthenticationError("cached authentication failed")
        )
        credential_gc = FakeGarmin(self.EMAIL, self.TOKEN_B)
        environment = {
            "GARMIN_EMAIL": self.EMAIL,
            "GARMIN_PASSWORD": "secret",
            "GARMIN_IS_CN": "0",
        }

        with (
            patch.object(omramin.U, "json_load", return_value=self.config),
            patch.object(omramin, "_E", side_effect=environment.get),
            patch.object(omramin, "load_service_tokens", return_value=self.TOKEN_A),
            patch.object(omramin.GC, "Garmin", side_effect=[cached_gc, credential_gc]),
            patch.object(omramin, "persist_garmin_tokens", return_value=True) as persist_tokens,
        ):
            result = omramin.garmin_login(self.CONFIG_PATH)

        self.assertIs(result, credential_gc)
        cached_gc.login.assert_called_once_with(tokenstore=self.TOKEN_A)
        persist_tokens.assert_called_once_with(
            self.CONFIG_PATH,
            self.EMAIL,
            credential_gc,
            previous_tokendata=self.TOKEN_A,
        )

    def test_rotation_during_sync_operation_is_saved_by_cleanup(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A)

        def rotate_token(*_args, **_kwargs):
            gc.client.token = self.TOKEN_B

        result, save_tokens = self._run_sync(gc, rotate_token)

        self.assertIsNone(result)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL, self.TOKEN_B)

    def test_rotation_followed_by_sync_failure_still_saves_token(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A)
        original_error = RuntimeError("sync failed")
        save_tokens = Mock(return_value=True)

        def rotate_then_fail(*_args, **_kwargs):
            gc.client.token = self.TOKEN_B
            raise original_error

        with self.assertRaises(RuntimeError) as raised:
            self._run_sync(gc, rotate_then_fail, save_tokens)

        self.assertIs(raised.exception, original_error)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL, self.TOKEN_B)

    def test_failed_refresh_without_mutation_does_not_rewrite_token(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A)
        original_error = RuntimeError("refresh failed")
        save_tokens = Mock(return_value=True)

        with self.assertRaises(RuntimeError) as raised:
            self._run_sync(gc, original_error, save_tokens)

        self.assertIs(raised.exception, original_error)
        save_tokens.assert_not_called()

    def test_persistence_failure_is_logged_and_does_not_mask_sync_exception(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A)
        original_error = RuntimeError("sync failed")
        save_tokens = Mock(return_value=False)

        def rotate_then_fail(*_args, **_kwargs):
            gc.client.token = self.TOKEN_B
            raise original_error

        with self.assertLogs(omramin.L, level="WARNING") as logs:
            with self.assertRaises(RuntimeError) as raised:
                self._run_sync(gc, rotate_then_fail, save_tokens)

        self.assertIs(raised.exception, original_error)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL, self.TOKEN_B)
        self.assertTrue(any("Failed to persist refreshed Garmin tokens" in message for message in logs.output))

    def test_persistence_failure_does_not_mask_successful_sync_result(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_A)
        save_tokens = Mock(return_value=False)

        def rotate_token(*_args, **_kwargs):
            gc.client.token = self.TOKEN_B

        with self.assertLogs(omramin.L, level="WARNING"):
            result, _ = self._run_sync(gc, rotate_token, save_tokens)

        self.assertIsNone(result)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL, self.TOKEN_B)

    def test_helper_uses_configured_keyring_and_never_dumps_to_file(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_B)
        backend = Mock()

        with (
            patch.object(omramin, "get_keyring_backend", return_value=backend) as get_backend,
            patch.object(omramin, "load_service_tokens", return_value=self.TOKEN_A),
        ):
            result = omramin.persist_garmin_tokens(self.CONFIG_PATH, self.EMAIL, gc)

        self.assertTrue(result)
        get_backend.assert_called_once_with(self.CONFIG_PATH)
        service_name, username = omramin._keyring_id("garmin", self.EMAIL)
        backend.set_password.assert_called_once_with(service_name, username, self.TOKEN_B)
        gc.client.dump.assert_not_called()

    def test_credential_login_still_saves_tokens(self):
        gc = FakeGarmin(self.EMAIL, self.TOKEN_B)
        environment = {
            "GARMIN_EMAIL": self.EMAIL,
            "GARMIN_PASSWORD": "secret",
            "GARMIN_IS_CN": "0",
        }

        with (
            patch.object(omramin.U, "json_load", return_value={"garmin": {}}),
            patch.object(omramin, "_E", side_effect=environment.get),
            patch.object(omramin, "load_service_tokens", return_value=None),
            patch.object(omramin.GC, "Garmin", return_value=gc),
            patch.object(omramin, "save_service_tokens", return_value=True) as save_tokens,
        ):
            result = omramin.garmin_login(self.CONFIG_PATH)

        self.assertIs(result, gc)
        save_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL, self.TOKEN_B)

    def test_logout_deletes_tokens_without_resaving(self):
        ctx = types.SimpleNamespace(obj={"config_path": self.CONFIG_PATH})
        logout_callback = inspect.unwrap(omramin.garmin_logout_cmd.callback)

        with (
            patch.object(omramin, "clear_service_tokens", return_value=True) as clear_tokens,
            patch.object(omramin, "save_service_tokens") as save_tokens,
            patch.object(omramin, "persist_garmin_tokens") as persist_tokens,
        ):
            logout_callback(ctx, self.EMAIL, False, True)

        clear_tokens.assert_called_once_with(self.CONFIG_PATH, "garmin", self.EMAIL)
        save_tokens.assert_not_called()
        persist_tokens.assert_not_called()


if __name__ == "__main__":
    unittest.main()
