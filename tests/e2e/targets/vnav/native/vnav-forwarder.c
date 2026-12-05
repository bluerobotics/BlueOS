/*
 * One process serves one Navigator device name (/dev/i2c-N or /dev/spidevB.C) and forwards each transfer to SITL
 * with the vnav-bridge protocol, version 0.
 * usage: vnav-forwarder i2c <bus> | spi <bus> <cs> [-f] [-d]   (env VNAV_HOST, VNAV_PORT)
 */
#define FUSE_USE_VERSION 31
#include <arpa/inet.h>
#include <errno.h>
#include <fuse3/cuse_lowlevel.h>
#include <linux/i2c-dev.h>
#include <linux/i2c.h>
#include <linux/spi/spidev.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <unistd.h>

#define I2C_MAX_MSGS 42
#define PAYLOAD_MAX 4096 /* per message, the same limit as the bridge */
#define SPI_BUFSIZ PAYLOAD_MAX
#define MAX_IOV (2 + I2C_MAX_MSGS)

static int is_i2c, bus, cs;
static int sock = -1;
static uint8_t spi_mode, spi_lsb, spi_bits = 8;
static uint32_t spi_speed = 500000;

/* What a 32-bit client sends to a 64-bit kernel: the same structs with 32-bit pointers */
struct compat_i2c_msg {
    uint16_t addr, flags, len;
    uint32_t buf;
};
struct compat_i2c_rdwr_ioctl_data {
    uint32_t msgs, nmsgs;
};
struct compat_i2c_smbus_ioctl_data {
    uint8_t read_write, command;
    uint32_t size, data;
};

struct fd_state {
    uint16_t addr;
};

/* A request: 5 byte header, then per message a 4 byte header and its payload. Built in one buffer. */
struct req {
    uint8_t buf[5 + 4 * I2C_MAX_MSGS + PAYLOAD_MAX * I2C_MAX_MSGS];
    size_t len;
};
static struct req r; /* the fuse loop is single threaded */

static void req_init(uint8_t op, uint8_t target, uint8_t nmsgs)
{
    r.buf[0] = 0;
    r.buf[1] = op;
    r.buf[2] = bus;
    r.buf[3] = target;
    r.buf[4] = nmsgs;
    r.len = 5;
}

static void req_msg(uint8_t flags, uint8_t addr, uint16_t len, const void *payload, size_t plen)
{
    r.buf[r.len++] = flags;
    r.buf[r.len++] = addr;
    r.buf[r.len++] = len & 0xff;
    r.buf[r.len++] = len >> 8;
    if (plen) {
        memcpy(r.buf + r.len, payload, plen);
        r.len += plen;
    }
}

static int recv_all(int fd, void *p, size_t n)
{
    while (n) {
        ssize_t k = recv(fd, p, n, 0);
        if (k <= 0) {
            if (!k)
                errno = ECONNRESET;
            return -1;
        }
        p = (uint8_t *)p + k;
        n -= k;
    }
    return 0;
}

static int connect_sitl(void)
{
    const char *host = getenv("VNAV_HOST");
    const char *port = getenv("VNAV_PORT");
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(port ? atoi(port) : 5770)};
    if (inet_pton(AF_INET, host ? host : "127.0.0.1", &a.sin_addr) != 1)
        return -1;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return -1;
    struct timeval tv = {.tv_sec = 5};
    int one = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
    if (connect(fd, (struct sockaddr *)&a, sizeof a) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

/* Sends r. Returns the response status (>= 0) with rxlen bytes in rx, or -errno. Reconnects on a broken socket. */
static int forward_once(uint8_t *rx, size_t rxlen)
{
    for (int attempt = 0; attempt < 2; attempt++) {
        if (sock < 0 && (sock = connect_sitl()) < 0)
            return -EIO;
        if (send(sock, r.buf, r.len, MSG_NOSIGNAL) == (ssize_t)r.len) {
            int32_t status;
            if (recv_all(sock, &status, 4) == 0 && (status < 0 || !rxlen || recv_all(sock, rx, rxlen) == 0))
                return status;
            /* SITL may have run the transfer (after a timeout, or before it closed), so it must not be sent again */
            close(sock);
            sock = -1;
            return -EIO;
        }
        close(sock);
        sock = -1;
    }
    return -EIO;
}

/* SITL answers -EAGAIN while it starts. */
static int forward(uint8_t *rx, size_t rxlen)
{
    int s = forward_once(rx, rxlen);
    for (int i = 0; s == -EAGAIN && i < 500; i++) {
        usleep(10000);
        s = forward_once(rx, rxlen);
    }
    return s;
}

static void retry(fuse_req_t req, struct iovec *in, int nin, struct iovec *out, int nout)
{
    fuse_reply_ioctl_retry(req, in, nin, out, nout);
}

static void reply(fuse_req_t req, int status, const uint8_t *rx, size_t rxlen)
{
    if (status < 0)
        fuse_reply_err(req, -status);
    else
        fuse_reply_ioctl(req, status, rx, rxlen);
}

static void i2c_smbus(fuse_req_t req, struct fd_state *st, void *arg, const char *in_buf, size_t in_bufsz,
                      size_t out_bufsz, int compat)
{
    struct i2c_smbus_ioctl_data sd;
    struct iovec in[2], out[1];
    size_t ssz = compat ? sizeof(struct compat_i2c_smbus_ioctl_data) : sizeof sd;
    if (in_bufsz < ssz) {
        struct iovec i0 = {arg, ssz};
        retry(req, &i0, 1, NULL, 0);
        return;
    }
    if (compat) {
        struct compat_i2c_smbus_ioctl_data c;
        memcpy(&c, in_buf, sizeof c);
        sd = (struct i2c_smbus_ioctl_data){c.read_write, c.command, c.size, (void *)(uintptr_t)c.data};
    } else {
        memcpy(&sd, in_buf, sizeof sd);
    }
    if (sd.read_write > 1 || sd.size > I2C_SMBUS_I2C_BLOCK_DATA) {
        fuse_reply_err(req, EINVAL);
        return;
    }
    int nodata = sd.size == I2C_SMBUS_QUICK || (sd.size == I2C_SMBUS_BYTE && sd.read_write == I2C_SMBUS_WRITE);
    if (!nodata && !sd.data) {
        fuse_reply_err(req, EINVAL);
        return;
    }
    if (sd.size > I2C_SMBUS_WORD_DATA) {
        fuse_reply_err(req, EOPNOTSUPP);
        return;
    }
    size_t dsz = sd.size == I2C_SMBUS_WORD_DATA ? 2 : (nodata ? 0 : 1);
    int rd = sd.read_write == I2C_SMBUS_READ && sd.size != I2C_SMBUS_QUICK;
    if (dsz && (in_bufsz != ssz + dsz || out_bufsz != (rd ? dsz : 0))) {
        in[0] = (struct iovec){arg, ssz};
        in[1] = (struct iovec){sd.data, dsz};
        out[0] = (struct iovec){sd.data, dsz};
        retry(req, in, 2, rd ? out : NULL, rd ? 1 : 0);
        return;
    }
    const uint8_t *din = (const uint8_t *)in_buf + ssz;
    uint8_t a = st->addr, w[3], val[2] = {0, 0};
    size_t rlen = 0;
    if (sd.size == I2C_SMBUS_QUICK) {
        req_init(1, a, 1);
        req_msg(sd.read_write == I2C_SMBUS_READ, a, 0, NULL, 0);
    } else if (sd.size == I2C_SMBUS_BYTE) {
        req_init(1, a, 1);
        if (rd) {
            req_msg(1, a, 1, NULL, 0);
            rlen = 1;
        } else {
            w[0] = sd.command;
            req_msg(0, a, 1, w, 1);
        }
    } else if (rd) {
        req_init(1, a, 2);
        w[0] = sd.command;
        req_msg(0, a, 1, w, 1);
        req_msg(1, a, dsz, NULL, 0);
        rlen = dsz;
    } else {
        req_init(1, a, 1);
        w[0] = sd.command;
        memcpy(w + 1, din, dsz);
        req_msg(0, a, 1 + dsz, w, 1 + dsz);
    }
    int s = forward(val, rlen);
    if (s < 0)
        fuse_reply_err(req, -s);
    else
        fuse_reply_ioctl(req, 0, rd ? val : NULL, rd ? dsz : 0);
}

static void i2c_ioctl(fuse_req_t req, unsigned cmd, void *arg, struct fuse_file_info *fi, const char *in_buf,
                      size_t in_bufsz, size_t out_bufsz, int compat)
{
    struct fd_state *st = (struct fd_state *)fi->fh;

    switch (cmd) {
    case I2C_SLAVE:
    case I2C_SLAVE_FORCE: {
        unsigned long a = (unsigned long)arg;
        if (a > 0x7f) {
            fuse_reply_err(req, EINVAL);
            return;
        }
        st->addr = a;
        fuse_reply_ioctl(req, 0, NULL, 0);
        return;
    }
    case I2C_TENBIT:
        /* The protocol has 7-bit addresses */
        if ((unsigned long)arg)
            fuse_reply_err(req, EINVAL);
        else
            fuse_reply_ioctl(req, 0, NULL, 0);
        return;
    case I2C_RETRIES:
    case I2C_TIMEOUT:
    case I2C_PEC:
        fuse_reply_ioctl(req, 0, NULL, 0);
        return;
    case I2C_FUNCS: {
        unsigned long f = I2C_FUNC_I2C | I2C_FUNC_SMBUS_QUICK | I2C_FUNC_SMBUS_READ_BYTE | I2C_FUNC_SMBUS_WRITE_BYTE |
                          I2C_FUNC_SMBUS_READ_BYTE_DATA | I2C_FUNC_SMBUS_WRITE_BYTE_DATA |
                          I2C_FUNC_SMBUS_READ_WORD_DATA | I2C_FUNC_SMBUS_WRITE_WORD_DATA;
        uint32_t f32 = f; /* the client's unsigned long */
        size_t fsz = compat ? sizeof f32 : sizeof f;
        struct iovec out = {arg, fsz};
        if (out_bufsz < fsz)
            retry(req, NULL, 0, &out, 1);
        else
            fuse_reply_ioctl(req, 0, compat ? (void *)&f32 : (void *)&f, fsz);
        return;
    }
    case I2C_RDWR: {
        struct i2c_rdwr_ioctl_data d;
        struct i2c_msg m[I2C_MAX_MSGS];
        struct iovec in[MAX_IOV], out[I2C_MAX_MSGS];
        int nin = 2, nout = 0;
        size_t w = 0, rsz = 0;
        size_t hsz = compat ? sizeof(struct compat_i2c_rdwr_ioctl_data) : sizeof d;
        size_t msz = compat ? sizeof(struct compat_i2c_msg) : sizeof(struct i2c_msg);

        if (in_bufsz < hsz) {
            struct iovec i0 = {arg, hsz};
            retry(req, &i0, 1, NULL, 0);
            return;
        }
        if (compat) {
            struct compat_i2c_rdwr_ioctl_data c;
            memcpy(&c, in_buf, sizeof c);
            d = (struct i2c_rdwr_ioctl_data){(void *)(uintptr_t)c.msgs, c.nmsgs};
        } else {
            memcpy(&d, in_buf, sizeof d);
        }
        if (d.nmsgs < 1 || d.nmsgs > I2C_MAX_MSGS) {
            fuse_reply_err(req, EINVAL);
            return;
        }
        size_t base = hsz + d.nmsgs * msz;
        in[0] = (struct iovec){arg, hsz};
        in[1] = (struct iovec){d.msgs, d.nmsgs * msz};
        if (in_bufsz < base) {
            retry(req, in, 2, NULL, 0);
            return;
        }
        for (unsigned i = 0; i < d.nmsgs; i++) {
            if (compat) {
                struct compat_i2c_msg c;
                memcpy(&c, in_buf + hsz + i * msz, sizeof c);
                m[i] = (struct i2c_msg){c.addr, c.flags, c.len, (void *)(uintptr_t)c.buf};
            } else {
                memcpy(&m[i], in_buf + hsz + i * msz, sizeof m[i]);
            }
        }
        for (unsigned i = 0; i < d.nmsgs; i++) {
            if (m[i].len > PAYLOAD_MAX || m[i].addr > 0x7f || (m[i].flags & (I2C_M_RECV_LEN | I2C_M_TEN))) {
                fuse_reply_err(req, EINVAL);
                return;
            }
            if (!m[i].len)
                continue;
            if (m[i].flags & I2C_M_RD) {
                out[nout++] = (struct iovec){m[i].buf, m[i].len};
                rsz += m[i].len;
            } else {
                in[nin++] = (struct iovec){m[i].buf, m[i].len};
                w += m[i].len;
            }
        }
        if (in_bufsz != base + w || out_bufsz != rsz) {
            retry(req, in, nin, out, nout);
            return;
        }
        req_init(1, m[0].addr, d.nmsgs);
        const uint8_t *wp = (const uint8_t *)in_buf + base;
        for (unsigned i = 0; i < d.nmsgs; i++) {
            if (m[i].flags & I2C_M_RD) {
                req_msg(1, m[i].addr, m[i].len, NULL, 0);
            } else {
                req_msg(0, m[i].addr, m[i].len, wp, m[i].len);
                wp += m[i].len;
            }
        }
        uint8_t *rx = malloc(rsz + 1);
        if (!rx) {
            fuse_reply_err(req, ENOMEM);
            return;
        }
        int s = forward(rx, rsz);
        reply(req, s, rx, rsz);
        free(rx);
        return;
    }
    case I2C_SMBUS:
        i2c_smbus(req, st, arg, in_buf, in_bufsz, out_bufsz, compat);
        return;
    default:
        fuse_reply_err(req, ENOTTY);
    }
}

static void spi_ioctl(fuse_req_t req, unsigned cmd, void *arg, const char *in_buf, size_t in_bufsz, size_t out_bufsz,
                      int compat)
{
    if (_IOC_TYPE(cmd) != SPI_IOC_MAGIC) {
        fuse_reply_err(req, ENOTTY);
        return;
    }
    if (_IOC_NR(cmd) == _IOC_NR(SPI_IOC_MESSAGE(0)) && _IOC_DIR(cmd) == _IOC_WRITE) {
        size_t tsz = _IOC_SIZE(cmd);
        if (tsz % sizeof(struct spi_ioc_transfer)) {
            fuse_reply_err(req, EINVAL);
            return;
        }
        unsigned n = tsz / sizeof(struct spi_ioc_transfer);
        if (!n) {
            fuse_reply_ioctl(req, 0, NULL, 0);
            return;
        }
        if (in_bufsz < tsz) {
            struct iovec i0 = {arg, tsz};
            retry(req, &i0, 1, NULL, 0);
            return;
        }
        struct spi_ioc_transfer *t = malloc(tsz);
        struct iovec *in = malloc((1 + n) * sizeof *in), *out = malloc(n * sizeof *out);
        if (!t || !in || !out) {
            free(t);
            free(in);
            free(out);
            fuse_reply_err(req, ENOMEM);
            return;
        }
        memcpy(t, in_buf, tsz);
        int nin = 1, nout = 0;
        size_t w = 0, rsz = 0, total = 0;
        in[0] = (struct iovec){arg, tsz};
        for (unsigned i = 0; i < n; i++) {
            /* Like the kernel does for a 32-bit client: ArduPilot sign extends its pointers into the 64-bit fields */
            if (compat) {
                t[i].tx_buf = (uint32_t)t[i].tx_buf;
                t[i].rx_buf = (uint32_t)t[i].rx_buf;
            }
            total += t[i].len;
            if (!t[i].len)
                continue;
            if (t[i].tx_buf) {
                in[nin++] = (struct iovec){(void *)(uintptr_t)t[i].tx_buf, t[i].len};
                w += t[i].len;
            }
            if (t[i].rx_buf) {
                out[nout++] = (struct iovec){(void *)(uintptr_t)t[i].rx_buf, t[i].len};
                rsz += t[i].len;
            }
        }
        if (total > SPI_BUFSIZ) {
            fuse_reply_err(req, EMSGSIZE);
        } else if (n > 2) {
            fuse_reply_err(req, EINVAL);
        } else if (in_bufsz != tsz + w || out_bufsz != rsz) {
            retry(req, in, nin, out, nout);
        } else {
            req_init(2, cs, n);
            const uint8_t *tx = (const uint8_t *)in_buf + tsz;
            for (unsigned i = 0; i < n; i++) {
                uint8_t flags = (t[i].tx_buf ? 2 : 0) | (t[i].rx_buf ? 4 : 0);
                req_msg(flags, 0, t[i].len, tx, t[i].tx_buf ? t[i].len : 0);
                if (t[i].tx_buf)
                    tx += t[i].len;
            }
            uint8_t *rx = malloc(rsz + 1);
            if (rx) {
                reply(req, forward(rx, rsz), rx, rsz);
                free(rx);
            } else {
                fuse_reply_err(req, ENOMEM);
            }
        }
        free(t);
        free(in);
        free(out);
        return;
    }
    unsigned nr = _IOC_NR(cmd);
    size_t sz = _IOC_SIZE(cmd);
    uint32_t v = 0;
    if (sz > sizeof v) {
        fuse_reply_err(req, EINVAL);
        return;
    }
    if (_IOC_DIR(cmd) == _IOC_READ) {
        struct iovec out = {arg, sz};
        if (out_bufsz < sz) {
            retry(req, NULL, 0, &out, 1);
            return;
        }
        switch (nr) {
        case 1: v = spi_mode; break;
        case 2: v = spi_lsb; break;
        case 3: v = spi_bits; break;
        case 4: v = spi_speed; break;
        case 5: v = spi_mode; break;
        default: fuse_reply_err(req, ENOTTY); return;
        }
        fuse_reply_ioctl(req, 0, &v, sz);
    } else if (_IOC_DIR(cmd) == _IOC_WRITE) {
        struct iovec in = {arg, sz};
        if (in_bufsz < sz) {
            retry(req, &in, 1, NULL, 0);
            return;
        }
        memcpy(&v, in_buf, sz);
        switch (nr) {
        case 1: case 5:
            if (v > 0xff) { fuse_reply_err(req, EINVAL); return; }
            spi_mode = v; break;
        case 2: spi_lsb = v; break;
        case 3: spi_bits = v ? v : 8; break;
        case 4: spi_speed = v; break;
        default: fuse_reply_err(req, ENOTTY); return;
        }
        fuse_reply_ioctl(req, 0, NULL, 0);
    } else {
        fuse_reply_err(req, ENOTTY);
    }
}

static void vn_ioctl(fuse_req_t req, int cmd, void *arg, struct fuse_file_info *fi, unsigned flags,
                     const void *in_buf, size_t in_bufsz, size_t out_bufsz)
{
    if (is_i2c)
        i2c_ioctl(req, (unsigned)cmd, arg, fi, in_buf, in_bufsz, out_bufsz, !!(flags & FUSE_IOCTL_COMPAT));
    else
        spi_ioctl(req, (unsigned)cmd, arg, in_buf, in_bufsz, out_bufsz, !!(flags & FUSE_IOCTL_COMPAT));
}

static void vn_open(fuse_req_t req, struct fuse_file_info *fi)
{
    fi->fh = (uintptr_t)calloc(1, sizeof(struct fd_state));
    if (!fi->fh)
        fuse_reply_err(req, ENOMEM);
    else
        fuse_reply_open(req, fi);
}

static void vn_release(fuse_req_t req, struct fuse_file_info *fi)
{
    free((void *)fi->fh);
    fuse_reply_err(req, 0);
}

static const struct cuse_lowlevel_ops ops = {.open = vn_open, .release = vn_release, .ioctl = vn_ioctl};

int main(int argc, char **argv)
{
    char name[64];
    int used;
    if (argc >= 3 && !strcmp(argv[1], "i2c")) {
        is_i2c = 1;
        bus = atoi(argv[2]);
        snprintf(name, sizeof name, "DEVNAME=i2c-%d", bus);
        used = 3;
    } else if (argc >= 4 && !strcmp(argv[1], "spi")) {
        bus = atoi(argv[2]);
        cs = atoi(argv[3]);
        snprintf(name, sizeof name, "DEVNAME=spidev%d.%d", bus, cs);
        used = 4;
    } else {
        fprintf(stderr, "usage: %s i2c <bus> | spi <bus> <cs> [-f] [-d]\n", argv[0]);
        return 1;
    }
    const char *dev_info_argv[] = {name};
    struct cuse_info ci = {.dev_info_argc = 1, .dev_info_argv = dev_info_argv, .flags = CUSE_UNRESTRICTED_IOCTL};
    memmove(argv + 1, argv + used, (argc - used) * sizeof *argv);
    return cuse_lowlevel_main(argc - used + 1, argv, &ci, &ops, NULL);
}
