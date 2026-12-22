#!/usr/bin/env python3

"""
Polyglot v3 node server
Copyright (C) 2023 Universal Devices

MIT License
"""

import time
import json
import traceback
import re
import sys
import threading
import hmac
import hashlib
from threading import Thread
from queue import Queue, Empty

try:
    import udi_interface
    logging = udi_interface.LOGGER
    Custom = udi_interface.Custom
except ImportError:
    import logging
    logging.basicConfig(level=logging.DEBUG)

import os
import shutil
import dynamic_profile
from NetatmoOauth import NetatmoWatchdogMixin
from NetatmoWeather import NetatmoWeather
from udiNetatmoWeatherMain import udiNetatmoWeatherMain

version = '1.2.2'


class NetatmoController(udi_interface.Node, NetatmoWatchdogMixin):
    def __init__(self, polyglot, primary, address, name):
        logging.debug('NetatmoController Initializing')
        logging.setLevel(10)
        self.poly = polyglot

        self.accessTokenEn = True
        self.accessToken = None
        self.nodeDefineDone = False
        self.configDone = False
        self._started = False
        self._controller_node_added = False
        self._profile_loaded = False
        self._pending_profile_publish = False
        self._last_published_profile = None
        self.name = name
        self.primary = primary
        self.address = address
        self.temp_unit = 0
        self.nodes_in_db = []
        self.myNetatmo = NetatmoWeather(self.poly)
        self.webhookTestTimeoutSeconds = 5
        self.webhookSuccess = 'Unknown'
        self.webhookTimer = None
        self.webhook_registered = False
        self.Notices = Custom(self.poly, 'notices')
        self.n_queue = []
        self.home_ids = {}
        self.homes_list = []
        self._home_last_webhook_ts = {}
        self._home_init_ts = {}

        self.msg_queue = Queue()
        self.stop_processing_messages = False
        self._worker_loop_ts = time.monotonic()
        self._last_pg3_activity_ts = time.monotonic()
        self.message_thread = Thread(target=self.process_message, daemon=True)
        self._init_watchdog_state()

        self.poly.subscribe(self.poly.STOP, self.stopHandler)
        self.poly.subscribe(self.poly.START, self.start, address)
        self.poly.subscribe(self.poly.CUSTOMPARAMS, self.customParamsHandler)
        self.poly.subscribe(self.poly.CUSTOMNS, self.myNetatmo.customNsHandler)
        self.poly.subscribe(self.poly.OAUTH, self.myNetatmo.oauthHandler)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.POLL, self.systemPoll)
        self.poly.subscribe(self.poly.WEBHOOK, self.webhook)

        profile_dir = os.path.join(os.path.dirname(__file__), "profile")
        if os.path.isdir(profile_dir):
            try:
                shutil.rmtree(profile_dir)
                logging.info("Removed legacy static profile/ folder")
            except Exception as e:
                logging.debug(f"Legacy profile cleanup: {e}")

        # Dynamic profile will be published after the controller node has initialized
        self.poly.ready()
        wait_cnt = 0
        while not self.configDone and wait_cnt < 50:
            time.sleep(0.1)
            wait_cnt += 1

        super(NetatmoController, self).__init__(polyglot, primary, address, name)
        self.id = 'CONTROLLER'
        self._ensure_controller_drivers()
        self.poly.addNode(self)
        self.node = self.poly.getNode(self.address)
        self.nodes_in_db = self.poly.getNodesFromDb()

    def _ensure_controller_drivers(self):
        updated = False
        existing = {d['driver']: d for d in self.drivers}
        for d in NetatmoController.drivers:
            drv = d['driver']
            if drv not in existing:
                self.drivers.append(dict(d))
                updated = True
            elif existing[drv].get('uom') != d['uom']:
                existing[drv]['uom'] = d['uom']
                updated = True
        return updated

    def init_webhook(self):
        logging.debug('init_webhook called')
        self.poly.webhookStart({'name': 'NetatmoWeather'})
        time.sleep(2)

    def webhook_test(self, param=None):
        logging.info(f'[WEBHOOK TEST] webhook_test called (param={param})')
        body = {'event': 'webhook-test', 'data': {'type': 'test', 'description': 'webhook test'}}
        try:
            if self.webhookTimer is not None:
                self.webhookTimer.cancel()
                self.webhookTimer = None
            self.webhookSuccess = 'Unknown'
            self.node.setDriver('GV30', 1, True, True)

            # Query Netatmo for current active webhooks
            if hasattr(self.myNetatmo, 'authendicated') and self.myNetatmo.authendicated():
                current = self.myNetatmo.get_webhooks()
                logging.info(f'[WEBHOOK TEST] Netatmo GET /webhooks/v1/ result: {current}')
                expected_url = self.myNetatmo.get_webhook_url()
                body_list = current.get('body') if isinstance(current, dict) else None
                has_matching_webhook = isinstance(body_list, list) and any(
                    isinstance(wh, dict) and wh.get('url') == expected_url
                    for wh in body_list
                )
                # Re-register when forced, empty, or pointing to a different URL
                if param == 'force' or not has_matching_webhook:
                    logging.info('[WEBHOOK TEST] Re-establishing user-level webhook registration on Netatmo...')
                    self.webhook_registered = self.myNetatmo.add_webhook(force=True)

            self.myNetatmo.testWebhook(body)
            if self.webhookSuccess == 'Unknown':
                self.webhookTimer = threading.Timer(self.webhookTestTimeoutSeconds, self.webhookTimeout)
                self.webhookTimer.start()
        except Exception as e:
            logging.error(f'Error in webhook_test: {e}')
            self.node.setDriver('GV30', 4, True, True)
            self.webhookSuccess = 'Failure'

    def webhookTimeout(self):
        if self.webhookSuccess == 'Success':
            return
        logging.error('Webhook test timed out - Please verify your setup for receiving webhook events.')
        self.node.setDriver('GV30', 3, True, True)
        self.webhookSuccess = 'Timeout'

    def activate(self):
        logging.info('Webhook was invoked and the program has received it')
        if self.webhookTimer is not None:
            self.webhookTimer.cancel()
        self.node.setDriver('GV30', 2, True, True)
        self.webhookSuccess = 'Success'
        if self.webhook_registered:
            self.node.setDriver('GV29', 1, True, True)
        if 'webhook' in self.poly.Notices:
            self.poly.Notices.delete('webhook')

    def _verify_webhook_signature(self, raw_body, headers):
        if not headers or not isinstance(headers, dict):
            return None
        secret_header = next((v for k, v in headers.items() if k.lower() == 'x-netatmo-secret'), None)
        client_secret = getattr(self.myNetatmo, 'client_SECRET', None)
        if not client_secret or not secret_header:
            return None
        try:
            if isinstance(raw_body, str):
                body_bytes = raw_body.encode('utf-8')
            elif isinstance(raw_body, (bytes, bytearray)):
                body_bytes = bytes(raw_body)
            else:
                body_bytes = json.dumps(raw_body).encode('utf-8')
            secret_bytes = client_secret.encode('utf-8')
            computed = hmac.new(secret_bytes, body_bytes, hashlib.sha256).hexdigest().lower()
            return hmac.compare_digest(computed, secret_header.strip().lower())
        except Exception as e:
            logging.warning(f'[WEBHOOK] Signature check error: {e}')
            return False

    def webhook(self, data):
        logging.info(f'[WEBHOOK] Raw webhook callback triggered: {data}')
        if data is None:
            logging.warning('[WEBHOOK] Received None data in webhook callback')
            return
        self._last_pg3_activity_ts = time.monotonic()

        headers = data.get('headers', {}) if isinstance(data, dict) else {}
        user_agent = headers.get('user-agent', 'Unknown')
        source_ip = headers.get('x-forwarded-for') or headers.get('x-real-ip') or 'Unknown'
        secret_header = next((v for k, v in headers.items() if k.lower() == 'x-netatmo-secret'), None)

        logging.info(
            f'[WEBHOOK EVENT] Source: IP={source_ip}, User-Agent="{user_agent}", '
            f'X-Netatmo-Secret={"present" if secret_header else "none"}'
        )

        payload = data
        raw_body = None
        if isinstance(payload, dict) and 'body' in payload:
            raw_body = payload['body']
            if isinstance(raw_body, str):
                try:
                    payload = json.loads(raw_body)
                except Exception as e:
                    logging.warning(f'[WEBHOOK] JSON parse error on payload body: {e}')
                    payload = data
            elif isinstance(raw_body, dict):
                payload = raw_body
        elif isinstance(payload, str):
            raw_body = payload
            try:
                payload = json.loads(payload)
            except Exception as e:
                logging.warning(f'[WEBHOOK] JSON parse error on string payload: {e}')
                return

        if secret_header:
            sig_valid = self._verify_webhook_signature(raw_body, headers)
            logging.info(f'[WEBHOOK EVENT] HMAC-SHA256 signature verification result: {sig_valid}')

        if isinstance(payload, dict) and payload.get('event') == 'webhook-test':
            logging.info('[WEBHOOK EVENT] Webhook self-test event received successfully!')
            self.activate()
            return

        logging.info(f'[WEBHOOK EVENT] Queuing incoming webhook payload for processing: {payload}')
        self.insert_message(payload)

    def insert_message(self, message):
        self.msg_queue.put(message)

    def process_message(self):
        logging.info('Starting Netatmo webhook message processor')
        while not self.stop_processing_messages:
            self._worker_loop_ts = time.monotonic()
            try:
                message = self.msg_queue.get(timeout=5)
                if message is not None:
                    self._handle_webhook_message(message)
                    self._worker_loop_ts = time.monotonic()
            except Empty:
                continue
            except Exception as e:
                logging.error(f'Error processing webhook message: {e}')

    def _handle_webhook_message(self, payload):
        logging.info(f'[WEBHOOK WORKER] Processing payload: {payload}')
        self.node.setDriver('GV29', 1, True, True)
        updated_homes = self.myNetatmo.process_webhook_data(payload)
        logging.info(f'[WEBHOOK WORKER] process_webhook_data returned updated homes: {updated_homes}')
        if updated_homes:
            now_mono = time.monotonic()
            for h_id in updated_homes:
                self._home_last_webhook_ts[h_id] = now_mono
        if self.nodeDefineDone and updated_homes:
            now_ts = int(time.time())
            self.node.setDriver('GV28', now_ts, True, True, 151)
            nodes = self.poly.nodes()
            for nde in nodes:
                if nde.address != 'controller':
                    logging.info(f'[WEBHOOK WORKER] Updating ISY drivers for node {nde.address} ({nde.name})')
                    nde.updateISYdrivers()
            logging.info(f'[WEBHOOK WORKER] Finished updating ISY drivers across nodes for homes: {updated_homes}')
        else:
            logging.info(
                f'[WEBHOOK WORKER] No ISY driver updates needed '
                f'(nodeDefineDone={self.nodeDefineDone}, updated_homes={updated_homes})'
            )
       

    def node_queue(self, data):
        node_address = data.get('address') if isinstance(data, dict) else getattr(data, 'address', None)
        if node_address == self.address:
            self._controller_node_added = True
            logging.info("ADDNODEDONE received for controller node")
            self._maybe_load_profile("ADDNODEDONE")
        if node_address:
            self.n_queue.append(node_address)

    def wait_for_node_done(self):
        while len(self.n_queue) == 0:
            time.sleep(0.1)
        self.n_queue.pop()

    def getValidName(self, name):
        name = bytes(name, 'utf-8').decode('utf-8','ignore')
        return re.sub(r"[^A-Za-z0-9_ ]", "", name)

    # remove all illegal characters from node address
    def getValidAddress(self, name):
        name = bytes(name, 'utf-8').decode('utf-8','ignore')
        tmp = re.sub(r"[^A-Za-z0-9_]", "", name.lower())
        logging.debug('getValidAddress {}'.format(tmp))
        return tmp[:14]
    

    def convert_temp_unit(self, tempStr):
        if tempStr.capitalize()[:1] == 'F':
            return(1)
        elif tempStr.capitalize()[:1] == 'C':
            return(0)

    def start(self):
        logging.info('Executing start')
        self._started = True
        self._maybe_load_profile("START")
        while not self.configDone:
            time.sleep(1)
            logging.debug('Waiting for PG3x CONFIGDONE to complete')

        if self._ensure_controller_drivers():
            self.poly.addNode(self)

        self.init_webhook()

        self.poly.Notices['webhook'] = 'Checking webhook connection'
        self.webhook_test()
        time.sleep(2)
        test_time = 0
        while self.webhookSuccess == 'Unknown' and test_time < self.webhookTestTimeoutSeconds:
            logging.debug(f'Waiting for webhook test to complete ({self.webhookSuccess})')
            time.sleep(1)
            test_time += 1
        if self.webhookSuccess != 'Success':
            logging.error('Webhook test failed - no data will be received')
            self.poly.Notices['webhook'] = 'Webhook test failed - no data will be received - check node documentation on how to open external access to the eISY/Polisy'
            self.node.setDriver('GV29', 0, True, True)
        elif 'webhook' in self.poly.Notices:
            self.poly.Notices.delete('webhook')

        while not (self.configDone and self.myNetatmo.customParamsDone() and self.myNetatmo.customNsDone()):
            if self.configDone and not self.myNetatmo.customParamsDone():
                if 'client' not in self.poly.Notices:
                    self.poly.Notices['client'] = 'Please enter valid clientID and clientSecret - then restart'
            time.sleep(2)
            logging.debug('Waiting for config to complete {} {} {}'.format(self.configDone, self.myNetatmo.customParamsDone(), self.myNetatmo.customNsDone()))

        while not self.myNetatmo.authendicated():
            self._last_pg3_activity_ts = time.monotonic()
            if self.myNetatmo.needs_oauth_credentials():
                logging.error(
                    'OAuth client_id/client_secret are missing or placeholders. '
                    'Configure real OAuth credentials in the PG3 Store or add valid '
                    'clientID and clientSecret in Custom Configuration Parameters, save, and restart.'
                )
                self.myNetatmo.refresh_credential_notice()
            else:
                logging.warning('Access token is not yet available. Please authenticate.')
                if 'client' in self.poly.Notices:
                    self.poly.Notices.delete('client')
                if 'auth' not in self.poly.Notices:
                    self.poly.Notices['auth'] = 'Please initiate authentication'
            time.sleep(5)

        time.sleep(1)
        if 'auth' in self.poly.Notices:
            self.poly.Notices.delete('auth')
        if 'client' in self.poly.Notices:
            self.poly.Notices.delete('client')

        self.home_ids = self.myNetatmo.get_homes()
        if not self.home_ids:
            for attempt in range(1, 4):
                logging.warning(f'No homes returned from Netatmo (attempt {attempt}/3); retrying in 5s...')
                time.sleep(5)
                self.home_ids = self.myNetatmo.get_homes()
                if self.home_ids:
                    break
        if self.home_ids:
            self.node.setDriver('ST', 1, True, True)

        self.temp_unit = self.convert_temp_unit(self.myNetatmo.temp_unit)
        logging.debug('TEMP_UNIT: {}'.format(self.temp_unit))
        self._publish_profile()

        while not (self.myNetatmo.customParamsDone() and self.myNetatmo.customNsDone() and self.configDone):
            logging.info('Waiting for configuration to complete')
            time.sleep(1)

        if self.webhookSuccess != 'Success' and self.home_ids:
            logging.info('Retrying webhook test after network/API connection established')
            self.webhook_test()
            test_time = 0
            while self.webhookSuccess == 'Unknown' and test_time < self.webhookTestTimeoutSeconds:
                time.sleep(1)
                test_time += 1

        self.webhook_registered = self.myNetatmo.add_webhook()
        self.node.setDriver('GV29', 1 if (self.webhook_registered and self.webhookSuccess == 'Success') else 0, True, True)

        self.addNodes()
        if self.n_queue:
            self.wait_for_node_done()

        if not self.message_thread.is_alive():
            self.message_thread.start()
        self._start_watchdog()

    def addNodes(self):
        logging.info('Adding selected weather stations')
        self.enabled_list = []
        self.homes_list = []
        primary_node_list = ['controller']  # controller is there for sure
        new_module_discovered = False
        any_module_enabled = False
        for home in self.home_ids:
            logging.debug('Adding from {}'.format(home))
            home_name = self.home_ids[home]['name']
            main_modules = self.myNetatmo.get_main_modules(home)
            logging.debug('main modules {} {} '.format(home, main_modules))
            for m_module in main_modules:
                logging.debug('{} Evalating MAIN module {} - {}'.format(home_name, m_module, main_modules))
                mod_name = main_modules[m_module]['name']
                node_name = home_name + '_' + mod_name
                node_address = self.getValidAddress(m_module)
                node_name = self.getValidName(node_name)
                tmp_module = {}
                tmp_module['home'] = home
                tmp_module['main_module'] = m_module
                if node_name not in self.myNetatmo.customParameters:
                    new_module_discovered = True
                is_enabled = self.myNetatmo.main_module_enabled(node_name)
                logging.debug('Module {} enabled = {}'.format(node_name, is_enabled))
                if is_enabled:
                    any_module_enabled = True
                    if tmp_module['home'] not in self.homes_list:
                        self.homes_list.append(tmp_module['home'])
                        cloud_ok = self.myNetatmo.update_weather_info_cloud(home)
                        inst_ok = self.myNetatmo.update_weather_info_instant(home)
                        self._home_init_ts[home] = time.monotonic()
                        if cloud_ok or inst_ok:
                            self.node.setDriver('GV28', int(time.time()), True, True, 151)

                    logging.debug('Names: {}, Addresses {} info {}'.format(node_name, node_address, tmp_module))
                    udiNetatmoWeatherMain(self.poly, node_address, node_address, node_name, self.myNetatmo, tmp_module)
                    primary_node_list.append(node_address)
                    time.sleep(1)

        if any_module_enabled and not new_module_discovered:
            if 'home_id' in self.poly.Notices:
                self.poly.Notices.delete('home_id')
        elif self.home_ids and not any_module_enabled:
            self.poly.Notices['home_id'] = 'Check config to select which home/modules should be used (1 - used, 0 - not used) - then restart'
        # removing unused nodes
        while not self.configDone:
            logging.info('Waiting for config to comlete')
            time.sleep(1)
        if self.home_ids:
            logging.debug('Checking for nodes not used - node list {} - {} {}'.format(primary_node_list, len(self.nodes_in_db), self.nodes_in_db))
            for nde in range(0, len(self.nodes_in_db)):
                node = self.nodes_in_db[nde]

                logging.debug('Scanning db for extra nodes : {}'.format(node))
                if node['primaryNode'] not in primary_node_list:
                    logging.debug('Removing node : {} {}'.format(node['name'], node))
                    self.poly.delNode(node['address'])
        else:
            logging.warning('No homes discovered from Netatmo API; skipping node cleanup to preserve existing nodes')

        self.nodeDefineDone = True

    def _maybe_load_profile(self, reason: str = "") -> None:
        if self._profile_loaded:
            return
        if not (self._controller_node_added or self._started or getattr(self, 'node', None) is not None):
            logging.info(f"Controller node not yet initialized ({reason}); deferring dynamic profile load")
            self._pending_profile_publish = True
            return
        logging.info(f"Controller node initialized ({reason}); loading dynamic profile")
        self._publish_profile()

    def _publish_profile(self, wait_response: bool = False, force: bool = False) -> None:
        update_json_profile = getattr(self.poly, "updateJsonProfile", None)
        if not callable(update_json_profile):
            logging.warning("[_publish_profile] updateJsonProfile is unavailable in this environment")
            return

        # Do not load profile until the controller node has initialized
        if not (self._controller_node_added or self._started or getattr(self, 'node', None) is not None):
            logging.info("[_publish_profile] Controller node not yet initialized; deferring profile publish")
            self._pending_profile_publish = True
            return

        profile = dynamic_profile.build_profile_definition(self.myNetatmo.temp_unit)
        if not force and hasattr(self, "_last_published_profile") and self._last_published_profile == profile:
            logging.debug("[_publish_profile] Profile already published and up to date, skipping")
            return

        try:
            logging.info(f"Publishing dynamic JSON profile for TEMP_UNIT={self.myNetatmo.temp_unit}")
            res = update_json_profile(profile, {"waitResponse": wait_response})
            if isinstance(res, dict) and res.get("error"):
                msg = res.get("message", res)
                logging.error(f"[_publish_profile] Dynamic profile update rejected by PG3x: {msg}")
                self.poly.Notices["profile"] = f"Dynamic profile publish failed: {msg}"
                return
            self._last_published_profile = profile
            self._profile_loaded = True
            self._pending_profile_publish = False
            logging.info("Dynamic JSON profile published successfully")
            if self.poly.Notices.get("profile"):
                self.poly.Notices.delete("profile")
        except TypeError:
            res = update_json_profile(profile)
            if isinstance(res, dict) and res.get("error"):
                msg = res.get("message", res)
                logging.error(f"[_publish_profile] Dynamic profile update rejected by PG3x: {msg}")
                self.poly.Notices["profile"] = f"Dynamic profile publish failed: {msg}"
                return
            self._last_published_profile = profile
            self._profile_loaded = True
            self._pending_profile_publish = False
            logging.info("Dynamic JSON profile published successfully")
            if self.poly.Notices.get("profile"):
                self.poly.Notices.delete("profile")
        except Exception as err:
            logging.error(f"[_publish_profile] Dynamic profile publish failed: {err}")
            self.poly.Notices["profile"] = f"Dynamic profile publish failed: {err}"

    def customParamsHandler(self, userParams):
        logging.info('Controller customParamsHandler called')
        self.myNetatmo.customParamsHandler(userParams)
        if self._profile_loaded:
            self._publish_profile(force=True)
        else:
            self._pending_profile_publish = True

    def configDoneHandler(self):
        # We use this to discover devices, or ask to authenticate if user has not already done so
        if (
            self.myNetatmo.customParamsDone()
            and not self.myNetatmo.needs_oauth_credentials()
            and 'client' in self.poly.Notices
        ):
            self.poly.Notices.delete('client')
        logging.info('configDoneHandler called')
        self.nodes_in_db = self.poly.getNodesFromDb()
        logging.debug('Nodes in Nodeserver - before cleanup: {} - {}'.format(len(self.nodes_in_db), self.nodes_in_db))
        if hasattr(self, 'drivers') and self._ensure_controller_drivers():
            self.poly.addNode(self)
        self.configDone = True
        if self._pending_profile_publish or self._controller_node_added or self._started:
            self._maybe_load_profile("CONFIGDONE")

    def _recover_homes_if_needed(self) -> bool:
        if self.home_ids:
            return False
        logging.info('No Netatmo homes discovered yet; retrying home discovery...')
        self.home_ids = self.myNetatmo.get_homes()
        if not self.home_ids:
            return False
        self.node.setDriver('ST', 1, True, True)
        self.addNodes()
        if self.webhookSuccess != 'Success':
            self.webhook_test()
        if not self.webhook_registered:
            self.webhook_registered = self.myNetatmo.add_webhook()
        self.node.setDriver('GV29', 1 if (self.webhook_registered and self.webhookSuccess == 'Success') else 0, True, True)
        return True

    def _needs_instant_poll(self, home_id: str, now_mono: float = None):
        """Return (should_poll, reason) for falling back to /homestatus polling."""
        if now_mono is None:
            now_mono = time.monotonic()
        if not (self.webhook_registered and self.webhookSuccess == 'Success'):
            return True, 'webhook not active'

        long_poll = self._get_pg3_long_poll()
        stale_threshold = max(long_poll - 60, 600) if long_poll > 0 else 900
        last_wh = self._home_last_webhook_ts.get(home_id)
        if last_wh is not None:
            elapsed = now_mono - last_wh
            if elapsed <= stale_threshold:
                return False, f'recent webhook data {int(elapsed)}s ago'
            return True, f'no webhook data for {int(elapsed)}s (threshold {int(stale_threshold)}s)'

        init_ts = self._home_init_ts.get(home_id, self._watchdog_started_ts)
        elapsed = now_mono - init_ts
        if elapsed <= stale_threshold:
            return False, f'awaiting initial webhook data ({int(elapsed)}s/{int(stale_threshold)}s)'
        return True, f'no webhook data received since startup ({int(elapsed)}s elapsed)'

    def systemPoll(self, polltype):
        self._last_pg3_activity_ts = time.monotonic()
        if 'longPoll' not in polltype:
            return
        if self.nodeDefineDone:
            self._mark_poll_start(polltype)
            try:
                logging.info('System Poll executing: {}'.format(polltype))
                self.node.setDriver('ST', 1)
                nodes = self.poly.nodes()
                try:
                    if not self.home_ids and self._recover_homes_if_needed():
                        nodes = self.poly.nodes()
                    # Keep token current and refresh cloud daily min/max/trend values
                    self.myNetatmo.authendicated()
                    if self.webhookSuccess != 'Success':
                        self.webhook_test()
                    if not self.webhook_registered:
                        self.webhook_registered = self.myNetatmo.add_webhook()
                    self.node.setDriver('GV29', 1 if (self.webhook_registered and self.webhookSuccess == 'Success') else 0, True, True)
                    updated_any = False
                    for home in self.homes_list:
                        if self.myNetatmo.update_weather_info_cloud(home):
                            updated_any = True
                        needs_poll, reason = self._needs_instant_poll(home)
                        if needs_poll:
                            logging.info(f'[LONGPOLL] Polling /homestatus for home {home} ({reason})')
                            if self.myNetatmo.update_weather_info_instant(home):
                                updated_any = True
                        else:
                            logging.debug(f'[LONGPOLL] Skipping /homestatus poll for home {home} ({reason})')
                    if updated_any:
                        self.node.setDriver('GV28', int(time.time()), True, True, 151)

                    for nde in nodes:
                        if nde.address != 'controller':  # but not the setup node
                            logging.debug('updating node {} data'.format(nde))
                            nde.updateISYdrivers()
                except Exception as e:
                    logging.error('Exeption occcured : {}'.format(e))
            finally:
                self._mark_poll_end()
        else:
            logging.info('System Poll - Waiting for all nodes to be added')

    def stopHandler(self):
        logging.info('Stop handler called')
        self._stop_watchdog()
        self.stop_processing_messages = True
        if self.webhookTimer is not None:
            self.webhookTimer.cancel()
            self.webhookTimer = None
        self.node.setDriver('GV29', 0, True, True)
        # Set nodes offline
        for node in self.poly.nodes():
            if hasattr(node, 'setOffline'):
                node.setOffline()
        self.poly.stop()

    def update(self, command=None):
        if self.nodeDefineDone:
            logging.info('update executing')
            nodes = self.poly.nodes()
            try:
                if not self.home_ids and self._recover_homes_if_needed():
                    nodes = self.poly.nodes()
                updated_any = False
                for home in self.homes_list:
                    if self.myNetatmo.update_weather_info_cloud(home):
                        updated_any = True
                    if self.myNetatmo.update_weather_info_instant(home):
                        updated_any = True
                if updated_any:
                    self.node.setDriver('GV28', int(time.time()), True, True, 151)
                for nde in nodes:
                    if nde.address != 'controller':  # but not the setup node
                        logging.debug('updating node {} data'.format(nde))
                        nde.updateISYdrivers()
            except Exception as e:
                logging.error('Exeption occcured : {}'.format(e))

    id = 'CONTROLLER'
    drivers = [
        {'driver': 'ST', 'value': 0, 'uom': 2},
        {'driver': 'GV28', 'value': 0, 'uom': 151},
        {'driver': 'GV29', 'value': 99, 'uom': 25},
        {'driver': 'GV30', 'value': 0, 'uom': 25},
    ]
    commands = {
        'UPDATE': update,
        'TESTCON': webhook_test,
        'RESTART': NetatmoWatchdogMixin.restart,
    }


if __name__ == "__main__":
    try:
        logging.info('starting')
        logging.info('Starting Netatmo Controller')
        polyglot = udi_interface.Interface([], {"enableWebhook": True})

        polyglot.start({'version': version, 'requestId': True})

        # Show the help in PG3 UI under the node's Configuration option
        polyglot.setCustomParamsDoc()

        # then you need to create the controller node
        NetatmoController(polyglot, 'controller', 'controller', 'Netatmo Weather')

        # Just sit and wait for events
        polyglot.runForever()

    except (KeyboardInterrupt, SystemExit):
        sys.exit(0)

    except Exception:
        logging.error(f"Error starting Nodeserver: {traceback.format_exc()}")
        polyglot.stop()




