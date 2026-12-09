idf_component_register(
    SRCS "src/comm_rs485.c"
    INCLUDE_DIRS "include"
    REQUIRES esp_driver_uart freertos esp_system
)
