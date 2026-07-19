# Changelog

## v0.4.0

- **Guarded Garmin blood-pressure CSV import**: Added `omramin garmin import-bpm` with strict input validation, fail-closed conflict handling, dry-run behavior by default, and an explicit `--confirm` requirement for uploads.
- **Guarded Garmin blood-pressure range deletion**: Added `omramin garmin delete-bpm` with mandatory inclusive date bounds, fail-closed record validation, dry-run behavior by default, and an explicit `--confirm` requirement for deletion.
- **Compatibility validation**: The full 79-test suite passes with garminconnect 0.3.0 and 0.3.6. No live Garmin or OMRON API tests were performed during release preparation.

## v0.3.0

- **Garmin auth rewritten**: Migrated to garminconnect>=0.3.0 due to Garmin SSO/OAuth changes; replaces garth-based authentication. Re-login required.

## v0.2.0

### Installation & Setup

- **Simpler installation**: Install directly from GitHub with `pip install "git+https://github.com/..."`
- **Optional Bluetooth**: Bluetooth support is now optional—install only if needed
- **Better setup wizard**: `omramin init` now only saves config after successful completion

### Configuration

- **Platform-native config locations**:
  - Linux: `~/.config/omramin/config.json`
  - macOS: `~/Library/Application Support/omramin/config.json`
  - Windows: `%APPDATA%\omramin\config.json`
- **Secure token storage**: Tokens now stored in system keyring (macOS Keychain, Linux SecretService) for better security

### Synchronization

- **Flexible date ranges**: Use `--from` and `--to` for specific date ranges
- **Filter by category**: Sync only blood pressure monitors or scales with `--category`
- **Regional API support**: Automatic handling of different OMRON API versions worldwide

### Authentication

- **Dedicated login/logout commands**: Separate `garmin login/logout` and `omron login/logout` commands
- **Better credential management**: Improved token handling and refresh

### Device Management

- **List OMRON devices**: New `omramin omron list` command shows all devices in your account
- **Easier device discovery**: Multiple discovery methods (API, Bluetooth, manual MAC entry)
