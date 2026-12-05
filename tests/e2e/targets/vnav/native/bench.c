/*
 * Round trip of one forwarded transfer.
 *   bench cuse [n]  I2C_RDWR on /dev/i2c-1 (barometer id) and SPI_IOC_MESSAGE on /dev/spidev1.2 (IMU WHO_AM_I)
 *   bench check     one call of each ioctl a client uses, with the answers checked; prints the pointer size
 * "bad" counts replies that differ from the id of the chip of the board, which is the first one that answers.
 */
#include <fcntl.h>
#include <linux/i2c-dev.h>
#include <linux/i2c.h>
#include <linux/spi/spidev.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static double now_us(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e6 + t.tv_nsec / 1e3;
}

static int cmp(const void *a, const void *b) { return *(double *)a < *(double *)b ? -1 : *(double *)a > *(double *)b; }

static void report(const char *name, double *v, int n, int errors, int bad)
{
    double sum = 0;
    for (int i = 0; i < n; i++)
        sum += v[i];
    qsort(v, n, sizeof *v, cmp);
    printf("%-34s n=%d errors=%d bad=%d mean=%.1f p50=%.1f p99=%.1f max=%.1f us\n", name, n, errors, bad, sum / n,
           v[n / 2], v[(int)(n * 0.99)], v[n - 1]);
    fflush(stdout);
}

/* The id registers of the barometer and of the IMU, of the default chips (BMP280, ICM20602) and of the alternative ones
 * (BMP388, LSM6DSV): the board has the first one that answers */
static const struct {
    uint8_t reg, id;
} i2c_ids[] = {{0xD0, 0x58}, {0x00, 0x50}}, spi_ids[] = {{0x75 | 0x80, 0x12}, {0x0F | 0x80, 0x70}};
#define N_IDS 2

static int bench_cuse(int n)
{
    double *v = malloc(n * sizeof *v);
    int errors = 0, bad = 0, k = 0;
    int fd = open("/dev/i2c-1", O_RDWR);
    uint8_t reg, id = 0;
    struct i2c_msg m[2] = {{.addr = 0x76, .flags = 0, .len = 1, .buf = &reg},
                           {.addr = 0x76, .flags = I2C_M_RD, .len = 1, .buf = &id}};
    struct i2c_rdwr_ioctl_data d = {.msgs = m, .nmsgs = 2};
    for (int j = 0; j < N_IDS; j++) {
        reg = i2c_ids[j].reg;
        id = 0xff;
        if (ioctl(fd, I2C_RDWR, &d) >= 0 && id == i2c_ids[j].id)
            k = j;
    }
    reg = i2c_ids[k].reg;
    for (int i = 0; i < n; i++) {
        id = 0xff;
        double t = now_us();
        if (ioctl(fd, I2C_RDWR, &d) < 0)
            errors++;
        else if (id != i2c_ids[k].id)
            bad++;
        v[i] = now_us() - t;
    }
    report("cuse i2c-1 0x76 RDWR(w1,r1)", v, n, errors, bad);
    close(fd);
    errors = bad = k = 0;
    fd = open("/dev/spidev1.2", O_RDWR);
    uint8_t tx[2] = {0, 0}, rx[2];
    struct spi_ioc_transfer t = {.tx_buf = (uintptr_t)tx, .rx_buf = (uintptr_t)rx, .len = 2};
    for (int j = 0; j < N_IDS; j++) {
        tx[0] = spi_ids[j].reg;
        rx[1] = 0xff;
        if (ioctl(fd, SPI_IOC_MESSAGE(1), &t) >= 0 && rx[1] == spi_ids[j].id)
            k = j;
    }
    tx[0] = spi_ids[k].reg;
    for (int i = 0; i < n; i++) {
        rx[1] = 0xff;
        double s = now_us();
        if (ioctl(fd, SPI_IOC_MESSAGE(1), &t) < 0)
            errors++;
        else if (rx[1] != spi_ids[k].id)
            bad++;
        v[i] = now_us() - s;
    }
    report("cuse spidev1.2 MESSAGE(1) 2 B", v, n, errors, bad);
    return 0;
}

static int failures;

static void check(int ok, const char *what)
{
    printf("%s: %s\n", ok ? "PASS" : "FAIL", what);
    failures += !ok;
}

/* How ArduPilot fills the 64-bit buffer fields: a 32-bit pointer above 2 GiB is sign extended */
static uint64_t user_ptr(const void *p) { return (uint64_t)(intptr_t)p; }

/* A 32-bit build of this runs as a compat client of the 64-bit kernel */
static int check_ioctls(void)
{
    printf("pointer size %zu\n", sizeof(void *));
    int fd = open("/dev/i2c-1", O_RDWR);
    if (fd < 0) {
        perror("open i2c-1");
        return 1;
    }
    unsigned long funcs = 0;
    check(ioctl(fd, I2C_FUNCS, &funcs) == 0 && (funcs & I2C_FUNC_I2C), "I2C_FUNCS");
    check(ioctl(fd, I2C_SLAVE, 0x76) == 0, "I2C_SLAVE");
    struct i2c_smbus_ioctl_data sm = {I2C_SMBUS_WRITE, 0xD0, I2C_SMBUS_BYTE, NULL};
    check(ioctl(fd, I2C_SMBUS, &sm) == 0, "I2C_SMBUS write byte");
    int smbus_ok = 0, rdwr_ok = 0;
    for (int k = 0; k < N_IDS; k++) {
        union i2c_smbus_data data = {.word = 0xffff};
        sm = (struct i2c_smbus_ioctl_data){I2C_SMBUS_READ, i2c_ids[k].reg, I2C_SMBUS_BYTE_DATA, &data};
        smbus_ok |= ioctl(fd, I2C_SMBUS, &sm) == 0 && data.byte == i2c_ids[k].id;
        uint8_t reg = i2c_ids[k].reg, id = 0xff;
        struct i2c_msg m[2] = {{.addr = 0x76, .flags = 0, .len = 1, .buf = &reg},
                               {.addr = 0x76, .flags = I2C_M_RD, .len = 1, .buf = &id}};
        struct i2c_rdwr_ioctl_data d = {.msgs = m, .nmsgs = 2};
        rdwr_ok |= ioctl(fd, I2C_RDWR, &d) == 2 && id == i2c_ids[k].id;
    }
    check(smbus_ok, "I2C_SMBUS read byte data, barometer id");
    check(rdwr_ok, "I2C_RDWR write 1, read 1, barometer id");
    close(fd);
    fd = open("/dev/spidev1.2", O_RDWR);
    if (fd < 0) {
        perror("open spidev1.2");
        return 1;
    }
    uint32_t speed = 0;
    check(ioctl(fd, SPI_IOC_RD_MAX_SPEED_HZ, &speed) == 0 && speed, "SPI_IOC_RD_MAX_SPEED_HZ");
    int full_duplex_ok = 0, two_transfers_ok = 0;
    for (int k = 0; k < N_IDS; k++) {
        uint8_t tx[2] = {spi_ids[k].reg, 0}, rx[2] = {0xff, 0xff};
        struct spi_ioc_transfer t = {.tx_buf = user_ptr(tx), .rx_buf = user_ptr(rx), .len = 2};
        full_duplex_ok |= ioctl(fd, SPI_IOC_MESSAGE(1), &t) == 2 && rx[1] == spi_ids[k].id;
        struct spi_ioc_transfer t2[2] = {{.tx_buf = user_ptr(tx), .len = 1}, {.rx_buf = user_ptr(rx), .len = 1}};
        rx[0] = 0xff;
        two_transfers_ok |= ioctl(fd, SPI_IOC_MESSAGE(2), t2) == 2 && rx[0] == spi_ids[k].id;
    }
    check(full_duplex_ok, "SPI_IOC_MESSAGE(1) full duplex, WHO_AM_I");
    check(two_transfers_ok, "SPI_IOC_MESSAGE(2) write then read, WHO_AM_I");
    close(fd);
    return failures;
}

int main(int argc, char **argv)
{
    if (argc >= 2 && !strcmp(argv[1], "cuse"))
        return bench_cuse(argc > 2 ? atoi(argv[2]) : 5000);
    if (argc >= 2 && !strcmp(argv[1], "check"))
        return check_ioctls();
    fprintf(stderr, "usage: bench cuse [n] | check\n");
    return 1;
}
