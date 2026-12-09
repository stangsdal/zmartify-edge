#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define RS485_FRAME_MAX_LEN 256U

typedef enum {
    RS485_PARITY_NONE = 0,
    RS485_PARITY_EVEN,
    RS485_PARITY_ODD
} rs485_parity_t;

typedef enum {
    RS485_TX_PRIORITY_NORMAL = 0,
    RS485_TX_PRIORITY_HIGH = 1,
} rs485_tx_priority_t;

typedef struct {
    int uart_num;
    int tx_gpio;
    int rx_gpio;
    int de_re_gpio;
    uint32_t baud_rate;
    rs485_parity_t parity;
    uint8_t stop_bits;
    uint16_t rx_queue_len;
    uint16_t tx_queue_len;
    uint16_t tx_high_queue_len;
    uint32_t task_stack_size;
    uint8_t task_priority;
} rs485_config_t;

typedef struct {
    size_t len;
    uint8_t data[RS485_FRAME_MAX_LEN];
} rs485_frame_t;

typedef struct {
    uint32_t rx_count;
    uint32_t tx_count;
    uint32_t timeout_count;
    uint32_t crc_error_count;
    uint32_t bus_error_count;
    uint32_t tx_timeout_count;
    uint32_t rx_timeout_count;
    bool initialized;
} rs485_stats_t;

esp_err_t comm_rs485_init(const rs485_config_t *config);
esp_err_t comm_rs485_start(void);
esp_err_t comm_rs485_stop(void);
esp_err_t comm_rs485_get_stats(rs485_stats_t *out_stats);
esp_err_t comm_rs485_send_frame_with_priority(const uint8_t *data, size_t len, uint32_t timeout_ms, rs485_tx_priority_t priority);
esp_err_t comm_rs485_send_frame(const uint8_t *data, size_t len, uint32_t timeout_ms);
esp_err_t comm_rs485_receive_frame_ex(rs485_frame_t *out_frame, uint32_t timeout_ms, bool count_timeout);
esp_err_t comm_rs485_receive_frame(rs485_frame_t *out_frame, uint32_t timeout_ms);

#ifdef __cplusplus
}
#endif
