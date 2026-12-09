#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "esp_err.h"
#include "esp_http_server.h"

typedef struct {
    const char *device_id_prefix;
    size_t device_id_mac_bytes;
    const char *hardware;
    const char *product;
    const char *capabilities_json;
    esp_err_t (*mqtt_reload)(void);
    bool (*mqtt_connected)(void);
} gateway_onboarding_config_t;

esp_err_t gateway_onboarding_init(const gateway_onboarding_config_t *config, bool debug_mode);
esp_err_t gateway_onboarding_start_bootstrap(void);

esp_err_t gateway_onboarding_identity_get_handler(httpd_req_t *req);
esp_err_t gateway_onboarding_claim_token_get_handler(httpd_req_t *req);
esp_err_t gateway_onboarding_status_get_handler(httpd_req_t *req);
esp_err_t gateway_onboarding_configure_post_handler(httpd_req_t *req);
esp_err_t gateway_onboarding_reset_post_handler(httpd_req_t *req);

bool gateway_onboarding_authorized(httpd_req_t *req);
