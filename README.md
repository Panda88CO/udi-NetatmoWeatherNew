
# Netatmo Weather Station NodeServer

Netatmo Weather Station NodeServer for PG3x
MIT license.

This node server integrates the Netatmo Weather Station using the latest Netatmo API (`/homesdata`, `/homestatus`, and [Netatmo Webhooks](https://dev.netatmo.com/apidocumentation/webhooks)) so real-time station and module updates are pushed via webhooks rather than relying on constant short-interval polling.

### Authentication
Authentication uses standard OAuth2. 
- **Shared Credentials (Recommended)**: If Client ID and Client Secret are pre-configured in PG3's OAuth Configuration (like `udi-nuheatv2`), simply click **Authenticate** in the PG3 dashboard.
- **Custom Developer App (Optional)**: If you prefer using your own developer credentials, log in at the [Netatmo Developer Portal](https://dev.netatmo.com), navigate to **My Apps** -> **Create**, and enter your `clientID` and `clientSecret` in the node server's Configuration parameters.

> [!NOTE]
> When updating or changing the Client ID and Client Secret, always click **Authenticate** in PG3. The node server automatically deletes any previous webhook subscriptions on Netatmo and re-establishes a fresh webhook bound to the new credentials, ensuring HMAC signature verification (`X-Netatmo-secret`) and event delivery remain valid.

## Enabling External Webhook Access (PG3x Remote Connection)

Because Netatmo sends real-time sensor events to your eISY/Polisy via the Universal Devices ISY Portal webhook endpoint:
1. Log in to [https://my.isy.io](https://my.isy.io).
2. Navigate to **Select Tool | PG3 | Remote connection**.
3. Ensure the remote connection is enabled and reads **"Current status: Connected"** (it may take up to a minute after switching it on to take effect).
4. During startup (or when pressing **Test Connection** on the controller node in the Admin Console), the node server performs an end-to-end webhook test through `https://my.isy.io/api/eisy/pg3/webhook/noresponse/<uuid>/<slot>`, verifies/registers the webhook endpoint automatically with Netatmo (via `POST /webhooks/v1/`), and reports the status in the **Webhook Test** (`GV30`) and **Connection Status** (`GV29`) drivers.

## Installation

1. Backup your ISY/eISY/Polisy in case of problems!
2. Enable PG3 Remote Connection at [https://my.isy.io](https://my.isy.io) (`Select Tool | PG3 | Remote connection` -> `Current status: Connected`).
3. Go to the Polyglot Store in the UI and install.
4. Add the NodeServer in PG3x (note: PG3 is not supported as the OAuth/Webhook library requires PG3x).
5. If credentials are not pre-configured in PG3 OAuth Configuration, enter your optional `clientID` and `clientSecret` under **Configuration** (see below) and restart.
6. Authenticate when prompted: press the **Authenticate** button, log in with your Netatmo account credentials, press **Accept**, and you will be returned to the PG3x interface.
7. Select which weather stations to use in Configuration (newly discovered stations default to `0`; set to `1` to enable) and restart the node server.
8. Open the Admin Console to view your controller and weather station module nodes.

### Node Settings & Drivers
The settings and drivers for this node are:

#### Short Poll
   * Unused. The `DON`/`DOF` heartbeat and internal `Time since measurement` drivers have been removed; compare the `Last Update` (`uom 151`) timestamp externally to detect stale data or a lost connection.
#### Long Poll
   * Refreshes OAuth tokens and Netatmo cloud summary data (`/getstationsdata` for daily min/max temperatures, max wind, and trends), refreshes controller online status (`ST`), and falls back to `/homestatus` when webhooks are inactive or have not delivered data within `max(longPoll - 60, 600)` seconds. Default is 30 minutes.

#### Connection Status (`GV29`)
   * Reports `1` when real-time Netatmo webhook delivery is connected and active; reports `0` when operating in polling fallback mode.

#### Webhook Test (`GV30`)
   * Result of the portal loopback self-test (`0: None`, `1: Testing`, `2: Success`, `3: Timeout`, `4: Failure`).

#### Last Update (`uom 151`)
   * Unix timestamp of the most recent valid weather telemetry or successful API communication (present on Controller `GV28` and all sensor nodes). Preserved when a module goes offline or disconnects so elapsed time since the last update can be calculated externally.

#### clientID (Optional)
   * Your Netatmo App Client ID (optional if configured in PG3 OAuth Configuration)

#### clientSecret (Optional)
   * Your Netatmo App Client Secret (optional if configured in PG3 OAuth Configuration)

#### TEMP_UNIT
   * `C` (default) or `F`

#### Weather Stations (`<HomeName>_<StationName>`)
   * Weather stations associated with the account are listed (default `0`) — set to `1` to include or `0` to disable, then restart.

## Requirements

   * PG3x ver 3.2.27 or greater
   * `udi_interface` 3.3.10 or greater
   * Active Universal Devices Portal (`my.isy.io`) license with PG3 Remote Connection enabled

# Release Notes
Code originally based on the NetatmoWeather node server and updated for OAuth2 and Netatmo Webhooks.

- 1.2.2 12/22/2026
   - Gated `/homestatus` polling (`update_weather_info_instant`) so it only runs as a fallback when webhooks are inactive or have not delivered data within `max(longPoll - 60, 600)` seconds
   - Updated `update_weather_info_cloud()` and `update_weather_info_instant()` to return success booleans and preserve cached cloud data on errors, so controller `GV28` (`Last Update`) only advances on actual successful Netatmo communication
   - Preserved per-module `Last Update` (`uom 151`) timestamps when modules go offline so elapsed time can be calculated externally
   - Removed the internal `Time since measurement` driver (`TIMESTAMP` editor and `GV10`/`GV6`/`GV5`/`GV3`) while keeping remaining `GV` IDs unchanged
   - Dropped `shortPoll` processing and `DON`/`DOF` heartbeat, and switched `NetatmoWatchdogMixin`'s missed-poll timeout to `max(2 * longPoll, 1800)`
- 1.2.1 12/20/2026
   - Fixed Netatmo webhook registration when an old/different webhook URL is already registered (replaces mismatched URL via `PUT /webhooks/v1/` or drop + re-register instead of treating `HTTP 409` as success, and checks exact URL match during `webhook_test`)
   - Added early return on successful `DELETE /webhooks/v1/` and graceful HTTP `406` handling in `drop_webhook()`
   - Fixed `customParamsHandler` vs `customNsHandler` (`oauth`) startup ordering race, preserved `cloudlink`, surfaced explicit PG3 notice/error logging for placeholder `client_id`/`client_secret`, and redacted credentials/tokens from logs
   - Added Controller **Restart Plugin** (`RESTART`) command (`threading.Timer(2.0, ...)` → `poly.restart()` with `os.execv` fallback) and webhook-safe **Watchdog Timer** (`NetatmoWatchdogMixin`) with `WATCHDOG_TIMEOUT` override (`0` = disabled) and 3/hour anti-bootloop protection
   - Added automatic home discovery and webhook recovery on `shortPoll`, `longPoll`, and `UPDATE` if network/DNS was unavailable at boot, and checked `updateJsonProfile` error responses
- 1.2.0 11/06/2026
   - Migrated to true Dynamic JSON Profiles (`updateJsonProfile()`) matching the pattern in `udi-kidde` and `udi-broadlink`; static XML profile files removed entirely
   - Dynamically generated single-unit `TEMPERATURE` editor range (F: uom 17 / C: uom 4) with no multi-unit ambiguity or `uom="25"` fallback
   - Cleaned all node definition IDs and editor IDs to uppercase with no underscores (`CONTROLLER`, `MAINUNIT`, `INDOOR`, `OUTDOOR`, `WIND`, `RAIN`)
   - Initialized driver lists and offline states with proper measurement UOMs instead of defaulting to index UOM 25
- 1.1.1 11/05/2026
   - Supported PG3 OAuth Configuration for shared client credentials (like `udi-nuheatv2`)
   - Enhanced webhook event debugging and modern `/webhooks/v1/` registration lifecycle
   - Added automatic webhook drop and re-establishment when re-authenticating with new credentials
   - Added `Last Update` timestamp driver (`uom 151`) across controller and all sensor modules
- 1.1.0 11/05/2026
   - Updated to use the latest Netatmo API with real-time Webhooks (`https://dev.netatmo.com/apidocumentation/webhooks`) instead of short-poll API polling
   - Added startup webhook self-test (`Webhook Test` driver `GV30`, `Connection Status` driver `GV29`, and `Test Connection` command) like `TeslaEV3`
   - Added automatic `/addwebhook` / `/dropwebhook` lifecycle management
   - Fixed timestamp, wind/gust field mapping, and online status merging between `/homestatus`, webhooks, and cloud data
- 0.1.2
   - Maintenance and OAuth updates
- 0.1.0 02/07/2024
   - Initial version published to GitHub

