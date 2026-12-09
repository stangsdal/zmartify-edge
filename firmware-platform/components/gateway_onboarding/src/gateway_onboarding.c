#include "gateway_onboarding.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_app_desc.h"
#include "esp_crt_bundle.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "net.h"
#include "nvs.h"

static const char *TAG = "gateway_onboard";
static const char *kStateUnclaimed = "unclaimed";
static const char *kStateClaimed = "claimed";
static const char *kStateMqttConfigured = "mqtt_configured";
static const char *kStateOnline = "online";
static const char *kStateError = "error";
static const uint32_t kClaimTokenLifetimeS = 600U;
#define DEVICE_ADMIN_TOKEN_LEN 96U
#define DEVICE_ID_LEN 64U
#define BOOTSTRAP_EDGE_URL "https://api.zmartify.dk/api/v2/device-bootstrap/config"
#define BOOTSTRAP_POLL_DELAY_MS 15000U

static gateway_onboarding_config_t s_cfg;
static bool s_debug_mode;
static TaskHandle_t s_bootstrap_task;
static bool s_claim_token_valid;
static char s_claim_token[7];
static uint64_t s_claim_token_expires_at_us;
static int s_bootstrap_http_status;
static char s_bootstrap_result[48] = "idle";

static bool json_extract_i32(const char *body, const char *key, int32_t *out_value)
{
    if (body == NULL || key == NULL || out_value == NULL) {
        return false;
    }

    char pattern[48];
    (void)snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    const char *k = strstr(body, pattern);
    if (k == NULL) {
        return false;
    }
    const char *colon = strchr(k, ':');
    if (colon == NULL) {
        return false;
    }

    char *end = NULL;
    long value = strtol(colon + 1, &end, 10);
    if (end == colon + 1) {
        return false;
    }

    *out_value = (int32_t)value;
    return true;
}

static bool json_extract_string(const char *body, const char *key, char *out, size_t out_len)
{
    if (body == NULL || key == NULL || out == NULL || out_len == 0U) {
        return false;
    }

    char pattern[48];
    (void)snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    const char *k = strstr(body, pattern);
    if (k == NULL) {
        return false;
    }

    const char *colon = strchr(k, ':');
    if (colon == NULL) {
        return false;
    }

    const char *p = colon + 1;
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') {
        ++p;
    }
    if (*p != '"') {
        return false;
    }
    ++p;

    size_t pos = 0U;
    while (*p != '\0' && *p != '"') {
        if ((unsigned char)*p < 0x20U || pos + 1U >= out_len) {
            return false;
        }
        out[pos++] = *p++;
    }
    if (*p != '"') {
        return false;
    }

    out[pos] = '\0';
    return true;
}

static void device_id(char *out, size_t out_len)
{
    uint8_t mac[6] = {0};
    (void)esp_read_mac(mac, ESP_MAC_WIFI_STA);
    size_t n = (size_t)snprintf(out, out_len, "%s-", s_cfg.device_id_prefix);
    for (size_t i = sizeof(mac) - s_cfg.device_id_mac_bytes; i < sizeof(mac) && n < out_len; ++i) {
        n += (size_t)snprintf(out + n, out_len - n, "%02x", mac[i]);
    }
}

static void mac_string(char *out, size_t out_len)
{
    uint8_t mac[6] = {0};
    (void)esp_read_mac(mac, ESP_MAC_WIFI_STA);
    (void)snprintf(out,
                   out_len,
                   "%02X:%02X:%02X:%02X:%02X:%02X",
                   mac[0],
                   mac[1],
                   mac[2],
                   mac[3],
                   mac[4],
                   mac[5]);
}

static bool mqtt_connected_now(void)
{
    return s_cfg.mqtt_connected != NULL && s_cfg.mqtt_connected();
}

static esp_err_t send_json(httpd_req_t *req, int status, const char *json)
{
    if (status == 200) {
        httpd_resp_set_status(req, "200 OK");
    } else if (status == 400) {
        httpd_resp_set_status(req, "400 Bad Request");
    } else if (status == 403) {
        httpd_resp_set_status(req, "403 Forbidden");
    } else if (status == 401) {
        httpd_resp_set_status(req, "401 Unauthorized");
    } else if (status == 409) {
        httpd_resp_set_status(req, "409 Conflict");
    } else {
        httpd_resp_set_status(req, "500 Internal Server Error");
    }
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_sendstr(req, json);
}

static esp_err_t read_request_body(httpd_req_t *req, char *out_body, size_t out_body_size)
{
    if (req == NULL || out_body == NULL || out_body_size == 0) {
        return ESP_ERR_INVALID_ARG;
    }
    if (req->content_len <= 0 || req->content_len >= (int)out_body_size) {
        return ESP_ERR_INVALID_SIZE;
    }

    int received = 0;
    while (received < req->content_len) {
        int n = httpd_req_recv(req, out_body + received, req->content_len - received);
        if (n <= 0) {
            return ESP_FAIL;
        }
        received += n;
    }
    out_body[received] = '\0';
    return ESP_OK;
}

static esp_err_t open_cfg_nvs(nvs_open_mode_t mode, nvs_handle_t *out_nvs)
{
    return nvs_open("cfg", mode, out_nvs);
}

static esp_err_t nvs_set_optional_str(nvs_handle_t nvs, const char *key, const char *value)
{
    if (value == NULL || value[0] == '\0') {
        esp_err_t erase_err = nvs_erase_key(nvs, key);
        return erase_err == ESP_ERR_NVS_NOT_FOUND ? ESP_OK : erase_err;
    }
    return nvs_set_str(nvs, key, value);
}

static esp_err_t nvs_load_string(nvs_handle_t nvs, const char *key, char *out, size_t out_len)
{
    if (out == NULL || out_len == 0U) {
        return ESP_ERR_INVALID_ARG;
    }
    out[0] = '\0';
    size_t size = out_len;
    esp_err_t err = nvs_get_str(nvs, key, out, &size);
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        out[0] = '\0';
        return ESP_OK;
    }
    return err;
}

static esp_err_t load_onboarding_state(char *state, size_t state_len, char *edge_url, size_t edge_url_len, char *last_error, size_t last_error_len)
{
    nvs_handle_t nvs = 0;
    esp_err_t err = open_cfg_nvs(NVS_READONLY, &nvs);
    if (err != ESP_OK) {
        if (state != NULL && state_len > 0U) {
            strncpy(state, kStateUnclaimed, state_len - 1U);
            state[state_len - 1U] = '\0';
        }
        if (edge_url != NULL && edge_url_len > 0U) {
            edge_url[0] = '\0';
        }
        if (last_error != NULL && last_error_len > 0U) {
            last_error[0] = '\0';
        }
        return ESP_OK;
    }

    if (state != NULL && state_len > 0U) {
        (void)nvs_load_string(nvs, "ob_state", state, state_len);
        if (state[0] == '\0') {
            strncpy(state, kStateUnclaimed, state_len - 1U);
            state[state_len - 1U] = '\0';
        }
    }
    if (edge_url != NULL && edge_url_len > 0U) {
        (void)nvs_load_string(nvs, "edge_url", edge_url, edge_url_len);
    }
    if (last_error != NULL && last_error_len > 0U) {
        (void)nvs_load_string(nvs, "ob_err", last_error, last_error_len);
    }
    nvs_close(nvs);
    return ESP_OK;
}

static esp_err_t save_onboarding_state(const char *state, const char *edge_url, const char *last_error)
{
    nvs_handle_t nvs = 0;
    esp_err_t err = open_cfg_nvs(NVS_READWRITE, &nvs);
    if (err != ESP_OK) {
        return err;
    }

    err = nvs_set_str(nvs, "ob_state", state == NULL ? kStateUnclaimed : state);
    if (err == ESP_OK) {
        err = nvs_set_optional_str(nvs, "edge_url", edge_url);
    }
    if (err == ESP_OK) {
        err = nvs_set_optional_str(nvs, "ob_err", last_error);
    }
    if (err == ESP_OK) {
        err = nvs_commit(nvs);
    }
    nvs_close(nvs);
    return err;
}

static bool validate_device_admin_token(const char *candidate)
{
    if (candidate == NULL || candidate[0] == '\0') {
        return false;
    }

    nvs_handle_t nvs = 0;
    esp_err_t err = open_cfg_nvs(NVS_READONLY, &nvs);
    if (err != ESP_OK) {
        return false;
    }

    char stored[DEVICE_ADMIN_TOKEN_LEN] = {0};
    (void)nvs_load_string(nvs, "ob_admin_token", stored, sizeof(stored));
    nvs_close(nvs);
    if (stored[0] == '\0') {
        return false;
    }
    return strcmp(stored, candidate) == 0;
}

static bool mqtt_config_present(bool *out_configured)
{
    nvs_handle_t nvs = 0;
    if (out_configured != NULL) {
        *out_configured = false;
    }

    esp_err_t err = open_cfg_nvs(NVS_READONLY, &nvs);
    if (err != ESP_OK) {
        return false;
    }

    char uri[128] = {0};
    char username[64] = {0};
    char password[64] = {0};
    (void)nvs_load_string(nvs, "mqtt_uri", uri, sizeof(uri));
    (void)nvs_load_string(nvs, "mqtt_username", username, sizeof(username));
    (void)nvs_load_string(nvs, "mqtt_password", password, sizeof(password));
    nvs_close(nvs);

    const bool configured = uri[0] != '\0' && username[0] != '\0' && password[0] != '\0';
    if (out_configured != NULL) {
        *out_configured = configured;
    }
    return configured;
}

static bool claim_token_is_expired(void)
{
    return !s_claim_token_valid || esp_timer_get_time() >= (int64_t)s_claim_token_expires_at_us;
}

static void invalidate_claim_token(void)
{
    s_claim_token_valid = false;
    s_claim_token[0] = '\0';
    s_claim_token_expires_at_us = 0U;
}

static void set_claim_token(const char *token)
{
    (void)snprintf(s_claim_token, sizeof(s_claim_token), "%s", token);
    s_claim_token_valid = true;
    s_claim_token_expires_at_us = (uint64_t)esp_timer_get_time() + ((uint64_t)kClaimTokenLifetimeS * 1000000ULL);
}

static esp_err_t persist_claim_token(const char *token)
{
    nvs_handle_t nvs = 0;
    esp_err_t err = open_cfg_nvs(NVS_READWRITE, &nvs);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_optional_str(nvs, "ob_claim", token);
    if (err == ESP_OK) {
        err = nvs_commit(nvs);
    }
    nvs_close(nvs);
    return err;
}

static void load_persisted_claim_token(char *out, size_t out_len)
{
    nvs_handle_t nvs = 0;
    out[0] = '\0';
    if (open_cfg_nvs(NVS_READONLY, &nvs) != ESP_OK) {
        return;
    }
    (void)nvs_load_string(nvs, "ob_claim", out, out_len);
    nvs_close(nvs);
}

static void record_bootstrap_result(int http_status, const char *result)
{
    s_bootstrap_http_status = http_status;
    (void)snprintf(s_bootstrap_result, sizeof(s_bootstrap_result), "%s", result);
}

// The ESPTouch code lives in RAM until reboot, so it is also persisted to NVS and restored after a reboot.
static void ensure_claim_token(void)
{
    char captured[7] = {0};
    if (net_get_provisioning_claim_token(captured, sizeof(captured)) == ESP_OK) {
        const bool changed = !s_claim_token_valid || strcmp(captured, s_claim_token) != 0;
        if (changed || claim_token_is_expired()) {
            set_claim_token(captured);
        }
        if (changed) {
            (void)persist_claim_token(captured);
        }
        return;
    }

    if (!claim_token_is_expired()) {
        return;
    }

    char persisted[7] = {0};
    load_persisted_claim_token(persisted, sizeof(persisted));
    if (persisted[0] != '\0') {
        set_claim_token(persisted);
    } else {
        invalidate_claim_token();
    }
}

typedef struct {
    char *data;
    size_t capacity;
    size_t length;
} http_response_buffer_t;

static esp_err_t http_response_event_handler(esp_http_client_event_t *event)
{
    if (event->event_id != HTTP_EVENT_ON_DATA || event->user_data == NULL) {
        return ESP_OK;
    }

    http_response_buffer_t *response = event->user_data;
    const size_t available = response->capacity > response->length ? response->capacity - response->length - 1U : 0U;
    const size_t copy_len = event->data_len < (int)available ? (size_t)event->data_len : available;
    if (copy_len > 0U) {
        memcpy(response->data + response->length, event->data, copy_len);
        response->length += copy_len;
        response->data[response->length] = '\0';
    }
    return ESP_OK;
}

static esp_err_t http_post_json(const char *url, const char *body, char *response, size_t response_len, int *out_status)
{
    http_response_buffer_t response_buffer = {
        .data = response,
        .capacity = response_len,
        .length = 0U,
    };
    if (response != NULL && response_len > 0U) {
        response[0] = '\0';
    }
    esp_http_client_config_t config = {
        .url = url,
        .method = HTTP_METHOD_POST,
        .timeout_ms = 10000,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .event_handler = http_response_event_handler,
        .user_data = &response_buffer,
    };
    esp_http_client_handle_t client = esp_http_client_init(&config);
    if (client == NULL) {
        return ESP_FAIL;
    }
    (void)esp_http_client_set_header(client, "Content-Type", "application/json");
    (void)esp_http_client_set_header(client, "Accept", "application/json");
    (void)esp_http_client_set_post_field(client, body, (int)strlen(body));
    esp_err_t err = esp_http_client_perform(client);
    if (out_status != NULL) {
        *out_status = esp_http_client_get_status_code(client);
    }
    esp_http_client_cleanup(client);
    return err;
}

static esp_err_t apply_bootstrap_config(const char *payload)
{
    char claim_token[16] = {0};
    char device_admin_token[DEVICE_ADMIN_TOKEN_LEN] = {0};
    char edge_url[160] = {0};
    char mqtt_uri[160] = {0};
    char mqtt_username[64] = {0};
    char mqtt_password[64] = {0};
    char mqtt_base[64] = {0};
    int32_t domain_id = 0;
    int32_t site_id = 0;
    if (!json_extract_string(payload, "claim_token", claim_token, sizeof(claim_token)) ||
        !json_extract_string(payload, "device_admin_token", device_admin_token, sizeof(device_admin_token)) ||
        !json_extract_string(payload, "edge_url", edge_url, sizeof(edge_url)) ||
        !json_extract_string(payload, "mqtt_uri", mqtt_uri, sizeof(mqtt_uri)) ||
        !json_extract_string(payload, "mqtt_username", mqtt_username, sizeof(mqtt_username)) ||
        !json_extract_string(payload, "mqtt_password", mqtt_password, sizeof(mqtt_password)) ||
        !json_extract_string(payload, "mqtt_base", mqtt_base, sizeof(mqtt_base)) ||
        !json_extract_i32(payload, "domain_id", &domain_id) ||
        !json_extract_i32(payload, "site_id", &site_id) || claim_token_is_expired() ||
        strcmp(claim_token, s_claim_token) != 0) {
        return ESP_ERR_INVALID_ARG;
    }

    char id[DEVICE_ID_LEN] = {0};
    device_id(id, sizeof(id));
    nvs_handle_t nvs = 0;
    esp_err_t err = open_cfg_nvs(NVS_READWRITE, &nvs);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_str(nvs, "ob_state", kStateClaimed);
    if (err == ESP_OK) err = nvs_set_str(nvs, "edge_url", edge_url);
    if (err == ESP_OK) err = nvs_set_str(nvs, "mqtt_uri", mqtt_uri);
    if (err == ESP_OK) err = nvs_set_str(nvs, "mqtt_username", mqtt_username);
    if (err == ESP_OK) err = nvs_set_str(nvs, "mqtt_password", mqtt_password);
    if (err == ESP_OK) err = nvs_set_str(nvs, "mqtt_client_id", id);
    if (err == ESP_OK) err = nvs_set_str(nvs, "mqtt_base", mqtt_base);
    if (err == ESP_OK) err = nvs_set_u8(nvs, "mqtt_enabled", 1U);
    if (err == ESP_OK) err = nvs_set_str(nvs, "ob_admin_token", device_admin_token);
    if (err == ESP_OK) err = nvs_set_u32(nvs, "ob_domain", (uint32_t)domain_id);
    if (err == ESP_OK) err = nvs_set_u32(nvs, "ob_site", (uint32_t)site_id);
    if (err == ESP_OK) err = nvs_set_optional_str(nvs, "ob_claim", NULL);
    if (err == ESP_OK) err = nvs_commit(nvs);
    nvs_close(nvs);
    if (err != ESP_OK) {
        return err;
    }
    invalidate_claim_token();
    err = s_cfg.mqtt_reload();
    if (err == ESP_OK) {
        (void)save_onboarding_state(mqtt_connected_now() ? kStateOnline : kStateMqttConfigured, edge_url, NULL);
    }
    return err;
}

static void bootstrap_task(void *arg)
{
    (void)arg;
    for (;;) {
        net_status_t net_status = {0};
        char state[32] = {0};
        (void)load_onboarding_state(state, sizeof(state), NULL, 0U, NULL, 0U);
        const bool wifi_up = net_get_status(&net_status) == ESP_OK && net_status.wifi_connected;
        if (wifi_up && strcmp(state, kStateUnclaimed) != 0) {
            if (mqtt_connected_now()) {
                net_release_ble_provisioning();
            }
        }
        if (wifi_up && strcmp(state, kStateUnclaimed) == 0) {
            ensure_claim_token();
            if (claim_token_is_expired()) {
                record_bootstrap_result(0, "no_claim_code");
                ESP_LOGW(TAG, "no ESPTouch claim code available; waiting for provisioning");
            } else {
                char id[DEVICE_ID_LEN] = {0};
                char request[160] = {0};
                char config[1024] = {0};
                int status = 0;
                device_id(id, sizeof(id));
                (void)snprintf(request, sizeof(request), "{\"device_id\":\"%s\",\"claim_token\":\"%s\"}", id, s_claim_token);
                const esp_err_t err = http_post_json(BOOTSTRAP_EDGE_URL, request, config, sizeof(config), &status);
                if (err != ESP_OK) {
                    record_bootstrap_result(0, "request_failed");
                    ESP_LOGW(TAG, "outbound onboarding request failed: %s", esp_err_to_name(err));
                } else if (status == 200) {
                    if (apply_bootstrap_config(config) == ESP_OK) {
                        ESP_LOGI(TAG, "outbound onboarding bootstrap completed");
                    } else {
                        record_bootstrap_result(status, "config_apply_failed");
                        ESP_LOGW(TAG, "outbound onboarding config apply failed");
                    }
                } else {
                    const char *result = "unexpected_status";
                    if (status == 404) {
                        result = "no_staged_claim";
                    } else if (status == 403) {
                        result = "claim_mismatch";
                    } else if (status == 410) {
                        result = "claim_expired";
                    }
                    record_bootstrap_result(status, result);
                    ESP_LOGW(TAG, "outbound onboarding poll rejected: %s (http %d)", result, status);
                }
            }
        }
        vTaskDelay(pdMS_TO_TICKS(BOOTSTRAP_POLL_DELAY_MS));
    }
}

esp_err_t gateway_onboarding_init(const gateway_onboarding_config_t *config, bool debug_mode)
{
    if (config == NULL || config->device_id_prefix == NULL || config->mqtt_reload == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    s_cfg = *config;
    s_debug_mode = debug_mode;
    invalidate_claim_token();
    return ESP_OK;
}

esp_err_t gateway_onboarding_start_bootstrap(void)
{
    if (s_bootstrap_task != NULL) {
        return ESP_OK;
    }
    return xTaskCreate(bootstrap_task, "onboard_bootstrap", 6144, NULL, 4, &s_bootstrap_task) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM;
}

esp_err_t gateway_onboarding_identity_get_handler(httpd_req_t *req)
{
    const esp_app_desc_t *desc = esp_app_get_description();
    char id[DEVICE_ID_LEN];
    char mac[32];
    device_id(id, sizeof(id));
    mac_string(mac, sizeof(mac));

    char body[640];
    if (s_cfg.product != NULL) {
        (void)snprintf(body,
                       sizeof(body),
                       "{\"device_id\":\"%s\",\"mac\":\"%s\",\"firmware_version\":\"%s\",\"hardware\":\"%s\",\"product\":\"%s\",\"capabilities\":[%s]}",
                       id,
                       mac,
                       desc->version,
                       s_cfg.hardware,
                       s_cfg.product,
                       s_cfg.capabilities_json);
    } else {
        (void)snprintf(body,
                       sizeof(body),
                       "{\"device_id\":\"%s\",\"mac\":\"%s\",\"firmware_version\":\"%s\",\"hardware\":\"%s\",\"capabilities\":[%s]}",
                       id,
                       mac,
                       desc->version,
                       s_cfg.hardware,
                       s_cfg.capabilities_json);
    }
    return send_json(req, 200, body);
}

esp_err_t gateway_onboarding_claim_token_get_handler(httpd_req_t *req)
{
    char state[32];
    (void)load_onboarding_state(state, sizeof(state), NULL, 0U, NULL, 0U);
    if (strcmp(state, kStateUnclaimed) != 0) {
        return send_json(req, 409, "{\"error\":\"device already claimed\"}");
    }

    ensure_claim_token();
    char id[DEVICE_ID_LEN];
    device_id(id, sizeof(id));
    const uint64_t now_us = (uint64_t)esp_timer_get_time();
    const uint32_t expires_in_s = now_us >= s_claim_token_expires_at_us ? 0U : (uint32_t)((s_claim_token_expires_at_us - now_us) / 1000000ULL);

    char body[192];
    (void)snprintf(body,
                   sizeof(body),
                   "{\"device_id\":\"%s\",\"claim_token\":\"%s\",\"expires_in_s\":%" PRIu32 "}",
                   id,
                   s_claim_token,
                   expires_in_s);
    return send_json(req, 200, body);
}

esp_err_t gateway_onboarding_status_get_handler(httpd_req_t *req)
{
    char state[32];
    char edge_url[160];
    char last_error[128];
    char id[DEVICE_ID_LEN];
    bool mqtt_configured = false;
    const bool mqtt_connected = mqtt_connected_now();

    device_id(id, sizeof(id));
    (void)load_onboarding_state(state, sizeof(state), edge_url, sizeof(edge_url), last_error, sizeof(last_error));
    (void)mqtt_config_present(&mqtt_configured);

    const char *effective_state = mqtt_connected ? kStateOnline : (mqtt_configured ? kStateMqttConfigured : state);
    const bool claim_code_present = !claim_token_is_expired();
    char body[896];
    (void)snprintf(body,
                   sizeof(body),
                   "{\"state\":\"%s\",\"device_id\":\"%s\",\"edge_url\":%s%s%s,\"mqtt_configured\":%s,\"mqtt_connected\":%s,\"last_error\":%s%s%s,\"claim_code_present\":%s,\"bootstrap\":{\"http_status\":%d,\"result\":\"%s\"}}",
                   effective_state,
                   id,
                   edge_url[0] != '\0' ? "\"" : "",
                   edge_url[0] != '\0' ? edge_url : "null",
                   edge_url[0] != '\0' ? "\"" : "",
                   mqtt_configured ? "true" : "false",
                   mqtt_connected ? "true" : "false",
                   last_error[0] != '\0' ? "\"" : "",
                   last_error[0] != '\0' ? last_error : "null",
                   last_error[0] != '\0' ? "\"" : "",
                   claim_code_present ? "true" : "false",
                   s_bootstrap_http_status,
                   s_bootstrap_result);
    return send_json(req, 200, body);
}

esp_err_t gateway_onboarding_configure_post_handler(httpd_req_t *req)
{
    char current_state[32];
    (void)load_onboarding_state(current_state, sizeof(current_state), NULL, 0U, NULL, 0U);

    char payload[1024];
    if (read_request_body(req, payload, sizeof(payload)) != ESP_OK) {
        return send_json(req, 400, "{\"error\":\"invalid request body\"}");
    }

    char claim_token[16] = {0};
    char device_admin_token[DEVICE_ADMIN_TOKEN_LEN] = {0};
    char edge_url[160] = {0};
    char mqtt_uri[160] = {0};
    char mqtt_username[64] = {0};
    char mqtt_password[64] = {0};
    char mqtt_base[64] = {0};
    int32_t domain_id = 0;
    int32_t site_id = 0;

    const bool has_claim_token = json_extract_string(payload, "claim_token", claim_token, sizeof(claim_token));
    const bool has_device_admin_token = json_extract_string(payload, "device_admin_token", device_admin_token, sizeof(device_admin_token));

    if (!json_extract_string(payload, "edge_url", edge_url, sizeof(edge_url)) ||
        !json_extract_string(payload, "mqtt_uri", mqtt_uri, sizeof(mqtt_uri)) ||
        !json_extract_string(payload, "mqtt_username", mqtt_username, sizeof(mqtt_username)) ||
        !json_extract_string(payload, "mqtt_password", mqtt_password, sizeof(mqtt_password)) ||
        !json_extract_string(payload, "mqtt_base", mqtt_base, sizeof(mqtt_base)) ||
        !json_extract_i32(payload, "domain_id", &domain_id) ||
        !json_extract_i32(payload, "site_id", &site_id)) {
        return send_json(req, 400, "{\"error\":\"missing required onboarding fields\"}");
    }

    bool allow_reconfigure = false;
    if (strcmp(current_state, kStateUnclaimed) == 0) {
        if (!has_claim_token) {
            return send_json(req, 400, "{\"error\":\"claim_token required for unclaimed device\"}");
        }
        ensure_claim_token();
        if (claim_token_is_expired() || strcmp(claim_token, s_claim_token) != 0) {
            return send_json(req, 403, "{\"error\":\"invalid claim token\"}");
        }
    } else {
        if (!has_device_admin_token || !validate_device_admin_token(device_admin_token)) {
            return send_json(req, 403, "{\"error\":\"invalid device admin token\"}");
        }
        allow_reconfigure = true;
    }

    char id[DEVICE_ID_LEN];
    device_id(id, sizeof(id));

    nvs_handle_t nvs = 0;
    esp_err_t err = open_cfg_nvs(NVS_READWRITE, &nvs);
    if (err != ESP_OK) {
        return send_json(req, 500, "{\"error\":\"nvs open failed\"}");
    }

    err = nvs_set_str(nvs, "ob_state", kStateClaimed);
    if (err == ESP_OK) {
        err = nvs_set_str(nvs, "edge_url", edge_url);
    }
    if (err == ESP_OK) {
        err = nvs_set_str(nvs, "mqtt_uri", mqtt_uri);
    }
    if (err == ESP_OK) {
        err = nvs_set_str(nvs, "mqtt_username", mqtt_username);
    }
    if (err == ESP_OK) {
        err = nvs_set_str(nvs, "mqtt_password", mqtt_password);
    }
    if (err == ESP_OK) {
        err = nvs_set_str(nvs, "mqtt_client_id", id);
    }
    if (err == ESP_OK) {
        err = nvs_set_str(nvs, "mqtt_base", mqtt_base);
    }
    if (err == ESP_OK) {
        err = nvs_set_u8(nvs, "mqtt_enabled", 1U);
    }
    if (err == ESP_OK && has_device_admin_token) {
        err = nvs_set_str(nvs, "ob_admin_token", device_admin_token);
    }
    if (err == ESP_OK) {
        err = nvs_set_u32(nvs, "ob_domain", (uint32_t)domain_id);
    }
    if (err == ESP_OK) {
        err = nvs_set_u32(nvs, "ob_site", (uint32_t)site_id);
    }
    if (err == ESP_OK) {
        err = nvs_set_optional_str(nvs, "ob_claim", NULL);
    }
    if (err == ESP_OK) {
        err = nvs_erase_key(nvs, "ob_err");
        if (err == ESP_ERR_NVS_NOT_FOUND) {
            err = ESP_OK;
        }
    }
    if (err == ESP_OK) {
        err = nvs_commit(nvs);
    }
    nvs_close(nvs);

    if (err != ESP_OK) {
        (void)save_onboarding_state(kStateError, edge_url, "nvs commit failed");
        return send_json(req, 500, "{\"error\":\"nvs commit failed\"}");
    }

    if (!allow_reconfigure) {
        invalidate_claim_token();
    }
    err = s_cfg.mqtt_reload();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "mqtt reload failed: %s", esp_err_to_name(err));
        (void)save_onboarding_state(kStateError, edge_url, "mqtt reload failed");
        return send_json(req, 500, "{\"error\":\"mqtt reload failed\"}");
    }

    const bool mqtt_connected = mqtt_connected_now();
    (void)save_onboarding_state(mqtt_connected ? kStateOnline : kStateMqttConfigured, edge_url, NULL);

    char body[320];
    (void)snprintf(body,
                   sizeof(body),
                   "{\"ok\":true,\"state\":\"%s\",\"device_id\":\"%s\",\"mqtt_configured\":true,\"mqtt_connected\":%s}",
                   mqtt_connected ? kStateOnline : kStateMqttConfigured,
                   id,
                   mqtt_connected ? "true" : "false");
    return send_json(req, 200, body);
}

esp_err_t gateway_onboarding_reset_post_handler(httpd_req_t *req)
{
    if (!s_debug_mode) {
        return send_json(req, 403, "{\"error\":\"reset endpoint disabled\"}");
    }

    char reset_body[160] = {0};
    char factory_code[32] = {0};
    if (read_request_body(req, reset_body, sizeof(reset_body)) != ESP_OK ||
        !json_extract_string(reset_body, "factory_code", factory_code, sizeof(factory_code)) ||
        !net_factory_pop_matches(factory_code)) {
        return send_json(req, 403, "{\"error\":\"factory code required\"}");
    }

    esp_err_t err = esp_wifi_restore();
    if (err != ESP_OK) {
        return send_json(req, 500, "{\"error\":\"wifi restore failed\"}");
    }

    nvs_handle_t nvs = 0;
    err = open_cfg_nvs(NVS_READWRITE, &nvs);
    if (err != ESP_OK) {
        return send_json(req, 500, "{\"error\":\"nvs open failed\"}");
    }

    const char *keys[] = {
        "edge_url",
        "ob_state",
        "ob_err",
        "ob_domain",
        "ob_site",
        "ob_claim",
        "ob_admin_token",
        "mqtt_enabled",
        "mqtt_uri",
        "mqtt_username",
        "mqtt_password",
        "mqtt_client_id",
        "mqtt_base",
    };
    for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); ++i) {
        esp_err_t erase_err = nvs_erase_key(nvs, keys[i]);
        if (erase_err != ESP_OK && erase_err != ESP_ERR_NVS_NOT_FOUND) {
            nvs_close(nvs);
            return send_json(req, 500, "{\"error\":\"failed to reset onboarding state\"}");
        }
    }
    err = nvs_set_str(nvs, "ob_state", kStateUnclaimed);
    if (err == ESP_OK) {
        err = nvs_commit(nvs);
    }
    nvs_close(nvs);
    if (err != ESP_OK) {
        return send_json(req, 500, "{\"error\":\"nvs commit failed\"}");
    }

    invalidate_claim_token();
    err = s_cfg.mqtt_reload();
    if (err != ESP_OK) {
        (void)save_onboarding_state(kStateError, NULL, "mqtt reload failed after reset");
        return send_json(req, 500, "{\"error\":\"mqtt reload failed\"}");
    }

    err = net_request_ble_window_restart();
    if (err != ESP_OK) {
        return send_json(req, 500, "{\"error\":\"ble restart scheduling failed\"}");
    }
    return send_json(req, 200, "{\"ok\":true,\"state\":\"unclaimed\",\"restarting\":true}");
}

bool gateway_onboarding_authorized(httpd_req_t *req)
{
    char header[DEVICE_ADMIN_TOKEN_LEN + 8] = {0};
    if (httpd_req_get_hdr_value_str(req, "Authorization", header, sizeof(header)) == ESP_OK &&
        strncmp(header, "Bearer ", 7) == 0 && validate_device_admin_token(header + 7)) {
        return true;
    }
    (void)send_json(req, 401, "{\"error\":\"authorization required\"}");
    return false;
}
