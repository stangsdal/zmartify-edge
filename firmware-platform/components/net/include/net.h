#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "esp_err.h"

typedef struct {
    const char *wifi_ssid;
    const char *wifi_password;
    const char *hostname;
    bool enable_ap_fallback;
} net_config_t;

typedef struct {
    bool wifi_stack_initialized;
    bool smartconfig_running;
    bool provisioning_active;
    bool wifi_connected;
    bool ntp_synced;
    uint32_t wifi_reconnect_count;
} net_status_t;

esp_err_t net_init(const net_config_t *config);
esp_err_t net_start(void);
esp_err_t net_get_status(net_status_t *out_status);
esp_err_t net_request_ble_window_restart(void);
void net_release_ble_provisioning(void);
bool net_factory_pop_matches(const char *candidate);
esp_err_t net_get_provisioning_claim_token(char *out_token, size_t out_len);
