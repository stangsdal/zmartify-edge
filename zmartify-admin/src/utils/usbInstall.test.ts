import { describe, expect, it } from 'vitest';
import { latestRecoveryRelease, macAddressesMatch, resetDeviceToRun, sha256Hex } from './usbInstall';

function fakeTransport(pid: number) {
  const rts: boolean[] = [];
  const dtr: boolean[] = [];
  return {
    rts,
    dtr,
    transport: {
      getPid: () => pid,
      setRTS: async (state: boolean) => { rts.push(state); },
      setDTR: async (state: boolean) => { dtr.push(state); },
    } as never,
  };
}

describe('resetDeviceToRun', () => {
  it('pulses EN and releases GPIO0 so the ESP32-S3 USB-JTAG chip boots the app', async () => {
    const { rts, dtr, transport } = fakeTransport(0x1001);
    const calls: string[] = [];
    await resetDeviceToRun(transport, { after: async (mode) => { calls.push(mode); } });
    expect(rts).toContain(true);
    expect(rts[rts.length - 1]).toBe(false);
    expect(dtr[dtr.length - 1]).toBe(false);
    expect(calls).toEqual([]);
  });

  it('uses the standard hard reset for other USB-serial bridges', async () => {
    const { transport } = fakeTransport(0x10c4);
    const calls: string[] = [];
    await resetDeviceToRun(transport, { after: async (mode) => { calls.push(mode); } });
    expect(calls).toEqual(['hard_reset']);
  });
});

describe('usbInstall helpers', () => {
  it('matches MAC addresses regardless of separators and case', () => {
    expect(macAddressesMatch('28:84:85:55:05:E8', '2884855505e8')).toBe(true);
    expect(macAddressesMatch('28:84:85:55:05:E8', '28:84:85:55:05:E9')).toBe(false);
  });

  it('rejects an empty or incomplete MAC address', () => {
    expect(macAddressesMatch('', '')).toBe(false);
    expect(macAddressesMatch('28:84', '28:84')).toBe(false);
  });

  it('selects the first release that publishes a recovery image', () => {
    const release = latestRecoveryRelease([
      { version: '0.3.58', recovery: { path: '', sha256: '' } },
      { version: '0.3.57', recovery: { path: 'recovery-0.3.57.bin', sha256: 'abc' } },
    ]);
    expect(release.version).toBe('0.3.57');
  });

  it('throws when no release has a recovery image', () => {
    expect(() => latestRecoveryRelease([])).toThrow();
  });

  it('computes SHA-256 over the binary string bytes', async () => {
    expect(await sha256Hex('abc')).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  });
});
