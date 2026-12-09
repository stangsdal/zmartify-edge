#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

typedef struct {
    int rs485_tx_gpio;
    int rs485_rx_gpio;
    int rs485_de_re_gpio;
    int can_tx_gpio;
    int can_rx_gpio;
    int can_standby_gpio;
    int status_led_gpio;
} board_pin_map_t;

typedef struct {
    int rs485_uart_num;
    uint32_t rs485_default_baud;
    uint32_t can_default_bitrate;
    bool can_transceiver_standby_supported;
    board_pin_map_t pins;
} board_config_t;

typedef struct {
    bool initialized;
    bool can_transceiver_enabled;
} board_status_t;

void board_get_default_config(board_config_t *out_config);
esp_err_t board_init(const board_config_t *config);
esp_err_t board_get_status(board_status_t *out_status);
esp_err_t board_set_can_transceiver_enabled(bool enabled);
const board_config_t *board_get_active_config(void);
