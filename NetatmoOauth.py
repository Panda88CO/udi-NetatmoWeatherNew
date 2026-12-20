
#!/usr/bin/env python3

### Your external service class
'''
Your external service class can be named anything you want, and the recommended location would be the lib folder.
It would look like this:

External service sample code
Copyright (C) 2023 Universal Devices

MIT License
'''
import os
import requests
import sys
import threading
import time
import json
import urllib.parse
from pathlib import Path
from threading import Thread
#from udi_interface import LOGGER, Custom
#from oauth import OAuth
try:
    from udi_interface import LOGGER, Custom, OAuth
    logging = LOGGER
    Custom = Custom
except ImportError:
    import logging
    logging.basicConfig(level=logging.DEBUG)


INVALID_CLIENT_IDS = {'', 'enter client_id', 'enter clientid', 'client_id', 'clientid'}
INVALID_CLIENT_SECRETS = {
    '',
    'enter client_secret',
    'enter clientsecret',
    'client_secret',
    'clientsecret',
}
_SECRET_KEY_MARKERS = (
    'secret',
    'token',
    'client_id',
    'clientid',
    'authorization',
    'password',
)


def _is_valid_credential(value, invalid_set: set) -> bool:
    """Return True if value is a non-empty, non-placeholder credential string."""
    if value is None:
        return False
    cleaned = str(value).strip()
    lowered = cleaned.lower()
    if lowered in invalid_set or lowered.startswith('enter '):
        return False
    return True


def _redact_dict(data) -> dict:
    """Return a shallow dict copy with credential/token values masked."""
    if not isinstance(data, dict):
        return {}
    redacted = {}
    for key, val in data.items():
        lower_key = str(key).lower().replace('-', '_')
        if any(marker in lower_key for marker in _SECRET_KEY_MARKERS):
            redacted[key] = '***'
        else:
            redacted[key] = val
    return redacted



# Implements the API calls to your external service
# It inherits the OAuth class
class NetatmoCloud(OAuth):
    yourApiEndpoint = 'https://api.netatmo.com/api'

    def __init__(self, polyglot, scope):
        super().__init__(polyglot)
        logging.info('OAuth initializing')
        self.poly = polyglot
        self.scope = scope
        self.customParameters = Custom(self.poly, 'customparams')
        #self.scope_str = None
        self.apiEndpoint = 'https://api.netatmo.com'
        self.client_ID = None
        self.client_SECRET = None
        self._user_client_id = None
        self._user_client_secret = None
        self._oauth_ns_received = False
        self._oauth_cloudlink = True
        self._webhook_lock = threading.RLock()
        self.handleCustomParamsDone = False
        #self.customerDataHandlerDone = False
        self.customNsHandlerDone = False
        self.temp_unit = 'C'

        self.scopeList = ['read_station', 'read_magellan', 'write_magellan', 'read_bubendorff', 'write_bubendorff', 'read_smarther', 'write_smarther', 'read_thermostat','write_thermostat', 'read+_camera', 'write_camera', 'access_camera', 'read_boorbell', 'access_doorbell',
             'read_mx', 'write_mx', 'read_presence', 'write_presence', 'access_presence', 'read_homecoach', 'read_carbonmonoxidedetector', 'read_smokedetector', 'read_mhs1', 'write_mhs1']
        
        self.poly = polyglot
        #self.customParameters= Custom(polyglot, 'customparams')
        #self.Notices = Custom(self.poly, 'notices')

        logging.info('External service connectivity initialized...')
        #logging.debug('oauth : {}'.format(self.oauthConfig))

        time.sleep(1)
        #while not self.handleCustomParamsDone:
        #    logging.debug('Waiting for customParams to complete - getAccessToken')
        #    time.sleep(0.2)
        # self.getAccessToken()
    
    # The OAuth class needs to be hooked to these 3 handlers
    def customDataHandler(self, data):
        logging.debug('customDataHandler called')
        #while not self.handleCustomParamsDone:
        #    logging.debug('Waiting for customDataHandler to complete')
        #    time.sleep(1)
        super().customDataHandler(data)
        self.customDataHandlerDone = True
        logging.debug('customDataHandler Finished')

    def _extract_oauth_credentials(self, key=None, data=None):
        '''Extracts client_id, client_secret, and redirect_uri if provided by PG3 OAuth configuration.'''
        sources = []
        if isinstance(data, dict):
            sources.append((f'customNs ({key})', data))
        for attr_name in ('oauthSettings', 'oauthConfig', '_oauthConfig'):
            cfg = getattr(self, attr_name, None)
            if isinstance(cfg, dict):
                sources.append((f'self.{attr_name}', cfg))
        try:
            oauth_settings = self.getOauthSettings()
            if isinstance(oauth_settings, dict):
                sources.append(('self.getOauthSettings()', oauth_settings))
        except Exception:
            pass

        for src_name, d in sources:
            d_lower = {str(k).lower().replace(' ', '_').replace('-', '_'): v for k, v in d.items()}
            cid = d_lower.get('client_id') or d_lower.get('clientid')
            csecret = d_lower.get('client_secret') or d_lower.get('clientsecret')
            ruri = d_lower.get('redirect_uri') or d_lower.get('redirecturi')

            if _is_valid_credential(cid, INVALID_CLIENT_IDS) and not self.client_ID:
                self.client_ID = str(cid).strip()
                logging.info(f'[OAUTH CONFIG] Obtained OAuth credential from {src_name}')
            if _is_valid_credential(csecret, INVALID_CLIENT_SECRETS) and not self.client_SECRET:
                self.client_SECRET = str(csecret).strip()
                logging.info(f'[OAUTH CONFIG] Obtained OAuth credential from {src_name}')
            if ruri and str(ruri).strip() and not hasattr(self, 'redirect_URI'):
                self.redirect_URI = str(ruri).strip()

    def has_valid_credentials(self) -> bool:
        '''Return True if both client_id and client_secret are valid non-placeholders.'''
        return bool(
            _is_valid_credential(self.client_ID, INVALID_CLIENT_IDS)
            and _is_valid_credential(self.client_SECRET, INVALID_CLIENT_SECRETS)
        )

    def needs_oauth_credentials(self) -> bool:
        '''Return True when PG3 oauth config was received without valid credentials.'''
        if not (self._oauth_ns_received and self.handleCustomParamsDone):
            return False
        if self.has_valid_credentials() or self.authendicated():
            return False
        return True

    def refresh_credential_notice(self) -> None:
        '''Keep PG3 Notices aligned with OAuth credential validity.'''
        notices = getattr(self.poly, 'Notices', None)
        if notices is None:
            return
        if self.needs_oauth_credentials():
            msg = (
                'PG3 OAuth client_id/client_secret are missing or placeholders. '
                'Configure real OAuth credentials in the PG3 Store, or add valid '
                'clientID and clientSecret in Custom Configuration Parameters, save, '
                'and restart.'
            )
            if notices.get('client') != msg:
                notices['client'] = msg
            if 'auth' in notices:
                notices.delete('auth')
        elif self.has_valid_credentials() and 'client' in notices:
            notices.delete('client')

    def _sync_oauth_settings(self) -> None:
        '''Push OAuth settings (and any user credential overrides) to PG3.'''
        oauthSettingsUpdate = {
            'scope': self.scope,
            'auth_endpoint': 'https://api.netatmo.com/oauth2/authorize',
            'token_endpoint': 'https://api.netatmo.com/oauth2/token',
            'cloudlink': self._oauth_cloudlink,
            'addRedirect': True,
        }
        if self._user_client_id:
            self.client_ID = self._user_client_id
            oauthSettingsUpdate['client_id'] = self._user_client_id
        if self._user_client_secret:
            self.client_SECRET = self._user_client_secret
            oauthSettingsUpdate['client_secret'] = self._user_client_secret
        if hasattr(self, 'redirect_URI') and self.redirect_URI:
            oauthSettingsUpdate['redirect_uri'] = self.redirect_URI
        self.updateOauthSettings(oauthSettingsUpdate)
        self.refresh_credential_notice()

    def customNsHandler(self, key, data):
        logging.info(f'[OAUTH CONFIG] customNsHandler called with key="{key}"')
        super().customNsHandler(key, data)
        if key == 'oauth':
            self._oauth_ns_received = True
            if isinstance(data, dict) and data.get('cloudlink') is not None:
                self._oauth_cloudlink = bool(data['cloudlink'])
        if isinstance(data, dict):
            self._extract_oauth_credentials(key, data)
        if key == 'oauth':
            if self._user_client_id or self._user_client_secret or self.handleCustomParamsDone:
                self._sync_oauth_settings()
            else:
                self.refresh_credential_notice()
            if self.needs_oauth_credentials():
                logging.error(
                    '[OAUTH CONFIG] PG3 OAuth config has missing or placeholder '
                    'client_id/client_secret. Configure real OAuth credentials in the '
                    'PG3 Store or add valid clientID and clientSecret in Custom '
                    'Configuration Parameters, save, and restart.'
                )
        self.customNsHandlerDone = True
        logging.debug('customNsHandler Finished')

    def oauthHandler(self, token):
        logging.debug('oauthHandler called')
        while not (self.customParamsDone() and self.customNsDone()):
            logging.debug('Waiting for oauthHandler to complete')
            time.sleep(5)
        super().oauthHandler(token)
        # Brief pause to avoid race condition with Netatmo application-level authorization webhook dispatch
        time.sleep(2)
        try:
            logging.info('[WEBHOOK CONFIG] Dropping old webhook registrations before establishing new webhook...')
            self.drop_webhook()
            time.sleep(1)
            self.add_webhook()
        except Exception as e:
            logging.warning(f'[WEBHOOK] Error registering webhook in oauthHandler: {e}')
        logging.debug('oauthHandler Finished')

    def customNsDone(self):
        return(self.customNsHandlerDone)
    
    def customDateDone(self):
        return(self.customDataHandlerDone )

    def customParamsDone(self):
        return(self.handleCustomParamsDone)
    #def refresh_token(self):
    #    logging.debug('checking token for refresh')
        

    # Your service may need to access custom params as well...
    
    def main_module_enabled(self, node_name):
        logging.debug('main_module_enabled called {}'.format(node_name))
        if node_name in self.customParameters and self.customParameters[node_name] is not None:
            try:
                return int(self.customParameters[node_name]) == 1
            except (ValueError, TypeError):
                return False
        else:
            self.customParameters[node_name] = 0  # add and default to 0 (disabled) until user sets 1
            self.poly.Notices['home_id'] = 'Check config to select which home/modules should be used (1 - used, 0 - not used) - then restart'
            return False

                
    def customParamsHandler(self, userParams):
        userParams = userParams or {}
        self.customParameters.load(userParams)
        logging.debug(f'customParamsHandler called {_redact_dict(userParams)}')

        # Check if user explicitly provided clientID in custom parameters (optional override)
        client_id_val = userParams.get('clientID') if 'clientID' in userParams else userParams.get('ClientID')
        if client_id_val is None:
            client_id_val = (
                self.customParameters['clientID']
                if 'clientID' in self.customParameters
                else (self.customParameters['ClientID'] if 'ClientID' in self.customParameters else None)
            )
        if client_id_val is not None:
            if _is_valid_credential(client_id_val, INVALID_CLIENT_IDS):
                cleaned_id = str(client_id_val).strip()
                self._user_client_id = cleaned_id
                self.client_ID = cleaned_id
            else:
                self._user_client_id = None
                self.client_ID = None
                if 'clientID' in self.customParameters:
                    self.customParameters.delete('clientID')
                if 'ClientID' in self.customParameters:
                    self.customParameters.delete('ClientID')
        else:
            self._user_client_id = None

        # Check if user explicitly provided clientSecret in custom parameters (optional override)
        client_secret_val = (
            userParams.get('clientSecret')
            if 'clientSecret' in userParams
            else userParams.get('ClientSecret')
        )
        if client_secret_val is None:
            client_secret_val = (
                self.customParameters['clientSecret']
                if 'clientSecret' in self.customParameters
                else (self.customParameters['ClientSecret'] if 'ClientSecret' in self.customParameters else None)
            )
        if client_secret_val is not None:
            if _is_valid_credential(client_secret_val, INVALID_CLIENT_SECRETS):
                cleaned_secret = str(client_secret_val).strip()
                self._user_client_secret = cleaned_secret
                self.client_SECRET = cleaned_secret
            else:
                self._user_client_secret = None
                self.client_SECRET = None
                if 'clientSecret' in self.customParameters:
                    self.customParameters.delete('clientSecret')
                if 'ClientSecret' in self.customParameters:
                    self.customParameters.delete('ClientSecret')
        else:
            self._user_client_secret = None

        # Fall back to credentials provided via PG3 OAuth Configuration when no user override is set
        self._extract_oauth_credentials()

        if "TEMP_UNIT" in self.customParameters and self.customParameters['TEMP_UNIT']:
            self.temp_unit = str(self.customParameters['TEMP_UNIT'])[0].upper()
        else:
            self.temp_unit = 'C'
            self.customParameters['TEMP_UNIT'] = 'C'

        if 'WEBHOOK_URL' in self.customParameters:
            self.customParameters.delete('WEBHOOK_URL')

        reserved_keys = {
            'clientID',
            'ClientID',
            'clientSecret',
            'ClientSecret',
            'TEMP_UNIT',
            'WEBHOOK_URL',
            'WATCHDOG_TIMEOUT',
        }
        for key, val in userParams.items():
            if key not in reserved_keys:
                try:
                    if int(val) == 1 and 'home_id' in self.poly.Notices:
                        self.poly.Notices.delete('home_id')
                        break
                except (ValueError, TypeError):
                    pass

        self.handleCustomParamsDone = True
        self._sync_oauth_settings()
        if self.needs_oauth_credentials():
            logging.error(
                '[OAUTH CONFIG] PG3 OAuth config has missing or placeholder '
                'client_id/client_secret. Configure real OAuth credentials in the '
                'PG3 Store or add valid clientID and clientSecret in Custom '
                'Configuration Parameters, save, and restart.'
            )
        elif 'client' in self.poly.Notices:
            self.poly.Notices.delete('client')

        #self.updateOauthConfig()
        #self.myParamBoolean = ('myParam' in self.customParametersand self.customParameters['myParam'].lower() == 'true')
        #logging.info(f"My param boolean: { self.myParamBoolean }")
    

    def add_to_parameters(self,  key, value):
        '''add_to_parameters'''
        self.customParameters[key] = value

    def check_parameters(self, key, value):
        '''check_parameters'''
        if key in self.customParameters:
            return(self.customParameters[key]  == value)
        else:
            return(False)
    
    def authendicated(self):
        try:
            logging.debug('authendicated - {}'.format(self.getOauthSettings()))
            self.getAccessToken()
            return(True)
        except ValueError as err:
            logging.warning('Access token is not yet available. Please authenticate.')
            #self.poly.Notices['auth'] = 'Please initiate authentication'
            return (False)
        

    def setOauthScope(self, scope):
        oauthSettingsUpdate = {}
        logging.debug('Set Scope to {}'.format(scope))
        oauthSettingsUpdate['scope'] = str(scope)
        self.updateOauthSettings(oauthSettingsUpdate)
    
    def setOauthName(self, name):
        oauthSettingsUpdate = {} 
        logging.debug('Set name to {}'.format(name))
        oauthSettingsUpdate['name'] = str(name)
        self.updateOauthSettings(oauthSettingsUpdate)
    
    '''
    def _insert_refreshToken(self, refresh_token, clientId, clientSecret):
        data = {
                'grant_type': 'refresh_token',
                'refresh_token': refresh_token,
                'client_id': clientId,
                'client_secret':  clientSecret
                }
        try:
            response = requests.post('https://api.netatmo.com/oauth2/token' , data=data)
            response.raise_for_status()
            token = response.json()
            logging.info('Refreshing tokens successful')
            logging.debug(f"Token refresh result [{ type(token) }]: { token }")
            self._saveToken(token)
            return('Success')
          
        except requests.exceptions.HTTPError as error:
            logging.error(f"Failed to refresh  token: { error }")
            return(None)
            # NOTE: If refresh tokens fails, we keep the existing tokens available.
    '''

    # Call your external service API
    def _callApi(self, method='GET', url=None, body=None):
        # When calling an API, get the access token (it will be refreshed if necessary)
        try:
            accessToken = self.getAccessToken()
        except ValueError as err:
            logging.warning('Access token is not yet available. Please authenticate.')
            self.poly.Notices['auth'] = 'Please initiate authentication'
            return None
        if accessToken is None:
            logging.error('Access token is not available')
            return None

        if url is None:
            logging.error('url is required')
            return None

        if url.startswith('http://') or url.startswith('https://'):
            completeUrl = url
        elif url.startswith('/webhooks/'):
            completeUrl = 'https://api.netatmo.com' + url
        else:
            completeUrl = self.yourApiEndpoint + url

        headers = {
            'Authorization': f"Bearer { accessToken }"
        }

        if method in ['PATCH'] and body is None:
            logging.error(f"body is required when using { method } { completeUrl }")
        logging.debug(f'API call: {method} {completeUrl}')

        max_attempts = 3
        retry_statuses = {429, 500, 502, 503, 504}
        for attempt in range(1, max_attempts + 1):
            try:
                if method == 'GET':
                    response = requests.get(completeUrl, headers=headers, timeout=15)
                elif method == 'DELETE':
                    response = requests.delete(completeUrl, headers=headers, timeout=15)
                elif method == 'PATCH':
                    response = requests.patch(completeUrl, headers=headers, json=body, timeout=15)
                elif method == 'POST':
                    if body is not None:
                        response = requests.post(completeUrl, headers=headers, json=body, timeout=15)
                    else:
                        response = requests.post(completeUrl, headers=headers, timeout=15)
                elif method == 'PUT':
                    if body is not None:
                        response = requests.put(completeUrl, headers=headers, json=body, timeout=15)
                    else:
                        response = requests.put(completeUrl, headers=headers, timeout=15)

                status_code = getattr(response, 'status_code', None)
                if status_code == 406 and '/dropwebhook' in completeUrl:
                    logging.info(f"Call {method} {completeUrl} returned HTTP 406 (no legacy webhook to drop)")
                    return None
                if status_code in retry_statuses and attempt < max_attempts:
                    delay = 1.5 * attempt
                    logging.warning(
                        f"Call {method} {completeUrl} returned HTTP {status_code} "
                        f"(attempt {attempt}/{max_attempts}); retrying in {delay}s..."
                    )
                    time.sleep(delay)
                    continue

                response.raise_for_status()
                try:
                    return response.json()
                except requests.exceptions.JSONDecodeError:
                    return response.text

            except requests.exceptions.HTTPError as error:
                status_code = error.response.status_code if error.response is not None else None
                if status_code == 409:
                    logging.info(f"Call {method} {completeUrl} returned HTTP 409 (Conflict - already registered)")
                    return {'status': 'ok', 'code': 409, 'message': 'already_registered'}
                if status_code == 406 and '/dropwebhook' in completeUrl:
                    logging.info(f"Call {method} {completeUrl} returned HTTP 406 (no legacy webhook to drop)")
                    return None
                if status_code in retry_statuses and attempt < max_attempts:
                    delay = 1.5 * attempt
                    logging.warning(
                        f"Call {method} {completeUrl} failed with HTTP {status_code} "
                        f"(attempt {attempt}/{max_attempts}); retrying in {delay}s..."
                    )
                    time.sleep(delay)
                    continue
                logging.error(f"Call { method } { completeUrl } failed: { error }")
                return None
            except requests.exceptions.RequestException as error:
                if attempt < max_attempts:
                    delay = 1.5 * attempt
                    logging.warning(
                        f"Request {method} {completeUrl} failed ({error}) "
                        f"(attempt {attempt}/{max_attempts}); retrying in {delay}s..."
                    )
                    time.sleep(delay)
                    continue
                logging.error(f"Request { method } { completeUrl } failed: { error }")
                return None
        return None

    def get_portal_webhook_url(self):
        try:
            config = self.poly.getConfig()
            uuid = config.get('uuid')
            slot = config.get('profileNum')
            if uuid and slot is not None:
                return f"https://my.isy.io/api/eisy/pg3/webhook/noresponse/{uuid}/{slot}"
        except Exception as e:
            logging.error(f"Error building portal webhook URL: {e}")
        return None

    def get_webhook_url(self):
        return self.get_portal_webhook_url()

    def testWebhook(self, body):
        config = self.poly.getConfig()
        uuid = config['uuid']
        slot = config['profileNum']
        headers = {
            "Content-Type": "application/json"
        }
        completeUrl = f"https://my.isy.io/api/eisy/pg3/webhook/noresponse/{uuid}/{slot}"
        logging.info(f'[WEBHOOK TEST] Calling { completeUrl } with body: { body }')
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                response = requests.post(completeUrl, headers=headers, json=body, timeout=10)
                response.raise_for_status()
                try:
                    res_data = response.json()
                except requests.exceptions.JSONDecodeError:
                    res_data = response.text
                logging.info(f'[WEBHOOK TEST] ISY Portal test response: {res_data}')
                return res_data
            except requests.exceptions.HTTPError as error:
                logging.error(f"[WEBHOOK TEST] Call post { completeUrl } failed: { error }")
                if error.response is not None and error.response.status_code == 503:
                    logging.error('Error 503: The MQTT connection to the IoX for this UUID is not online - check that remote connections is active in the ISY Portal on the PG3 -> Remote Connection page.')
                    logging.error('Make sure this work at https://my.isy.io -> Select Tool | PG3 | Remote connection. It should read "Current status: Connected". Note that it may take up to a minute after switching it on to take effect.')
                elif error.response is not None and error.response.status_code == 423:
                    logging.error('Error 423: The UUID is not found in your portal account or does not have an active license')
                if attempt < max_attempts and error.response is not None and error.response.status_code in {429, 500, 502, 503, 504}:
                    delay = 2 * attempt
                    logging.warning(f"[WEBHOOK TEST] Webhook test HTTP {error.response.status_code} (attempt {attempt}/{max_attempts}); retrying in {delay}s...")
                    time.sleep(delay)
                    continue
                raise error
            except requests.exceptions.RequestException as error:
                if attempt < max_attempts:
                    delay = 2 * attempt
                    logging.warning(f"[WEBHOOK TEST] Webhook test request failed ({error}) (attempt {attempt}/{max_attempts}); retrying in {delay}s...")
                    time.sleep(delay)
                    continue
                raise error

    def get_webhooks(self):
        logging.info('[WEBHOOK CONFIG] Checking registered webhooks via GET https://api.netatmo.com/webhooks/v1/ ...')
        res = self._callApi('GET', '/webhooks/v1/')
        logging.info(f'[WEBHOOK CONFIG] Current Netatmo webhooks: {res}')
        return res

    def _is_webhook_success(self, res) -> bool:
        return res is not None and not (
            isinstance(res, dict) and (res.get('error') or res.get('status') == 'error')
        )

    def add_webhook(self, webhook_url=None, force=False):
        with self._webhook_lock:
            if webhook_url is None:
                webhook_url = self.get_webhook_url()
            logging.info(f'[WEBHOOK CONFIG] add_webhook called for URL: {webhook_url} (force={force})')
            if not webhook_url:
                logging.error('[WEBHOOK CONFIG] No webhook URL available to register with Netatmo')
                return False

            has_other_webhook = False
            if force:
                logging.info('[WEBHOOK CONFIG] Force re-registration requested; dropping previous webhooks first')
                self.drop_webhook()
                time.sleep(1)
            else:
                # Check existing webhooks first
                try:
                    current_webhooks = self.get_webhooks()
                    logging.info(f'[WEBHOOK CONFIG] Existing webhooks before add: {current_webhooks}')
                    if isinstance(current_webhooks, dict):
                        body_list = current_webhooks.get('body', [])
                        if isinstance(body_list, list):
                            other_urls = []
                            for wh in body_list:
                                if not isinstance(wh, dict):
                                    continue
                                existing_url = wh.get('url')
                                if existing_url == webhook_url:
                                    logging.info(f'[WEBHOOK CONFIG] Webhook URL {webhook_url} is already registered on Netatmo!')
                                    return True
                                if existing_url:
                                    other_urls.append(existing_url)
                            if other_urls:
                                has_other_webhook = True
                                logging.info(
                                    f'[WEBHOOK CONFIG] Existing Netatmo webhook points to a different URL '
                                    f'({other_urls}); replacing with {webhook_url}'
                                )
                except Exception as e:
                    logging.warning(f'[WEBHOOK CONFIG] Could not retrieve existing webhooks: {e}')

            if has_other_webhook:
                res_put = self._callApi('PUT', '/webhooks/v1/', body={'url': webhook_url})
                put_is_409 = isinstance(res_put, dict) and res_put.get('code') == 409
                logging.info(f'[WEBHOOK CONFIG] Modern PUT /webhooks/v1/ response: {res_put}')
                if self._is_webhook_success(res_put) and not put_is_409:
                    logging.info(f'[WEBHOOK CONFIG] Replaced Netatmo webhook via PUT /webhooks/v1/: {webhook_url}')
                    return True
                logging.warning(
                    f'[WEBHOOK CONFIG] PUT /webhooks/v1/ did not replace mismatched webhook; '
                    f'dropping existing webhook before re-registering {webhook_url}'
                )
                self.drop_webhook()
                time.sleep(1)

            # 1. Try modern Netatmo endpoint (POST /webhooks/v1/ with JSON body {"url": webhook_url})
            logging.info('[WEBHOOK CONFIG] Attempting registration via POST https://api.netatmo.com/webhooks/v1/ ...')
            res_v1 = self._callApi('POST', '/webhooks/v1/', body={'url': webhook_url})
            logging.info(f'[WEBHOOK CONFIG] Modern POST /webhooks/v1/ response: {res_v1}')
            is_409 = isinstance(res_v1, dict) and res_v1.get('code') == 409
            if self._is_webhook_success(res_v1) and not is_409:
                logging.info(f'[WEBHOOK CONFIG] Successfully registered modern Netatmo webhook: {webhook_url}')
                return True
            if is_409:
                logging.info(
                    f'[WEBHOOK CONFIG] POST /webhooks/v1/ returned HTTP 409; updating existing webhook to {webhook_url}'
                )
                res_put = self._callApi('PUT', '/webhooks/v1/', body={'url': webhook_url})
                put_is_409 = isinstance(res_put, dict) and res_put.get('code') == 409
                if self._is_webhook_success(res_put) and not put_is_409:
                    logging.info(f'[WEBHOOK CONFIG] Successfully replaced Netatmo webhook via PUT /webhooks/v1/: {webhook_url}')
                    return True
                self.drop_webhook()
                time.sleep(1)
                res_retry = self._callApi('POST', '/webhooks/v1/', body={'url': webhook_url})
                retry_is_409 = isinstance(res_retry, dict) and res_retry.get('code') == 409
                if self._is_webhook_success(res_retry) and not retry_is_409:
                    logging.info(f'[WEBHOOK CONFIG] Registered Netatmo webhook via POST /webhooks/v1/ after drop: {webhook_url}')
                    return True

            # 2. Try modern Netatmo replace endpoint (PUT /webhooks/v1/ with JSON body {"url": webhook_url})
            if not has_other_webhook and not is_409:
                logging.info('[WEBHOOK CONFIG] Fallback: Attempting replace via PUT https://api.netatmo.com/webhooks/v1/ ...')
                res_put = self._callApi('PUT', '/webhooks/v1/', body={'url': webhook_url})
                put_is_409 = isinstance(res_put, dict) and res_put.get('code') == 409
                logging.info(f'[WEBHOOK CONFIG] Modern PUT /webhooks/v1/ response: {res_put}')
                if self._is_webhook_success(res_put) and not put_is_409:
                    logging.info(f'[WEBHOOK CONFIG] Successfully replaced Netatmo webhook via PUT: {webhook_url}')
                    return True

            # 3. Try legacy /api/addwebhook endpoint as fallback
            encoded_url = urllib.parse.quote_plus(webhook_url)
            logging.info(f'[WEBHOOK CONFIG] Fallback: Calling legacy POST /api/addwebhook?url={encoded_url}')
            res_default = self._callApi('POST', f'/addwebhook?url={encoded_url}')
            logging.info(f'[WEBHOOK CONFIG] Legacy /addwebhook response: {res_default}')
            if isinstance(res_default, dict) and res_default.get('status') == 'ok':
                logging.info(f'[WEBHOOK CONFIG] Successfully registered Netatmo webhook via /addwebhook: {webhook_url}')
                return True

            # 4. Try legacy /api/addwebhook?app_type=app_station as fallback
            logging.info(f'[WEBHOOK CONFIG] Fallback: Calling legacy POST /api/addwebhook?url={encoded_url}&app_type=app_station')
            res_station = self._callApi('POST', f'/addwebhook?url={encoded_url}&app_type=app_station')
            logging.info(f'[WEBHOOK CONFIG] Legacy /addwebhook?app_type=app_station response: {res_station}')
            if isinstance(res_station, dict) and res_station.get('status') == 'ok':
                logging.info(f'[WEBHOOK CONFIG] Successfully registered Netatmo webhook via app_station: {webhook_url}')
                return True

            logging.warning('[WEBHOOK CONFIG] All webhook registration attempts failed or returned unexpected response')
            return False

    def drop_webhook(self):
        with self._webhook_lock:
            logging.info('[WEBHOOK CONFIG] drop_webhook called')
            res_v1 = self._callApi('DELETE', '/webhooks/v1/')
            logging.info(f'[WEBHOOK CONFIG] Modern DELETE /webhooks/v1/ response: {res_v1}')
            if self._is_webhook_success(res_v1):
                logging.info('[WEBHOOK CONFIG] Dropped Netatmo webhook via DELETE /webhooks/v1/')
                return True
            res_legacy = self._callApi('POST', '/dropwebhook')
            logging.info(f'[WEBHOOK CONFIG] Legacy /dropwebhook response: {res_legacy}')
            if isinstance(res_legacy, dict) and res_legacy.get('status') == 'ok':
                return True
            res_station = self._callApi('POST', '/dropwebhook?app_type=app_station')
            logging.info(f'[WEBHOOK CONFIG] Legacy /dropwebhook?app_type=app_station response: {res_station}')
            return True

    # Then implement your service specific APIs
    '''
    def getAllDevices(self):
        return self._callApi(url='/devices')

    def unsubscribe(self):
        return self._callApi(method='DELETE', url='/subscription')

    def getUserInfo(self):
        return self._callApi(url='/user/info')
    '''
    '''
    def updateOauthConfig(self):
        logging.debug('updateOauthConfig')
        logging.debug(' {} {} {}'.format(self.client_ID,self.client_SECRET, self.scope_str  ))
        self.addOauthParameter('client_id',self.client_ID )
        self.addOauthParameter('client_secret',self.client_SECRET )
        self.addOauthParameter('scope','read_station' )
        #self.addOauthParameter('state','dette er en test' )
        #self.addOauthParameter('redirect_uri','https://my.isy/io/api/cloudlink/redirect' )
        self.addOauthParameter('name','Netatmo Weather' )
        self.addOauthParameter('cloudlink', True )
        self.addOauthParameter('addRedirect', True )
        logging.debug('updateOauthConfig = {}'.format(self.oauthConfig))
    '''
### Main node server code

    #def set_temp_unit(self, value):
    #    self.temp_unit = value

    
    def get_weather_info(self):
        logging.debug('get_weather_info')
        api_str = '/getstationsdata'
        res = self._callApi('GET', api_str )
        logging.debug(res)

    def get_weather_info2(self):
        logging.debug('get_weather_info')
        api_str = '/homestatus'
        res = self._callApi('GET', api_str )
        logging.debug(res)

    def process_homes_data(self, net_system):
        homes_list = {}
        if not net_system or 'homes' not in net_system:
            return homes_list
        for home in range(0, len(net_system['homes'])):
            tmp = net_system['homes'][home]
            homes_list[tmp['id']] = {}
            homes_list[tmp['id']]['name'] = tmp.get('name', tmp['id'])
            homes_list[tmp['id']]['modules'] = {}
            homes_list[tmp['id']]['module_types'] = []
            if 'modules' in tmp:
                for mod in range(0, len(tmp['modules'])):
                    homes_list[tmp['id']]['modules'][tmp['modules'][mod]['id']] = tmp['modules'][mod]
                    homes_list[tmp['id']]['module_types'].append(tmp['modules'][mod]['type'])
        return homes_list

    def process_stations_data(self, stations_body):
        homes_list = {}
        if not stations_body or 'devices' not in stations_body:
            return homes_list
        for dev in stations_body.get('devices', []):
            dev_id = dev.get('_id') or dev.get('id')
            if not dev_id:
                continue
            home_id = dev.get('home_id') or dev_id
            main_name = dev.get('module_name') or dev.get('name') or dev_id
            home_name = dev.get('home_name')
            if not home_name:
                station_name = dev.get('station_name', home_id)
                suffix = f' ({main_name})'
                if isinstance(station_name, str) and station_name.endswith(suffix):
                    home_name = station_name[:-len(suffix)]
                else:
                    home_name = station_name
            if home_id not in homes_list:
                homes_list[home_id] = {
                    'name': home_name,
                    'modules': {},
                    'module_types': [],
                }
            bridged_ids = []
            for sub in dev.get('modules', []):
                sub_id = sub.get('_id') or sub.get('id')
                if not sub_id:
                    continue
                sub_type = sub.get('type')
                sub_name = sub.get('module_name') or sub.get('name') or sub_id
                bridged_ids.append(sub_id)
                homes_list[home_id]['modules'][sub_id] = {
                    'id': sub_id,
                    'type': sub_type,
                    'name': sub_name,
                    'bridge': dev_id,
                }
                if sub_type:
                    homes_list[home_id]['module_types'].append(sub_type)
            main_type = dev.get('type', 'NAMain')
            homes_list[home_id]['modules'][dev_id] = {
                'id': dev_id,
                'type': main_type,
                'name': main_name,
                'modules_bridged': bridged_ids,
            }
            homes_list[home_id]['module_types'].append(main_type)
        return homes_list

    def get_homes_info(self):
        logging.debug('get_home_info')
        api_str = '/homesdata'
        temp = self._callApi('GET', api_str)
        if temp and 'body' in temp:
            self.netatmo_systems = temp['body']
            logging.debug(self.netatmo_systems)
            self.homes_list = self.process_homes_data(self.netatmo_systems)
            if self.homes_list:
                return self.homes_list
        logging.warning('Falling back to /getstationsdata to discover weather stations')
        stations_resp = self._callApi('GET', '/getstationsdata?get_favorites=false')
        if stations_resp and 'body' in stations_resp:
            self.netatmo_systems = stations_resp['body']
            self.homes_list = self.process_stations_data(self.netatmo_systems)
            return self.homes_list
        self.homes_list = {}
        return self.homes_list

    def get_home_status(self, home_id):
        status = {}
        logging.debug('get_home_status')
        try:
            if home_id:
                home_id_str = urllib.parse.quote_plus(home_id)
                api_str = '/homestatus?home_id=' + str(home_id_str)
            else:
                return None

            tmp = self._callApi('GET', api_str)
            if tmp and 'body' in tmp:
                meas_time = int(tmp.get('time_server', int(time.time())))
                tmp_body = tmp['body']
                if 'errors' not in tmp_body and 'home' in tmp_body:
                    home_data = tmp_body['home']
                    status[home_id] = home_id
                    if 'modules' in home_data:
                        status['modules'] = {}
                        status['module_types'] = []
                        for mod in range(0, len(home_data['modules'])):
                            mod_entry = dict(home_data['modules'][mod])
                            if 'ts' not in mod_entry:
                                mod_entry['ts'] = mod_entry.get('last_seen', meas_time)
                            if 'reachable' not in mod_entry:
                                mod_entry['reachable'] = True
                            status['modules'][mod_entry['id']] = mod_entry
                            status['module_types'].append(mod_entry['type'])
                    logging.debug(status)
                else:
                    status['error'] = tmp_body.get('errors') or tmp_body.get('error')

                return status
            return None
        except Exception as e:
            logging.error('Error get home status : {}'.format(e))
            return None

    def get_modules(self, home_id):
        '''get_modules'''
        logging.debug('get_modules')
        if home_id in self.homes_list:
            # Find relevan modules
            return(self.homes_list[home_id]['modules'])
        
    def get_module_types(self, home_id):
        '''get_module_types'''
        if home_id in self.homes_list:
            return(self.homes_list[home_id]['module_types'])

    def get_home_name(self, home_id):
        '''get_home_name'''
        if home_id in self.homes_list:
            return(self.homes_list[home_id]['name'])

    def get_modules_present(self, home_id):
        '''get_modules_present'''
        logging.debug('get_modules_present')
        modules = {}
        if home_id in self.homes_list:
            for tmp in range(0,len(self.homes_list[home_id]['modules'])):
                modules[tmp[id]] = tmp
        return(modules)
    
    def get_sub_modules(self, home_id, main_module_id):
        '''get_sub_modules'''
        logging.debug('get_sub_modules')
        if home_id in  self.homes_list:
            if main_module_id in self.homes_list[home_id]['modules']:
                if 'modules_bridged' in self.homes_list[home_id]['modules'][main_module_id]:
                    return(self.homes_list[home_id]['modules'][main_module_id]['modules_bridged'])

    def get_module_info(self, home_id, module_id):
        '''get_module_info'''
        logging.debug('get_module_info')
        if home_id in  self.homes_list:
            if module_id in self.homes_list[home_id]['modules']:
                return(self.homes_list[home_id]['modules'][module_id])


    def _get_modules(self, home_id, mod_type_lst):
        '''get list of weather modules of type attached to house_id'''
        try:
            mod_dict = {}
            if home_id in self.homes_list:
               for module in self.homes_list[home_id]['modules']:
                    if self.homes_list[home_id]['modules'][module]['type'] in mod_type_lst:
                        mod_dict[module] = {}
                        if 'name' in  self.homes_list[home_id]['modules'][module]:
                            mod_dict[module]['name'] = self.homes_list[home_id]['modules'][module]['name']
                        else:
                            mod_dict[module]['name'] = self.homes_list[home_id]['modules'][module]['id']
                    


                    
            else:
                logging.error('No data found for {} {}'.format(home_id, mod_type_lst))
            return(mod_dict)
    
        except Exception as e:
            logging.error('Exception : {}'.format(e))
            return(None)


class NetatmoWatchdogMixin:
    """Mixin adding external RESTART command and webhook-safe self-healing watchdog."""

    def _init_watchdog_state(
        self,
        check_interval: float = 30.0,
        op_timeout: float = 180.0,
        startup_grace: float = 300.0,
        max_restarts_per_hour: int = 3,
        healthy_reset_seconds: float = 600.0,
        restart_delay: float = 2.0,
        escalation_timeout: float = 15.0,
        state_file: Path = None,
    ) -> None:
        self._watchdog_check_interval = check_interval
        self._watchdog_op_timeout = op_timeout
        self._watchdog_startup_grace = startup_grace
        self._watchdog_max_restarts_per_hour = max_restarts_per_hour
        self._watchdog_healthy_reset_seconds = healthy_reset_seconds
        self._watchdog_restart_delay = restart_delay
        self._watchdog_escalation_timeout = escalation_timeout
        self._watchdog_state_file = (
            Path(state_file)
            if state_file is not None
            else (Path(__file__).resolve().parent / ".watchdog_restarts.json")
        )
        now = time.monotonic()
        self._watchdog_started_ts = now
        self._last_pg3_activity_ts = getattr(self, "_last_pg3_activity_ts", now)
        self._active_poll_started_ts = None
        self._active_op_name = None
        self._watchdog_stop_event = threading.Event()
        self._watchdog_thread = None
        self._watchdog_budget_cleared = False
        self._watchdog_cap_notified = False
        self._restart_lock = threading.Lock()
        self._restarting = False
        self._restart_timer = None
        self._escalation_timer = None

    def _start_watchdog(self) -> None:
        self._watchdog_stop_event.clear()
        now = time.monotonic()
        self._watchdog_started_ts = now
        self._last_pg3_activity_ts = now
        self._worker_loop_ts = now
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = Thread(
                target=self._watchdog_loop,
                name="NetatmoWatchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

    def _stop_watchdog(self) -> None:
        self._watchdog_stop_event.set()
        if self._restart_timer is not None:
            self._restart_timer.cancel()
            self._restart_timer = None
        if self._escalation_timer is not None:
            self._escalation_timer.cancel()
            self._escalation_timer = None

    def _mark_poll_start(self, polltype: str) -> None:
        now = time.monotonic()
        self._last_pg3_activity_ts = now
        self._active_poll_started_ts = now
        self._active_op_name = f"systemPoll({polltype})"

    def _mark_poll_end(self) -> None:
        self._active_poll_started_ts = None
        self._active_op_name = None
        self._last_pg3_activity_ts = time.monotonic()

    def _get_pg3_short_poll(self) -> int:
        try:
            config = self.poly.getConfig()
            if isinstance(config, dict) and config.get("shortPoll") is not None:
                return int(config["shortPoll"])
        except Exception:
            pass
        return 300

    def _get_watchdog_timeout_override(self):
        params = getattr(getattr(self, "myNetatmo", None), "customParameters", None)
        if params is None or "WATCHDOG_TIMEOUT" not in params:
            return None
        raw = params["WATCHDOG_TIMEOUT"]
        if raw is None or str(raw).strip() == "":
            return None
        try:
            return float(str(raw).strip())
        except (TypeError, ValueError):
            return None

    def _is_watchdog_disabled(self) -> bool:
        override = self._get_watchdog_timeout_override()
        return override is not None and override <= 0

    def _get_missed_poll_timeout(self) -> float:
        override = self._get_watchdog_timeout_override()
        if override is not None:
            return 0.0 if override <= 0 else float(override)
        short_poll = self._get_pg3_short_poll()
        if short_poll <= 0:
            return 0.0
        return float(max(3 * short_poll, 900))

    def _load_watchdog_restarts(self, now_wall: float = None) -> list:
        if now_wall is None:
            now_wall = time.time()
        try:
            if not self._watchdog_state_file.exists():
                return []
            data = json.loads(self._watchdog_state_file.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            return [
                float(ts)
                for ts in data
                if isinstance(ts, (int, float)) and 0 <= (now_wall - float(ts)) < 3600
            ]
        except Exception:
            return []

    def _record_watchdog_restart(self, now_wall: float = None) -> list:
        if now_wall is None:
            now_wall = time.time()
        recent = self._load_watchdog_restarts(now_wall)
        recent.append(float(now_wall))
        try:
            self._watchdog_state_file.write_text(
                json.dumps(recent), encoding="utf-8"
            )
        except Exception as err:
            logging.warning(f"[WATCHDOG] Could not persist restart state: {err}")
        return recent

    def _clear_watchdog_restarts(self) -> None:
        try:
            if self._watchdog_state_file.exists():
                self._watchdog_state_file.unlink()
        except Exception:
            pass
        self._watchdog_cap_notified = False
        notices = getattr(getattr(self, "poly", None), "Notices", None)
        if notices is not None and "watchdog" in notices:
            notices.delete("watchdog")

    def _check_watchdog_once(self, now_mono: float = None, now_wall: float = None):
        if now_mono is None:
            now_mono = time.monotonic()
        if now_wall is None:
            now_wall = time.time()
        if self._restarting or self._is_watchdog_disabled():
            return None
        if not getattr(self, "nodeDefineDone", False):
            return None
        if (
            hasattr(self, "myNetatmo")
            and hasattr(self.myNetatmo, "authendicated")
            and not self.myNetatmo.authendicated()
        ):
            self._last_pg3_activity_ts = now_mono
            return None
        if (
            not self._watchdog_budget_cleared
            and (now_mono - self._watchdog_started_ts)
            >= self._watchdog_healthy_reset_seconds
        ):
            self._clear_watchdog_restarts()
            self._watchdog_budget_cleared = True
        if (now_mono - self._watchdog_started_ts) < self._watchdog_startup_grace:
            return None

        # 1. Stuck in-flight poll
        if (
            self._active_poll_started_ts is not None
            and (now_mono - self._active_poll_started_ts) > self._watchdog_op_timeout
        ):
            elapsed = int(now_mono - self._active_poll_started_ts)
            return f"{self._active_op_name or 'systemPoll'} stuck for {elapsed}s"

        # 2. Dead or stuck webhook worker thread (independent of webhook arrival)
        msg_thread = getattr(self, "message_thread", None)
        if msg_thread is not None and not getattr(
            self, "stop_processing_messages", False
        ):
            if not msg_thread.is_alive():
                return "Webhook worker thread died unexpectedly"
            worker_ts = getattr(self, "_worker_loop_ts", None)
            if worker_ts is not None and (now_mono - worker_ts) > self._watchdog_op_timeout:
                elapsed = int(now_mono - worker_ts)
                return f"Webhook worker thread unresponsive for {elapsed}s"

        # 3. Missed PG3x polls (uses dynamic shortPoll; webhooks are bonus positive signal only)
        missed_poll_timeout = self._get_missed_poll_timeout()
        if missed_poll_timeout > 0 and (
            now_mono - self._last_pg3_activity_ts
        ) > missed_poll_timeout:
            elapsed = int(now_mono - self._last_pg3_activity_ts)
            return f"No PG3x poll activity for {elapsed}s (threshold {int(missed_poll_timeout)}s)"

        return None

    def _handle_watchdog_trigger(self, reason: str, now_wall: float = None) -> bool:
        recent = self._load_watchdog_restarts(now_wall)
        if len(recent) >= self._watchdog_max_restarts_per_hour:
            logging.error(
                f"[WATCHDOG] Restart cap reached ({len(recent)}/{self._watchdog_max_restarts_per_hour} "
                f"in past hour); not restarting for: {reason}"
            )
            if not self._watchdog_cap_notified:
                notices = getattr(getattr(self, "poly", None), "Notices", None)
                if notices is not None:
                    notices["watchdog"] = (
                        f"Watchdog paused after {self._watchdog_max_restarts_per_hour} restarts "
                        f"in 1 hour ({reason}). Check logs and restart manually."
                    )
                self._watchdog_cap_notified = True
            return False

        self._record_watchdog_restart(now_wall)
        logging.error(f"[WATCHDOG] Triggering plugin restart: {reason}")
        return self._schedule_restart(
            reason=f"watchdog: {reason}", escalate_on_hang=True
        )

    def _watchdog_loop(self) -> None:
        while not self._watchdog_stop_event.wait(self._watchdog_check_interval):
            try:
                reason = self._check_watchdog_once()
                if reason:
                    self._handle_watchdog_trigger(reason)
            except Exception as err:
                logging.error(f"[WATCHDOG] Error in watchdog loop: {err}")

    def restart(self, command=None) -> bool:
        logging.info("[RESTART] Restart Plugin command received")
        self._clear_watchdog_restarts()
        return self._schedule_restart(
            reason="IoX RESTART command", escalate_on_hang=False
        )

    def _schedule_restart(self, reason: str, escalate_on_hang: bool = False) -> bool:
        with self._restart_lock:
            if self._restarting:
                logging.info(
                    f"[RESTART] Restart already scheduled; ignoring request ({reason})"
                )
                return False
            self._restarting = True
        self._watchdog_stop_event.set()
        timer = threading.Timer(
            self._watchdog_restart_delay,
            self._execute_restart,
            args=(reason, escalate_on_hang),
        )
        timer.daemon = True
        self._restart_timer = timer
        timer.start()
        return True

    def _execute_restart(self, reason: str, escalate_on_hang: bool = False) -> None:
        logging.warning(f"[RESTART] Executing plugin restart ({reason})")
        restarter = getattr(getattr(self, "poly", None), "restart", None)
        if callable(restarter):
            if escalate_on_hang and self._watchdog_escalation_timeout > 0:
                esc_timer = threading.Timer(
                    self._watchdog_escalation_timeout,
                    self._execv_restart,
                    args=(f"escalation after poly.restart timeout: {reason}",),
                )
                esc_timer.daemon = True
                self._escalation_timer = esc_timer
                esc_timer.start()
            try:
                restarter()
            except Exception as err:
                logging.error(
                    f"[RESTART] poly.restart() failed ({err}); falling back to os.execv"
                )
                self._execv_restart(reason)
        else:
            self._execv_restart(reason)

    def _execv_restart(self, reason: str) -> None:
        logging.warning(f"[RESTART] Replacing process via os.execv ({reason})")
        for stream in (sys.stdout, sys.stderr):
            try:
                if stream is not None:
                    stream.flush()
            except Exception:
                pass
        try:
            for handler in getattr(logging, "handlers", ()):
                try:
                    handler.flush()
                except Exception:
                    pass
        except Exception:
            pass
        os.execv(sys.executable, [sys.executable] + sys.argv)