#include "board.h"

#include <string.h>

#include "driver/gpio.h"

static board_config_t s_active_config;
static bool s_initialized;
static bool s_can_transceiver_enabled;

static esp_err_t configure_output_gpio_if_valid(int gpio_num, int level)
{
    if (gpio_num < 0) {
        return ESP_OK;
    }

    if (!GPIO_IS_VALID_GPIO(gpio_num)) {
        return ESP_ERR_INVALID_ARG;
    }

    const gpio_config_t gpio_cfg = {
        .pin_bit_mask = (1ULL << gpio_num),
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };

    esp_err_t err = gpio_config(&gpio_cfg);
    if (err != ESP_OK) {
        return err;
    }

    return gpio_set_level(gpio_num, level);
}

void board_get_default_config(board_config_t *out_config)
{
    if (out_config == NULL) {
        return;
    }

    memset(out_config, 0, sizeof(*out_config));
    out_config->rs485_uart_num = 1;
    out_config->rs485_default_baud = 9600;
    out_config->can_default_bitrate = 500000;
    out_config->can_transceiver_standby_supported = true;

    // TODO(COMPILE_TIME): Verify all pin numbers against Waveshare ESP32-S3-RS485-CAN schematic.
    // TODO(COMPILE_TIME): Replace -1 placeholders with verified RS485 UART TX/RX/DE pin mapping.
    out_config->pins.rs485_tx_gpio = 17;
    out_config->pins.rs485_rx_gpio = 18;
    out_config->pins.rs485_de_re_gpio = 21;
    out_config->pins.can_tx_gpio = 15;
    out_config->pins.can_rx_gpio = 16;
    out_config->pins.can_standby_gpio = -1;
    out_config->pins.status_led_gpio = -1;
}

esp_err_t board_init(const board_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    esp_err_t err = configure_output_gpio_if_valid(config->pins.rs485_de_re_gpio, 0);
    if (err != ESP_OK) {
        return err;
    }

    err = configure_output_gpio_if_valid(config->pins.status_led_gpio, 0);
    if (err != ESP_OK) {
        return err;
    }

    if (config->can_transceiver_standby_supported) {
        err = configure_output_gpio_if_valid(config->pins.can_standby_gpio, 0);
        if (err != ESP_OK) {
            return err;
        }
        s_can_transceiver_enabled = true;
    } else {
        s_can_transceiver_enabled = true;
    }

    s_active_config = *config;
    s_initialized = true;
    return ESP_OK;
}

esp_err_t board_get_status(board_status_t *out_status)
{
    if (out_status == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    memset(out_status, 0, sizeof(*out_status));
    out_status->initialized = s_initialized;
    out_status->can_transceiver_enabled = s_can_transceiver_enabled;
    return ESP_OK;
}

esp_err_t board_set_can_transceiver_enabled(bool enabled)
{
    if (!s_initialized) {
        return ESP_ERR_INVALID_STATE;
    }

    if (!s_active_config.can_transceiver_standby_supported) {
        return ESP_ERR_NOT_SUPPORTED;
    }

    if (s_active_config.pins.can_standby_gpio < 0) {
        return ESP_ERR_NOT_SUPPORTED;
    }

    const int standby_level = enabled ? 0 : 1;
    esp_err_t err = gpio_set_level(s_active_config.pins.can_standby_gpio, standby_level);
    if (err != ESP_OK) {
        return err;
    }

    s_can_transceiver_enabled = enabled;
    return ESP_OK;
}

const board_config_t *board_get_active_config(void)
{
    return s_initialized ? &s_active_config : NULL;
}
