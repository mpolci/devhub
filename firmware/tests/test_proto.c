#include <string.h>

#include "app/ports.h"
#include "app/relay.h"
#include "proto/proto.h"
#include "build_info.h"
#include "test.h"

const uint32_t fw_build_time = 0x6731A2B4u;

// --- Fakes ---------------------------------------------------------------------

static uint32_t now_ms;
static uint8_t defaults_mask, charge_reset_mask;
static int charge_resets[4];
static bool measure_ok;
static char labels[4][16], relay_label[16];
static uint16_t port_limits[4], tolerances[4], supply_ma;
static bool save_ok;
static int hub_resets, reboots, bootloaders;
static bool coil;

static void set_enabled(uint8_t port, bool on) {}
static void port_state(uint8_t port, uint8_t state, uint8_t origin) {
    proto_event(EVT_PORT_CHANGED, (const uint8_t[]){(uint8_t)(port + 1), state, origin}, 3);
}
static const ports_hw_t ports_hw = {set_enabled, port_state, NULL, NULL};

static void set_coil(bool e) {
    coil = e;
}
static const relay_hw_t relay_hw = {set_coil, NULL};

static uint32_t sys_now(void) {
    return now_ms;
}
static uint8_t sys_flags(void) {
    return SYS_HUB_CONFIGURED;
}
static int8_t sys_temp(void) {
    return 37;
}

static bool sys_measure(uint8_t port, uint16_t *ma, uint32_t *uah) {
    *ma = (uint16_t)(100 * (port + 1));
    *uah = 1000000u + port;
    return measure_ok;
}
static bool sys_reset_charge(uint8_t port) {
    charge_resets[port]++;
    return measure_ok;
}
static uint8_t sys_charge_reset_get(void) {
    return charge_reset_mask;
}
static void sys_charge_reset_set(uint8_t m) {
    charge_reset_mask = m;
}

static uint16_t sys_limit_get(uint8_t port) {
    return port_limits[port];
}
static uint16_t sys_limit_in_force(uint8_t port) {
    return port == 2 ? 960 : port_limits[port];
}
static uint16_t sys_tolerance_get(uint8_t port) {
    return tolerances[port];
}
static uint16_t sys_limit_set(uint8_t port, uint16_t ma, uint16_t tolerance_ms) {
    port_limits[port] = ma - ma % 10; // stands for the rounding to a step
    tolerances[port] = tolerance_ms;
    return port_limits[port];
}
static uint16_t sys_supply_get(void) {
    return supply_ma;
}
static void sys_supply_set(uint16_t ma) {
    supply_ma = ma;
}
static const char *sys_label_get(uint8_t port) {
    return labels[port];
}
static bool sys_label_set(uint8_t port, const char *text, uint8_t len) {
    if (len > 15 || (len && text[0] == '!')) { // '!' stands for any rejected text
        return false;
    }
    memset(labels[port], 0, sizeof labels[port]);
    memcpy(labels[port], text, len);
    return true;
}

static const char *sys_relay_label_get(uint8_t relay) {
    return relay_label;
}
static bool sys_relay_label_set(uint8_t relay, const char *text, uint8_t len) {
    if (len > 15 || (len && text[0] == '!')) {
        return false;
    }
    memset(relay_label, 0, sizeof relay_label);
    memcpy(relay_label, text, len);
    return true;
}

static void sys_uid(uint8_t uid[12]) {
    for (int i = 0; i < 12; i++) {
        uid[i] = (uint8_t)(0xA0 + i);
    }
}
static uint8_t sys_defaults_get(void) {
    return defaults_mask;
}
static void sys_defaults_set(uint8_t m) {
    defaults_mask = m;
}
static bool sys_defaults_save(void) {
    return save_ok;
}
static void sys_hub_reset(void) {
    hub_resets++;
}
static void sys_reboot(void) {
    reboots++;
}
static void sys_bootloader(void) {
    bootloaders++;
}

static const proto_sys_t sys = {
    .now = sys_now,
    .system_flags = sys_flags,
    .mcu_temp_c = sys_temp,
    .get_uid = sys_uid,
    .port_measure = sys_measure,
    .port_reset_charge = sys_reset_charge,
    .defaults_get = sys_defaults_get,
    .defaults_set = sys_defaults_set,
    .defaults_save = sys_defaults_save,
    .charge_reset_get = sys_charge_reset_get,
    .charge_reset_set = sys_charge_reset_set,
    .port_limit_get = sys_limit_get,
    .tolerance_get = sys_tolerance_get,
    .limit_in_force = sys_limit_in_force,
    .port_limit_set = sys_limit_set,
    .supply_get = sys_supply_get,
    .supply_set = sys_supply_set,
    .label_get = sys_label_get,
    .label_set = sys_label_set,
    .relay_label_get = sys_relay_label_get,
    .relay_label_set = sys_relay_label_set,
    .request_hub_reset = sys_hub_reset,
    .request_reboot = sys_reboot,
    .request_bootloader = sys_bootloader,
};

static void setup(void) {
    now_ms = 0;
    defaults_mask = 0x0F;
    charge_reset_mask = 0;
    memset(charge_resets, 0, sizeof charge_resets);
    measure_ok = true;
    memset(labels, 0, sizeof labels);
    memset(relay_label, 0, sizeof relay_label);
    for (int i = 0; i < 4; i++) {
        port_limits[i] = 2670;
        tolerances[i] = 100;
    }
    supply_ma = 3000;
    save_ok = true;
    hub_resets = reboots = bootloaders = 0;
    ports_init(&ports_hw);
    relay_init(&relay_hw);
    proto_init(&sys);
}

static uint8_t seq;

// Send a command; returns the next queued report (or NULL) and pops it.
static const uint8_t *command(uint8_t cmd, const uint8_t *args, uint8_t len) {
    static uint8_t copy[PROTO_REPORT_SIZE];
    uint8_t report[PROTO_REPORT_SIZE] = {REPORT_ID_COMMAND, cmd, ++seq};
    if (len) {
        memcpy(&report[3], args, len);
    }
    proto_handle(report, sizeof report);
    const uint8_t *r = proto_tx_peek();
    if (!r) {
        return NULL;
    }
    memcpy(copy, r, sizeof copy);
    proto_tx_pop();
    return copy;
}

#define ARGS(...) (const uint8_t[]){__VA_ARGS__}, sizeof((const uint8_t[]){__VA_ARGS__})

// Next queued report of the given ID, skipping others.
static const uint8_t *next_of(uint8_t id) {
    static uint8_t copy[PROTO_REPORT_SIZE];
    const uint8_t *r;
    while ((r = proto_tx_peek()) != NULL) {
        memcpy(copy, r, sizeof copy);
        proto_tx_pop();
        if (copy[0] == id) {
            return copy;
        }
    }
    return NULL;
}

// --- Tests ---------------------------------------------------------------------

static void test_get_info_layout(void) {
    setup();
    const uint8_t *r = command(CMD_GET_INFO, NULL, 0);
    CHECK(r != NULL);
    CHECK_EQ(r[0], REPORT_ID_RESPONSE);
    CHECK_EQ(r[1], CMD_GET_INFO);
    CHECK_EQ(r[2], seq);
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(r[4], PROTO_VERSION_MAJOR);
    CHECK_EQ(r[5], PROTO_VERSION_MINOR);
    CHECK_EQ(r[9], 4);  // n_ports
    CHECK_EQ(r[10], 1); // n_relays
    CHECK_EQ(r[11], CAP_CDC_CONSOLE);
    CHECK_EQ(r[15], 0xA0); // serial
    CHECK_EQ(r[26], 0xAB);
    CHECK_EQ(r[27] | (r[28] << 8) | (r[29] << 16) | ((uint32_t)r[30] << 24), fw_build_time);
}

static void test_get_status_layout(void) {
    setup();
    ports_set(1, true, ORIGIN_COMMAND, 0);
    ports_warning(1, PORT_WARN_BACK_VOLTAGE);
    ports_set(2, true, ORIGIN_COMMAND, 200);
    ports_fault(2, PORT_FAULT_OVERCURRENT);
    relay_set(true, ORIGIN_COMMAND);
    while (proto_tx_peek()) {
        proto_tx_pop();
    }
    const uint8_t *r = command(CMD_GET_STATUS, NULL, 0);
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(r[4], SYS_HUB_CONFIGURED);
    // Each port: state, fault, warning, current (u16 mA), charge (u32 µAh).
    CHECK_EQ(r[5], 0);                       // port 1 state
    CHECK_EQ(r[14], PORT_STATE_ENABLED);     // port 2 state
    CHECK_EQ(r[16], PORT_WARN_BACK_VOLTAGE); // port 2 warning
    CHECK_EQ(r[17] | (r[18] << 8), 200);     // port 2 current
    CHECK_EQ((uint32_t)r[19] | ((uint32_t)r[20] << 8) | ((uint32_t)r[21] << 16) | ((uint32_t)r[22] << 24),
             1000001u);                      // port 2 charge
    CHECK_EQ(r[23], PORT_STATE_FAULT);       // port 3 state
    CHECK_EQ(r[24], PORT_FAULT_OVERCURRENT); // port 3 fault
    CHECK_EQ(r[41], RELAY_STATE_DISCONNECTED);
    CHECK_EQ(r[42], 37); // MCU temperature
}

static void test_status_without_measurements(void) {
    setup();
    measure_ok = false;
    const uint8_t *r = command(CMD_GET_STATUS, NULL, 0);
    CHECK_EQ(r[8] | (r[9] << 8), 0xFFFF); // port 1 current not available
    CHECK_EQ(r[10] & r[11] & r[12] & r[13], 0xFF);
}

static void test_charge_commands(void) {
    setup();
    const uint8_t *r = command(CMD_RESET_CHARGE, ARGS(3));
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(charge_resets[2], 1);
    r = command(CMD_RESET_CHARGE, ARGS(5));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    measure_ok = false;
    r = command(CMD_RESET_CHARGE, ARGS(1));
    CHECK_EQ(r[3], ST_HW_ERROR);

    r = command(CMD_SET_CHARGE_RESET, ARGS(0x05));
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(charge_reset_mask, 0x05);
    r = command(CMD_GET_CHARGE_RESET, NULL, 0);
    CHECK_EQ(r[4], 0x05);
    r = command(CMD_SET_CHARGE_RESET, ARGS(0x10));
    CHECK_EQ(r[3], ST_BAD_PARAM);
}

static void test_label_commands(void) {
    setup();
    const uint8_t *r = command(CMD_SET_LABEL, ARGS(2, 'e', 's', 'p'));
    CHECK_EQ(r[3], ST_OK);
    CHECK(strcmp(labels[1], "esp") == 0);
    r = command(CMD_GET_LABEL, ARGS(2));
    CHECK_EQ(r[3], ST_OK);
    CHECK(memcmp(&r[4], "esp\0", 4) == 0);
    r = command(CMD_SET_LABEL, ARGS(2, '!'));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    // 16 bytes without a terminator: longer than a label.
    r = command(CMD_SET_LABEL, ARGS(1, 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'm', 'n', 'o', 'p'));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_SET_LABEL, ARGS(2));
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(labels[1][0], 0); // cleared
    r = command(CMD_GET_LABEL, ARGS(5));
    CHECK_EQ(r[3], ST_BAD_PARAM);
}

static void test_relay_label_commands(void) {
    setup();
    const uint8_t *r = command(CMD_SET_RELAY_LABEL, ARGS(1, 'd', 'u', 't'));
    CHECK_EQ(r[3], ST_OK);
    CHECK(strcmp(relay_label, "dut") == 0);
    CHECK_EQ(labels[0][0], 0); // port labels untouched
    r = command(CMD_GET_RELAY_LABEL, ARGS(1));
    CHECK_EQ(r[3], ST_OK);
    CHECK(memcmp(&r[4], "dut\0", 4) == 0);
    r = command(CMD_SET_RELAY_LABEL, ARGS(1, '!'));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_SET_RELAY_LABEL, ARGS(2, 'x'));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_GET_RELAY_LABEL, ARGS(0));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_SET_RELAY_LABEL, ARGS(1));
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(relay_label[0], 0); // cleared
}

static void test_limit_commands(void) {
    setup();
    const uint8_t *r = command(CMD_SET_PORT_LIMIT, ARGS(2, 0x2D, 0x04, 0xF4, 0x01)); // 1069 mA, 500 ms
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(port_limits[1], 1060);
    CHECK_EQ(tolerances[1], 500);
    r = command(CMD_SET_PORT_LIMIT, ARGS(2, 0x10, 0x02, 0x64, 0x00)); // 528 mA: below the lowest step
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_SET_PORT_LIMIT, ARGS(2, 0x2D, 0x04, 0x0A, 0x00)); // 10 ms: below the tolerance range
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_SET_PORT_LIMIT, ARGS(5, 0x00, 0x10, 0x64, 0x00));
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_SET_SUPPLY_LIMIT, ARGS(0x88, 0x13)); // 5000 mA
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(supply_ma, 5000);
    r = command(CMD_SET_SUPPLY_LIMIT, ARGS(0xF4, 0x01)); // 500 mA
    CHECK_EQ(r[3], ST_BAD_PARAM);
    r = command(CMD_GET_LIMITS, NULL, 0);
    CHECK_EQ(r[4] | (r[5] << 8), 2670);
    CHECK_EQ(r[6] | (r[7] << 8), 1060);
    CHECK_EQ(r[12] | (r[13] << 8), 5000);
    CHECK_EQ(r[14] | (r[15] << 8), 100); // port 1 tolerance
    CHECK_EQ(r[16] | (r[17] << 8), 500); // port 2 tolerance
    CHECK_EQ(r[22] | (r[23] << 8), 2670); // port 1 limit in force
    CHECK_EQ(r[26] | (r[27] << 8), 960);  // port 3 limit in force: reduced
}

static void test_set_port_and_event(void) {
    setup();
    const uint8_t *r = command(CMD_SET_PORT, ARGS(2, 1));
    // The state change event is queued before the response.
    CHECK_EQ(r[0], REPORT_ID_EVENT);
    CHECK_EQ(r[1], EVT_PORT_CHANGED);
    CHECK_EQ(r[2], 2);
    CHECK_EQ(r[3], PORT_STATE_ENABLED);
    CHECK_EQ(r[4], ORIGIN_COMMAND);
    r = next_of(REPORT_ID_RESPONSE);
    CHECK(r != NULL && r[1] == CMD_SET_PORT && r[3] == ST_OK);
    CHECK_EQ(ports_state(1), PORT_STATE_ENABLED);
}

static void test_bad_parameters(void) {
    setup();
    CHECK_EQ(command(CMD_SET_PORT, ARGS(0, 1))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_SET_PORT, ARGS(5, 1))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_SET_PORT, ARGS(1, 2))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_CYCLE_PORT, ARGS(1, 0x10, 0x00))[3], ST_BAD_PARAM); // 16 ms
    CHECK_EQ(command(CMD_SET_ALL, ARGS(7))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_SET_RELAY, ARGS(2, 1))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_PULSE_RELAY, ARGS(1, 5, 0))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_SET_DEFAULTS, ARGS(0x10))[3], ST_BAD_PARAM);
    CHECK_EQ(command(CMD_CLEAR_FAULT, ARGS(9))[3], ST_BAD_PARAM);
    CHECK_EQ(command(0x66, NULL, 0)[3], ST_UNKNOWN_CMD);
}

static void test_cycle_command(void) {
    setup();
    const uint8_t *r = command(CMD_CYCLE_PORT, ARGS(1, 0xE8, 0x03)); // 1000 ms, little endian
    r = r[0] == REPORT_ID_RESPONSE ? r : next_of(REPORT_ID_RESPONSE);
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(ports_state(0), PORT_STATE_CYCLE);
    ports_task(999);
    CHECK_EQ(ports_state(0), PORT_STATE_CYCLE);
    ports_task(1000);
    CHECK_EQ(ports_state(0), PORT_STATE_ENABLED);
}

static void test_port_fault_status(void) {
    setup();
    ports_set(0, true, ORIGIN_COMMAND, 0);
    ports_fault(0, PORT_FAULT_OVERCURRENT);
    while (proto_tx_peek()) {
        proto_tx_pop();
    }
    CHECK_EQ(command(CMD_CYCLE_PORT, ARGS(1, 0, 0))[3], ST_PORT_FAULT);
    const uint8_t *r = command(CMD_CLEAR_FAULT, ARGS(1));
    r = r[0] == REPORT_ID_RESPONSE ? r : next_of(REPORT_ID_RESPONSE);
    CHECK_EQ(r[3], ST_OK);
    CHECK_EQ(ports_state(0), 0);
}

static void test_relay_commands(void) {
    setup();
    CHECK_EQ(command(CMD_SET_RELAY, ARGS(1, 1))[3], ST_OK);
    CHECK(coil);
    CHECK_EQ(command(CMD_SET_RELAY, ARGS(1, 0))[3], ST_OK);
    CHECK(!coil);
    CHECK_EQ(command(CMD_PULSE_RELAY, ARGS(1, 0xF4, 0x01))[3], ST_OK); // 500 ms
    CHECK(coil);
    relay_task(500);
    CHECK(!coil);
}

static void test_defaults(void) {
    setup();
    CHECK_EQ(command(CMD_GET_DEFAULTS, NULL, 0)[4], 0x0F);
    CHECK_EQ(command(CMD_SET_DEFAULTS, ARGS(0x05))[3], ST_OK);
    CHECK_EQ(command(CMD_GET_DEFAULTS, NULL, 0)[4], 0x05);
    CHECK_EQ(command(CMD_SAVE_DEFAULTS, NULL, 0)[3], ST_OK);
    save_ok = false;
    CHECK_EQ(command(CMD_SAVE_DEFAULTS, NULL, 0)[3], ST_STORAGE_ERROR);
}

static void test_system_commands(void) {
    setup();
    CHECK_EQ(command(CMD_RESET_HUB, NULL, 0)[3], ST_OK);
    CHECK_EQ(hub_resets, 1);
    CHECK(command(CMD_REBOOT, NULL, 0) == NULL); // no response
    CHECK_EQ(reboots, 1);
    CHECK_EQ(command(CMD_ENTER_BOOTLOADER, ARGS(1, 2, 3, 4))[3], ST_BAD_PARAM);
    CHECK_EQ(bootloaders, 0);
    CHECK(command(CMD_ENTER_BOOTLOADER, ARGS('D', 'F', 'U', '!')) == NULL);
    CHECK_EQ(bootloaders, 1);
}

static void test_ignores_other_reports_and_queue_overflow(void) {
    setup();
    uint8_t report[PROTO_REPORT_SIZE] = {REPORT_ID_RESPONSE, CMD_GET_INFO, 1};
    proto_handle(report, sizeof report);
    CHECK(proto_tx_peek() == NULL);
    proto_handle(report, 2); // too short
    CHECK(proto_tx_peek() == NULL);

    for (int i = 0; i < 40; i++) { // more than the queue holds: extra events dropped
        proto_event(EVT_POWER_CHANGED, (const uint8_t[]){(uint8_t)i}, 1);
    }
    int n = 0;
    const uint8_t *r;
    uint8_t first = 0xFF;
    while ((r = proto_tx_peek()) != NULL) {
        if (n == 0) {
            first = r[2];
        }
        n++;
        proto_tx_pop();
    }
    CHECK_EQ(n, 14);
    CHECK_EQ(first, 0); // oldest kept, newest dropped

    // A full event backlog still leaves room for a command response.
    for (int i = 0; i < 40; i++) {
        proto_event(EVT_POWER_CHANGED, (const uint8_t[]){(uint8_t)i}, 1);
    }
    uint8_t cmd[PROTO_REPORT_SIZE] = {REPORT_ID_COMMAND, CMD_GET_DEFAULTS, 9};
    proto_handle(cmd, sizeof cmd);
    r = next_of(REPORT_ID_RESPONSE);
    CHECK(r != NULL && r[1] == CMD_GET_DEFAULTS && r[2] == 9);
}

int main(void) {
    RUN(test_get_info_layout);
    RUN(test_get_status_layout);
    RUN(test_status_without_measurements);
    RUN(test_charge_commands);
    RUN(test_label_commands);
    RUN(test_relay_label_commands);
    RUN(test_limit_commands);
    RUN(test_set_port_and_event);
    RUN(test_bad_parameters);
    RUN(test_cycle_command);
    RUN(test_port_fault_status);
    RUN(test_relay_commands);
    RUN(test_defaults);
    RUN(test_system_commands);
    RUN(test_ignores_other_reports_and_queue_overflow);
    return TEST_RESULT();
}
