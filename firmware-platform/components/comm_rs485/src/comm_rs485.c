#include "comm_rs485.h"

#include <string.h>

#include "driver/uart.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

static const char *TAG = "comm_rs485";

static rs485_config_t s_config;
static rs485_stats_t s_stats;
static QueueHandle_t s_rx_queue;
static QueueHandle_t s_tx_queue;
static QueueHandle_t s_tx_high_queue;
static SemaphoreHandle_t s_stats_lock;
static TaskHandle_t s_rx_task;
static TaskHandle_t s_tx_task;
static bool s_running;

static uart_parity_t to_uart_parity(rs485_parity_t parity)
{
    switch (parity) {
    case RS485_PARITY_EVEN:
        return UART_PARITY_EVEN;
    case RS485_PARITY_ODD:
        return UART_PARITY_ODD;
    case RS485_PARITY_NONE:
    default:
        return UART_PARITY_DISABLE;
    }
}

static uart_stop_bits_t to_uart_stop_bits(uint8_t stop_bits)
{
    return stop_bits == 2 ? UART_STOP_BITS_2 : UART_STOP_BITS_1;
}

static void rs485_rx_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);

    while (s_running) {
        uint8_t rx_buf[RS485_FRAME_MAX_LEN];
        const int read_len = uart_read_bytes(
            s_config.uart_num,
            rx_buf,
            sizeof(rx_buf),
            pdMS_TO_TICKS(50));

        if (read_len > 0) {
            rs485_frame_t frame;
            memset(&frame, 0, sizeof(frame));
            frame.len = (size_t)read_len;
            memcpy(frame.data, rx_buf, frame.len);

            if (xQueueSend(s_rx_queue, &frame, 0) == pdTRUE) {
                xSemaphoreTake(s_stats_lock, portMAX_DELAY);
                s_stats.rx_count++;
                xSemaphoreGive(s_stats_lock);
            }
        }

        esp_task_wdt_reset();
    }

    vTaskDelete(NULL);
}

static void rs485_tx_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);

    while (s_running) {
        rs485_frame_t frame;
        bool has_frame = false;

        if (s_tx_high_queue != NULL && xQueueReceive(s_tx_high_queue, &frame, 0) == pdTRUE) {
            has_frame = true;
        } else if (xQueueReceive(s_tx_queue, &frame, pdMS_TO_TICKS(100)) == pdTRUE) {
            has_frame = true;
        }

        if (has_frame) {
            const int written = uart_write_bytes(s_config.uart_num, (const char *)frame.data, frame.len);
            if (written > 0) {
                uart_wait_tx_done(s_config.uart_num, pdMS_TO_TICKS(100));
                xSemaphoreTake(s_stats_lock, portMAX_DELAY);
                s_stats.tx_count++;
                xSemaphoreGive(s_stats_lock);
            }
        }

        esp_task_wdt_reset();
    }

    vTaskDelete(NULL);
}

esp_err_t comm_rs485_init(const rs485_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    if (s_stats.initialized) {
        return ESP_ERR_INVALID_STATE;
    }

    if (config->baud_rate == 0) {
        return ESP_ERR_INVALID_ARG;
    }

    s_config = *config;

    if (s_config.rx_queue_len == 0) {
        s_config.rx_queue_len = 32;
    }
    if (s_config.tx_queue_len == 0) {
        s_config.tx_queue_len = 32;
    }
    if (s_config.tx_high_queue_len == 0) {
        s_config.tx_high_queue_len = 8;
    }
    if (s_config.task_stack_size == 0) {
        s_config.task_stack_size = 4096;
    }
    if (s_config.task_priority == 0) {
        s_config.task_priority = (uint8_t)(tskIDLE_PRIORITY + 4);
    }

    const uart_config_t uart_cfg = {
        .baud_rate = (int)s_config.baud_rate,
        .data_bits = UART_DATA_8_BITS,
        .parity = to_uart_parity(s_config.parity),
        .stop_bits = to_uart_stop_bits(s_config.stop_bits),
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };

    esp_err_t err = uart_param_config(s_config.uart_num, &uart_cfg);
    if (err != ESP_OK) {
        return err;
    }

    err = uart_driver_install(s_config.uart_num, 2048, 2048, 0, NULL, 0);
    if (err != ESP_OK) {
        return err;
    }

    err = uart_set_pin(
        s_config.uart_num,
        s_config.tx_gpio >= 0 ? s_config.tx_gpio : UART_PIN_NO_CHANGE,
        s_config.rx_gpio >= 0 ? s_config.rx_gpio : UART_PIN_NO_CHANGE,
        s_config.de_re_gpio >= 0 ? s_config.de_re_gpio : UART_PIN_NO_CHANGE,
        UART_PIN_NO_CHANGE);
    if (err != ESP_OK) {
        uart_driver_delete(s_config.uart_num);
        return err;
    }

    err = uart_set_mode(s_config.uart_num, UART_MODE_RS485_HALF_DUPLEX);
    if (err != ESP_OK) {
        uart_driver_delete(s_config.uart_num);
        return err;
    }

    s_rx_queue = xQueueCreate(s_config.rx_queue_len, sizeof(rs485_frame_t));
    s_tx_queue = xQueueCreate(s_config.tx_queue_len, sizeof(rs485_frame_t));
    s_tx_high_queue = xQueueCreate(s_config.tx_high_queue_len, sizeof(rs485_frame_t));
    s_stats_lock = xSemaphoreCreateMutex();
    if (s_rx_queue == NULL || s_tx_queue == NULL || s_tx_high_queue == NULL || s_stats_lock == NULL) {
        if (s_rx_queue != NULL) {
            vQueueDelete(s_rx_queue);
            s_rx_queue = NULL;
        }
        if (s_tx_queue != NULL) {
            vQueueDelete(s_tx_queue);
            s_tx_queue = NULL;
        }
        if (s_tx_high_queue != NULL) {
            vQueueDelete(s_tx_high_queue);
            s_tx_high_queue = NULL;
        }
        if (s_stats_lock != NULL) {
            vSemaphoreDelete(s_stats_lock);
            s_stats_lock = NULL;
        }
        uart_driver_delete(s_config.uart_num);
        return ESP_ERR_NO_MEM;
    }

    memset(&s_stats, 0, sizeof(s_stats));
    s_stats.initialized = true;
    ESP_LOGI(TAG, "RS485 wrapper initialized on UART%d", s_config.uart_num);
    return ESP_OK;
}

esp_err_t comm_rs485_start(void)
{
    if (!s_stats.initialized) {
        return ESP_ERR_INVALID_STATE;
    }

    if (s_running) {
        return ESP_OK;
    }

    s_running = true;
    if (xTaskCreate(rs485_rx_task, "rs485_rx", s_config.task_stack_size, NULL, s_config.task_priority, &s_rx_task) != pdPASS) {
        s_running = false;
        return ESP_ERR_NO_MEM;
    }

    if (xTaskCreate(rs485_tx_task, "rs485_tx", s_config.task_stack_size, NULL, s_config.task_priority, &s_tx_task) != pdPASS) {
        s_running = false;
        vTaskDelete(s_rx_task);
        s_rx_task = NULL;
        return ESP_ERR_NO_MEM;
    }

    return ESP_OK;
}

esp_err_t comm_rs485_stop(void)
{
    if (!s_stats.initialized) {
        return ESP_ERR_INVALID_STATE;
    }

    s_running = false;

    if (s_rx_task != NULL) {
        vTaskDelete(s_rx_task);
        s_rx_task = NULL;
    }
    if (s_tx_task != NULL) {
        vTaskDelete(s_tx_task);
        s_tx_task = NULL;
    }

    if (s_rx_queue != NULL) {
        vQueueDelete(s_rx_queue);
        s_rx_queue = NULL;
    }
    if (s_tx_queue != NULL) {
        vQueueDelete(s_tx_queue);
        s_tx_queue = NULL;
    }
    if (s_tx_high_queue != NULL) {
        vQueueDelete(s_tx_high_queue);
        s_tx_high_queue = NULL;
    }
    if (s_stats_lock != NULL) {
        vSemaphoreDelete(s_stats_lock);
        s_stats_lock = NULL;
    }

    uart_driver_delete(s_config.uart_num);
    memset(&s_stats, 0, sizeof(s_stats));
    return ESP_OK;
}

esp_err_t comm_rs485_get_stats(rs485_stats_t *out_stats)
{
    if (out_stats == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    if (!s_stats.initialized || s_stats_lock == NULL) {
        return ESP_ERR_INVALID_STATE;
    }

    xSemaphoreTake(s_stats_lock, portMAX_DELAY);
    *out_stats = s_stats;
    xSemaphoreGive(s_stats_lock);
    return ESP_OK;
}

esp_err_t comm_rs485_send_frame_with_priority(const uint8_t *data, size_t len, uint32_t timeout_ms, rs485_tx_priority_t priority)
{
    if (!s_running) {
        return ESP_ERR_INVALID_STATE;
    }

    if (data == NULL || len == 0 || len > RS485_FRAME_MAX_LEN) {
        return ESP_ERR_INVALID_ARG;
    }

    rs485_frame_t frame;
    memset(&frame, 0, sizeof(frame));
    frame.len = len;
    memcpy(frame.data, data, len);

    QueueHandle_t target_queue = s_tx_queue;
    if (priority == RS485_TX_PRIORITY_HIGH) {
        target_queue = s_tx_high_queue;
    }

    if (xQueueSend(target_queue, &frame, pdMS_TO_TICKS(timeout_ms)) == pdTRUE) {
        return ESP_OK;
    }

    if (s_stats_lock != NULL) {
        xSemaphoreTake(s_stats_lock, portMAX_DELAY);
        s_stats.timeout_count++;
        s_stats.tx_timeout_count++;
        xSemaphoreGive(s_stats_lock);
    }
    return ESP_ERR_TIMEOUT;
}

esp_err_t comm_rs485_send_frame(const uint8_t *data, size_t len, uint32_t timeout_ms)
{
    return comm_rs485_send_frame_with_priority(data, len, timeout_ms, RS485_TX_PRIORITY_NORMAL);
}

esp_err_t comm_rs485_receive_frame_ex(rs485_frame_t *out_frame, uint32_t timeout_ms, bool count_timeout)
{
    if (!s_running) {
        return ESP_ERR_INVALID_STATE;
    }

    if (out_frame == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    if (xQueueReceive(s_rx_queue, out_frame, pdMS_TO_TICKS(timeout_ms)) == pdTRUE) {
        return ESP_OK;
    }

    if (count_timeout && s_stats_lock != NULL) {
        xSemaphoreTake(s_stats_lock, portMAX_DELAY);
        s_stats.timeout_count++;
        s_stats.rx_timeout_count++;
        xSemaphoreGive(s_stats_lock);
    }
    return ESP_ERR_TIMEOUT;
}

esp_err_t comm_rs485_receive_frame(rs485_frame_t *out_frame, uint32_t timeout_ms)
{
    return comm_rs485_receive_frame_ex(out_frame, timeout_ms, true);
}
