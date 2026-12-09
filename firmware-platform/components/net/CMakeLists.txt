idf_component_register(
    SRCS "src/net.c"
    INCLUDE_DIRS "include"
    REQUIRES esp_wifi esp_event esp_netif lwip network_provisioning nvs_flash
)
