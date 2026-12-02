const ETHERNET_INTERFACE = /^(eth|end|eno|ens|enp|enx)/

export function ethernetInterfaceName(names: readonly string[]): string {
  const ethernet = names.filter((name) => ETHERNET_INTERFACE.test(name))
  for (const preferred of ['eth0', 'end0']) {
    if (ethernet.includes(preferred)) {
      return preferred
    }
  }
  return ethernet[0] ?? 'eth0'
}

export function formatBandwidth(bytesPerSecond: number): string {
  const mbps = (8 * bytesPerSecond / 1024 / 1024)
  const decimal_places = mbps < 10 ? 2 : mbps < 100 ? 1 : 0
  return `${mbps.toFixed(decimal_places)}Mbps`
}
