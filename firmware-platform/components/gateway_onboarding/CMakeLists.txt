idf_component_register(
    SRCS "src/gateway_onboarding.c"
    INCLUDE_DIRS "include"
    REQUIRES esp_http_server esp_http_client esp_wifi esp_app_format esp_timer esp_hw_support mbedtls nvs_flash net
)
