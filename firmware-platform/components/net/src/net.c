#include "net.h"

#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_sntp.h"
#include "esp_smartconfig.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "lwip/ip4_addr.h"
#include "network_provisioning/manager.h"
#include "network_provisioning/scheme_ble.h"
#include "nvs.h"

static const char *TAG = "net";

#define WIFI_CONNECTED_BIT BIT0
#define SMARTCONFIG_DONE_BIT BIT1
#define FACTORY_POP_LEN 19U
#define FACTORY_POP_NVS_KEY "factory_pop"
#define PROVISIONING_CLAIM_ENDPOINT "zmartify-claim"
#define BLE_WINDOW_NVS_KEY "ble_window"
#define WIFI_WATCHDOG_PERIOD_MS 10000U
#define WIFI_FALLBACK_TIMEOUT_US (300LL * 1000000LL)
#define BLE_WINDOW_TIMEOUT_US (600LL * 1000000LL)
#define BLE_EDGE_HOLD_TIMEOUT_US (900LL * 1000000LL)
#define BLE_WIFI_STATUS_GRACE_US (10LL * 1000000LL)
#define BLE_CLEANUP_DELAY_MS 1000U
#define BLE_RESTART_DELAY_US (1000000LL)
/* Finite retry count so a wrong password (or an unlisted disconnect reason)
 * reports failure to BLE instead of retrying forever. */
#define BLE_WIFI_CONN_ATTEMPTS 5

static net_config_t s_cfg;
static net_status_t s_status;
static bool s_initialized;
static atomic_bool s_started;
static bool s_sntp_started;
static EventGroupHandle_t s_wifi_event_group;
static char s_provisioning_claim_token[7];
static char s_factory_pop[FACTORY_POP_LEN + 1U];
static atomic_bool s_ble_active;
static bool s_ble_window_timeout;
static int64_t s_ble_window_start_us;
static atomic_bool s_ble_hold_for_edge;
static int64_t s_ble_hold_since_us;
static esp_timer_handle_t s_restart_timer;

static bool valid_claim_code(const uint8_t *value, size_t len)
{
    if (value == NULL || len != 6U) {
        return false;
    }

    for (size_t i = 0; i < 6U; ++i) {
        if (value[i] < '0' || value[i] > '9') {
            return false;
        }
    }

    return true;
}

static bool valid_factory_pop(const char *value)
{
    if (value == NULL || strlen(value) != FACTORY_POP_LEN) {
        return false;
    }

    for (size_t i = 0; i < FACTORY_POP_LEN; ++i) {
        if ((i + 1U) % 5U == 0U) {
            if (value[i] != '-') return false;
        } else if (!((value[i] >= 'A' && value[i] <= 'Z') ||
                     (value[i] >= '2' && value[i] <= '7'))) {
            return false;
        }
    }
    return true;
}

bool net_factory_pop_matches(const char *candidate)
{
    if (candidate == NULL || s_factory_pop[0] == '\0') {
        return false;
    }

    size_t stored_index = 0U;
    unsigned char diff = 0U;
    size_t candidate_len = 0U;
    for (const char *p = candidate; *p != '\0'; ++p) {
        if (*p == '-' || *p == ' ') {
            continue;
        }
        char c = (*p >= 'a' && *p <= 'z') ? (char)(*p - 'a' + 'A') : *p;
        while (stored_index < FACTORY_POP_LEN && s_factory_pop[stored_index] == '-') {
            stored_index++;
        }
        if (stored_index >= FACTORY_POP_LEN) {
            return false;
        }
        diff |= (unsigned char)(c ^ s_factory_pop[stored_index]);
        stored_index++;
        candidate_len++;
    }
    while (stored_index < FACTORY_POP_LEN && s_factory_pop[stored_index] == '-') {
        stored_index++;
    }
    return diff == 0U && candidate_len == FACTORY_POP_LEN - 3U && stored_index == FACTORY_POP_LEN;
}

static esp_err_t load_factory_pop(void)
{
    memset(s_factory_pop, 0, sizeof(s_factory_pop));
    nvs_handle_t nvs = 0;
    esp_err_t err = nvs_open("cfg", NVS_READONLY, &nvs);
    if (err != ESP_OK) {
        return err;
    }

    size_t pop_len = sizeof(s_factory_pop);
    err = nvs_get_str(nvs, FACTORY_POP_NVS_KEY, s_factory_pop, &pop_len);
    nvs_close(nvs);
    if (err != ESP_OK) {
        memset(s_factory_pop, 0, sizeof(s_factory_pop));
        return err;
    }
    if (pop_len != sizeof(s_factory_pop) || !valid_factory_pop(s_factory_pop)) {
        memset(s_factory_pop, 0, sizeof(s_factory_pop));
        return ESP_ERR_INVALID_SIZE;
    }

    return ESP_OK;
}

/* A failed BLE attempt leaves its Wi-Fi credentials stored, so stored Wi-Fi alone
 * must not hide BLE from a controller that has not yet been claimed by Edge. */
static bool device_onboarded(void)
{
    nvs_handle_t nvs = 0;
    if (nvs_open("cfg", NVS_READONLY, &nvs) != ESP_OK) {
        return false;
    }
    char state[16] = {0};
    size_t state_len = sizeof(state);
    uint8_t mqtt_enabled = 0;
    size_t uri_len = 0;
    const bool claimed = (nvs_get_str(nvs, "ob_state", state, &state_len) == ESP_OK && strcmp(state, "claimed") == 0) ||
                         (nvs_get_u8(nvs, "mqtt_enabled", &mqtt_enabled) == ESP_OK && mqtt_enabled != 0U) ||
                         (nvs_get_str(nvs, "mqtt_uri", NULL, &uri_len) == ESP_OK && uri_len > 1U);
    nvs_close(nvs);
    return claimed;
}

static esp_err_t provisioning_claim_handler(uint32_t session_id,
                                            const uint8_t *inbuf,
                                            ssize_t inlen,
                                            uint8_t **outbuf,
                                            ssize_t *outlen,
                                            void *priv_data)
{
    (void)session_id;
    (void)priv_data;

    const char *response = "INVALID";
    if (inlen >= 0 && valid_claim_code(inbuf, (size_t)inlen)) {
        memcpy(s_provisioning_claim_token, inbuf, 6U);
        s_provisioning_claim_token[6] = '\0';
        response = "SUCCESS";
        ESP_LOGI(TAG, "received onboarding claim code via encrypted BLE provisioning");
    }

    *outbuf = (uint8_t *)strdup(response);
    if (*outbuf == NULL) {
        return ESP_ERR_NO_MEM;
    }
    *outlen = strlen(response) + 1U;
    return ESP_OK;
}

static void get_ble_service_name(char *out_name, size_t out_len)
{
    uint8_t mac[6] = {0};
    if (esp_wifi_get_mac(WIFI_IF_STA, mac) != ESP_OK) {
        snprintf(out_name, out_len, "ZMARTIFY");
        return;
    }

    snprintf(out_name, out_len, "ZMART_%02X%02X%02X", mac[3], mac[4], mac[5]);
}

static void capture_provisioning_claim_token(void)
{
    uint8_t reserved_data[7] = {0};
    if (esp_smartconfig_get_rvd_data(reserved_data, sizeof(reserved_data)) != ESP_OK) {
        ESP_LOGW(TAG, "ESPTouch V2 custom data unavailable");
        return;
    }

    for (size_t i = 0; i < 6U; ++i) {
        if (reserved_data[i] < '0' || reserved_data[i] > '9') {
            ESP_LOGW(TAG, "ignoring invalid ESPTouch V2 claim code");
            return;
        }
    }
    if (reserved_data[6] != '\0') {
        ESP_LOGW(TAG, "ignoring ESPTouch V2 claim code longer than six digits");
        return;
    }

    memcpy(s_provisioning_claim_token, reserved_data, 6U);
    s_provisioning_claim_token[6] = '\0';
    ESP_LOGI(TAG, "received onboarding claim code via ESPTouch V2");
}

static void ensure_dns_server(esp_netif_t *netif,
                              esp_netif_dns_type_t dns_type,
                              const char *fallback_ipv4)
{
    if (netif == NULL || fallback_ipv4 == NULL) {
        return;
    }

    esp_netif_dns_info_t dns = {0};
    if (esp_netif_get_dns_info(netif, dns_type, &dns) == ESP_OK &&
        dns.ip.type == IPADDR_TYPE_V4 &&
        dns.ip.u_addr.ip4.addr != 0) {
        return;
    }

    ip4_addr_t fallback = {0};
    if (!ip4addr_aton(fallback_ipv4, &fallback)) {
        return;
    }

    memset(&dns, 0, sizeof(dns));
    dns.ip.type = IPADDR_TYPE_V4;
    dns.ip.u_addr.ip4.addr = fallback.addr;

    if (esp_netif_set_dns_info(netif, dns_type, &dns) == ESP_OK) {
        ESP_LOGI(TAG, "applied DNS fallback %s for slot %d", fallback_ipv4, (int)dns_type);
    }
}

static void ensure_dns_fallbacks(void)
{
    esp_netif_t *sta_netif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    if (sta_netif == NULL) {
        return;
    }

    ensure_dns_server(sta_netif, ESP_NETIF_DNS_MAIN, "1.1.1.1");
    ensure_dns_server(sta_netif, ESP_NETIF_DNS_BACKUP, "8.8.8.8");
}

static bool clock_is_sane(void)
{
    time_t now = 0;
    struct tm tm_utc = {0};

    (void)time(&now);
    if (now <= 0) {
        return false;
    }
    if (gmtime_r(&now, &tm_utc) == NULL) {
        return false;
    }

    return tm_utc.tm_year >= (2024 - 1900);
}

static void sntp_sync_notification_cb(struct timeval *tv)
{
    (void)tv;
    s_status.ntp_synced = clock_is_sane();
    if (s_status.ntp_synced) {
        ESP_LOGI(TAG, "SNTP time synchronized");
    }
}

static void start_sntp_once(void)
{
    if (s_sntp_started) {
        s_status.ntp_synced = clock_is_sane();
        return;
    }

    esp_sntp_setoperatingmode(SNTP_OPMODE_POLL);
    esp_sntp_setservername(0, "pool.ntp.org");
    esp_sntp_setservername(1, "time.google.com");
    esp_sntp_set_time_sync_notification_cb(sntp_sync_notification_cb);
    esp_sntp_init();

    s_sntp_started = true;
    s_status.ntp_synced = clock_is_sane();
    ESP_LOGI(TAG, "SNTP started");
}

static bool wifi_connect_in_progress_err(esp_err_t err)
{
    return err == ESP_ERR_WIFI_CONN || err == ESP_ERR_WIFI_STATE;
}

static esp_err_t set_ble_window_flag(void)
{
    nvs_handle_t nvs = 0;
    esp_err_t err = nvs_open("cfg", NVS_READWRITE, &nvs);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_u8(nvs, BLE_WINDOW_NVS_KEY, 1);
    if (err == ESP_OK) {
        err = nvs_commit(nvs);
    }
    nvs_close(nvs);
    return err;
}

/* Consumes the one-shot request so a reboot after the window falls back to normal Wi-Fi. */
static bool take_ble_window_flag(void)
{
    nvs_handle_t nvs = 0;
    if (nvs_open("cfg", NVS_READWRITE, &nvs) != ESP_OK) {
        return false;
    }
    uint8_t value = 0;
    const bool requested = nvs_get_u8(nvs, BLE_WINDOW_NVS_KEY, &value) == ESP_OK && value == 1U;
    if (requested) {
        (void)nvs_erase_key(nvs, BLE_WINDOW_NVS_KEY);
        (void)nvs_commit(nvs);
    }
    nvs_close(nvs);
    return requested;
}

static void restart_timer_cb(void *arg)
{
    (void)arg;
    esp_restart();
}

esp_err_t net_request_ble_window_restart(void)
{
    esp_err_t err = set_ble_window_flag();
    if (err != ESP_OK) {
        return err;
    }
    if (s_restart_timer == NULL) {
        const esp_timer_create_args_t args = {.callback = restart_timer_cb, .name = "ble_restart"};
        err = esp_timer_create(&args, &s_restart_timer);
        if (err != ESP_OK) {
            return err;
        }
    }
    if (esp_timer_is_active(s_restart_timer)) {
        return ESP_OK;
    }
    return esp_timer_start_once(s_restart_timer, BLE_RESTART_DELAY_US);
}

static bool stored_wifi_configured(void)
{
    wifi_config_t wifi_cfg;
    memset(&wifi_cfg, 0, sizeof(wifi_cfg));
    return esp_wifi_get_config(WIFI_IF_STA, &wifi_cfg) == ESP_OK && wifi_cfg.sta.ssid[0] != '\0';
}

static void stop_ble_provisioning(void)
{
    if (!s_ble_active) {
        return;
    }

    esp_err_t err = network_prov_mgr_deinit();
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "Could not deinitialize BLE provisioning: %s", esp_err_to_name(err));
    }
    s_status.provisioning_active = false;
    s_ble_hold_for_edge = false;
    s_ble_hold_since_us = 0;
    s_ble_active = false;

    /* A disconnect during teardown belongs to neither reconnect handler. */
    if (!s_status.wifi_connected && stored_wifi_configured()) {
        err = esp_wifi_connect();
        if (err != ESP_OK && !wifi_connect_in_progress_err(err)) {
            ESP_LOGW(TAG, "Wi-Fi reconnect after BLE stop failed: %s", esp_err_to_name(err));
        }
    }
}

void net_release_ble_provisioning(void)
{
    s_ble_hold_for_edge = false;
}

/* Opens a BLE window when stored Wi-Fi has been unavailable for WIFI_FALLBACK_TIMEOUT_US.
 * Owns BLE teardown after Edge confirms or the hold expires; reboots when a
 * requested BLE window expires without Wi-Fi. */
static void wifi_watchdog_task(void *arg)
{
    (void)arg;
    int64_t last_connected_us = esp_timer_get_time();
    while (true) {
        vTaskDelay(pdMS_TO_TICKS(WIFI_WATCHDOG_PERIOD_MS));
        const int64_t now_us = esp_timer_get_time();

        if (s_status.wifi_connected) {
            last_connected_us = now_us;
            if (s_ble_active) {
                if (s_ble_hold_since_us == 0) {
                    s_ble_hold_since_us = now_us;
                }
                const int64_t wifi_up_us = now_us - s_ble_hold_since_us;
                /* Allow the app to poll the Wi-Fi result even when MQTT connects first. */
                if (wifi_up_us < BLE_WIFI_STATUS_GRACE_US) {
                    continue;
                }
                if (s_ble_hold_for_edge) {
                    if (wifi_up_us < BLE_EDGE_HOLD_TIMEOUT_US) {
                        continue;
                    }
                    ESP_LOGW(TAG, "Edge connection not confirmed; closing BLE provisioning");
                }
                stop_ble_provisioning();
            }
            continue;
        }

        if (s_ble_active) {
            s_ble_hold_since_us = 0;
            if (s_ble_window_timeout && now_us - s_ble_window_start_us >= BLE_WINDOW_TIMEOUT_US) {
                ESP_LOGW(TAG, "BLE window expired without Wi-Fi; rebooting to retry Wi-Fi");
                esp_restart();
            }
            continue;
        }

        if (now_us - last_connected_us >= WIFI_FALLBACK_TIMEOUT_US && stored_wifi_configured()) {
            ESP_LOGW(TAG, "Wi-Fi unavailable for 5 min; opening BLE provisioning window");
            last_connected_us = now_us;
            (void)net_request_ble_window_restart();
        }
    }
}

static void smartconfig_task(void *arg)
{
    (void)arg;

    EventBits_t ux_bits;
    while (true) {
        ux_bits = xEventGroupWaitBits(s_wifi_event_group, WIFI_CONNECTED_BIT | SMARTCONFIG_DONE_BIT, true, false, portMAX_DELAY);
        if (ux_bits & WIFI_CONNECTED_BIT) {
            ESP_LOGI(TAG, "Wi-Fi connected via SmartConfig");
        }
        if (ux_bits & SMARTCONFIG_DONE_BIT) {
            ESP_LOGI(TAG, "SmartConfig finished");
            s_status.smartconfig_running = false;
            s_status.provisioning_active = false;
            vTaskDelete(NULL);
        }
    }
}

static void log_stored_wifi_context(void)
{
    wifi_config_t wifi_cfg;
    memset(&wifi_cfg, 0, sizeof(wifi_cfg));
    if (esp_wifi_get_config(WIFI_IF_STA, &wifi_cfg) != ESP_OK) {
        return;
    }
    ESP_LOGW(TAG, "stored Wi-Fi ssid=\"%.32s\" ssid_len=%u password_len=%u auth_threshold=%d",
             (const char *)wifi_cfg.sta.ssid,
             (unsigned)strnlen((const char *)wifi_cfg.sta.ssid, sizeof(wifi_cfg.sta.ssid)),
             (unsigned)strnlen((const char *)wifi_cfg.sta.password, sizeof(wifi_cfg.sta.password)),
             (int)wifi_cfg.sta.threshold.authmode);
}

static void event_handler(void *arg, esp_event_base_t event_base, int32_t event_id, void *event_data)
{
    (void)arg;

    if (event_base == NETWORK_PROV_EVENT) {
        if (event_id == NETWORK_PROV_WIFI_CRED_SUCCESS) {
            ESP_LOGI(TAG, "BLE Wi-Fi provisioning succeeded");
        } else if (event_id == NETWORK_PROV_WIFI_CRED_FAIL && s_ble_active && event_data != NULL) {
            /* Keep the DISCONNECTED result with its reason until the app reads it; the
             * next credential write re-arms the provisioning state machine. */
            const network_prov_wifi_sta_fail_reason_t reason = *(const network_prov_wifi_sta_fail_reason_t *)event_data;
            ESP_LOGW(TAG, "BLE Wi-Fi provisioning failed (reason %d); reporting failure to app", (int)reason);
            log_stored_wifi_context();
        }
        return;
    }

    if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_START) {
        /* Before net_start() finishes, start_provisioning_if_needed() decides whether
         * to connect; connecting here makes the BLE provisioning init fail. */
        if (s_started && !s_ble_active) {
            esp_wifi_connect();
        }
        return;
    }

    if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED) {
        s_status.wifi_reconnect_count++;
        s_status.wifi_connected = false;
        if (s_started && !s_ble_active) {
            esp_wifi_connect();
        }
        return;
    }

    if (event_base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        s_status.wifi_connected = true;
        ensure_dns_fallbacks();
        start_sntp_once();
        xEventGroupSetBits(s_wifi_event_group, WIFI_CONNECTED_BIT);
        return;
    }

    if (event_base == SC_EVENT && event_id == SC_EVENT_GOT_SSID_PSWD) {
        const smartconfig_event_got_ssid_pswd_t *evt = (const smartconfig_event_got_ssid_pswd_t *)event_data;

        if (evt->type == SC_TYPE_ESPTOUCH_V2) {
            capture_provisioning_claim_token();
        }

        wifi_config_t wifi_config;
        memset(&wifi_config, 0, sizeof(wifi_config));
        memcpy(wifi_config.sta.ssid, evt->ssid, sizeof(wifi_config.sta.ssid));
        memcpy(wifi_config.sta.password, evt->password, sizeof(wifi_config.sta.password));

        (void)esp_wifi_disconnect();
        (void)esp_wifi_set_config(WIFI_IF_STA, &wifi_config);
        (void)esp_wifi_connect();
        return;
    }

    if (event_base == SC_EVENT && event_id == SC_EVENT_SEND_ACK_DONE) {
        xEventGroupSetBits(s_wifi_event_group, SMARTCONFIG_DONE_BIT);
    }
}

static esp_err_t start_smartconfig_if_needed(void)
{
    wifi_config_t wifi_cfg;
    memset(&wifi_cfg, 0, sizeof(wifi_cfg));

    esp_err_t err = esp_wifi_get_config(WIFI_IF_STA, &wifi_cfg);
    if (err != ESP_OK) {
        return err;
    }

    if (wifi_cfg.sta.ssid[0] != '\0') {
        ESP_LOGI(TAG, "Stored Wi-Fi credentials detected");
        s_status.provisioning_active = false;
        s_status.smartconfig_running = false;
        err = esp_wifi_connect();
        if (err == ESP_OK || wifi_connect_in_progress_err(err)) {
            return ESP_OK;
        }
        return err;
    }

    smartconfig_start_config_t cfg = SMARTCONFIG_START_CONFIG_DEFAULT();
    err = esp_smartconfig_set_type(SC_TYPE_ESPTOUCH_V2);
    if (err != ESP_OK) {
        return err;
    }

    err = esp_smartconfig_start(&cfg);
    if (err != ESP_OK) {
        return err;
    }

    s_status.provisioning_active = true;
    s_status.smartconfig_running = true;

    BaseType_t ok = xTaskCreate(smartconfig_task, "sc_task", 4096, NULL, 3, NULL);
    if (ok != pdPASS) {
        return ESP_ERR_NO_MEM;
    }

    ESP_LOGI(TAG, "SmartConfig provisioning started");
    return ESP_OK;
}

static esp_err_t start_provisioning_if_needed(void)
{
    const esp_err_t factory_pop_err = load_factory_pop();
    network_prov_mgr_config_t prov_cfg = {
        .scheme = network_prov_scheme_ble,
        .scheme_event_handler = NETWORK_PROV_SCHEME_BLE_EVENT_HANDLER_FREE_BTDM,
        .network_prov_wifi_conn_cfg = {
            .wifi_conn_attempts = BLE_WIFI_CONN_ATTEMPTS,
        },
    };
    esp_err_t err = network_prov_mgr_init(prov_cfg);
    if (err != ESP_OK) {
        return err;
    }

    const bool ble_window_requested = take_ble_window_flag();
    bool provisioned = false;
    err = network_prov_mgr_is_wifi_provisioned(&provisioned);
    if (err != ESP_OK) {
        (void)network_prov_mgr_deinit();
        return err;
    }
    const bool onboarded = device_onboarded();
    if (provisioned && !ble_window_requested && onboarded) {
        (void)network_prov_mgr_deinit();
        s_status.provisioning_active = false;
        s_status.smartconfig_running = false;
        err = esp_wifi_connect();
        return (err == ESP_OK || wifi_connect_in_progress_err(err)) ? ESP_OK : err;
    }

    if (factory_pop_err == ESP_ERR_NVS_NOT_FOUND || factory_pop_err == ESP_ERR_NVS_NOT_INITIALIZED) {
        ESP_LOGW(TAG, "factory PoP unavailable; falling back to ESPTouch V2");
        (void)network_prov_mgr_deinit();
        return start_smartconfig_if_needed();
    }
    if (factory_pop_err != ESP_OK) {
        ESP_LOGE(TAG, "invalid factory PoP: %s", esp_err_to_name(factory_pop_err));
        (void)network_prov_mgr_deinit();
        return factory_pop_err;
    }

    err = network_prov_mgr_disable_auto_stop(BLE_CLEANUP_DELAY_MS);
    if (err != ESP_OK) {
        (void)network_prov_mgr_deinit();
        return err;
    }

    char service_name[16] = {0};
    get_ble_service_name(service_name, sizeof(service_name));
    err = network_prov_mgr_endpoint_create(PROVISIONING_CLAIM_ENDPOINT);
    if (err != ESP_OK) {
        (void)network_prov_mgr_deinit();
        return err;
    }

    err = network_prov_mgr_start_provisioning(NETWORK_PROV_SECURITY_1,
                                               s_factory_pop,
                                               service_name,
                                               NULL);
    if (err != ESP_OK) {
        (void)network_prov_mgr_deinit();
        return err;
    }

    err = network_prov_mgr_endpoint_register(PROVISIONING_CLAIM_ENDPOINT,
                                              provisioning_claim_handler,
                                              NULL);
    if (err != ESP_OK) {
        (void)network_prov_mgr_deinit();
        return err;
    }

    s_status.provisioning_active = true;
    s_status.smartconfig_running = false;
    s_ble_active = true;
    s_ble_hold_for_edge = true;
    s_ble_hold_since_us = 0;
    s_ble_window_timeout = ble_window_requested || (provisioned && !onboarded);
    s_ble_window_start_us = esp_timer_get_time();
    ESP_LOGI(TAG, "secure BLE provisioning started as %s (stored_wifi=%d onboarded=%d)",
             service_name, provisioned ? 1 : 0, onboarded ? 1 : 0);
    return ESP_OK;
}

esp_err_t net_init(const net_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    s_cfg = *config;
    memset(&s_status, 0, sizeof(s_status));
    memset(s_provisioning_claim_token, 0, sizeof(s_provisioning_claim_token));
    s_sntp_started = false;
    if (s_wifi_event_group == NULL) {
        s_wifi_event_group = xEventGroupCreate();
        if (s_wifi_event_group == NULL) {
            return ESP_ERR_NO_MEM;
        }
    }

    esp_err_t err = esp_netif_init();
    if (err != ESP_OK) {
        return err;
    }

    err = esp_event_loop_create_default();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        return err;
    }

    esp_netif_t *sta_netif = esp_netif_create_default_wifi_sta();
    if (sta_netif == NULL) {
        return ESP_ERR_NO_MEM;
    }
    if (s_cfg.hostname != NULL && s_cfg.hostname[0] != '\0') {
        err = esp_netif_set_hostname(sta_netif, s_cfg.hostname);
        if (err != ESP_OK) {
            return err;
        }
    }

    wifi_init_config_t wifi_init_cfg = WIFI_INIT_CONFIG_DEFAULT();
    err = esp_wifi_init(&wifi_init_cfg);
    if (err != ESP_OK) {
        return err;
    }

    err = esp_wifi_set_storage(WIFI_STORAGE_FLASH);
    if (err != ESP_OK) {
        return err;
    }

    err = esp_wifi_set_mode(WIFI_MODE_STA);
    if (err != ESP_OK) {
        return err;
    }

    err = esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, &event_handler, NULL);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, &event_handler, NULL);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_event_handler_register(SC_EVENT, ESP_EVENT_ANY_ID, &event_handler, NULL);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_event_handler_register(NETWORK_PROV_EVENT, ESP_EVENT_ANY_ID, &event_handler, NULL);
    if (err != ESP_OK) {
        return err;
    }

    s_status.wifi_stack_initialized = true;
    s_initialized = true;
    return ESP_OK;
}

esp_err_t net_start(void)
{
    if (!s_initialized) {
        return ESP_ERR_INVALID_STATE;
    }

    if (s_started) {
        return ESP_OK;
    }

    esp_err_t err = esp_wifi_start();
    if (err != ESP_OK) {
        return err;
    }

    // Keep the development gateway responsive on unstable APs. Power-save
    // beacon transitions have triggered StoreProhibited panics on this board.
    err = esp_wifi_set_ps(WIFI_PS_NONE);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "Could not disable Wi-Fi power save: %s", esp_err_to_name(err));
    }

    err = start_provisioning_if_needed();
    if (err != ESP_OK) {
        return err;
    }

    if (xTaskCreate(wifi_watchdog_task, "wifi_watch", 4096, NULL, 3, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }

    s_started = true;
    return ESP_OK;
}

esp_err_t net_get_status(net_status_t *out_status)
{
    if (out_status == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    *out_status = s_status;
    return s_initialized ? ESP_OK : ESP_ERR_INVALID_STATE;
}

esp_err_t net_get_provisioning_claim_token(char *out_token, size_t out_len)
{
    if (out_token == NULL || out_len < sizeof(s_provisioning_claim_token)) {
        return ESP_ERR_INVALID_ARG;
    }
    if (s_provisioning_claim_token[0] == '\0') {
        return ESP_ERR_NOT_FOUND;
    }

    memcpy(out_token, s_provisioning_claim_token, sizeof(s_provisioning_claim_token));
    return ESP_OK;
}
