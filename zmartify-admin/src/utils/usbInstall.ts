export interface FirmwareReleaseEntry {
  version: string;
  recovery: { path: string; sha256: string };
}

export function normalizeMacAddress(mac: string): string {
  return (mac || '').toLowerCase().replace(/[^0-9a-f]/g, '');
}

export function macAddressesMatch(left: string, right: string): boolean {
  const normalizedLeft = normalizeMacAddress(left);
  return normalizedLeft.length === 12 && normalizedLeft === normalizeMacAddress(right);
}

export function base64ToBinaryString(base64: string): string {
  return atob(base64);
}

export function arrayBufferToBinaryString(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return binary;
}

export type FirmwareFamily = 'ahc9000' | 'nilan';

export function firmwareFamilyFromDeviceId(deviceId: string): FirmwareFamily {
  return deviceId.toLowerCase().includes('nilan') ? 'nilan' : 'ahc9000';
}

export function latestRecoveryRelease(releases: FirmwareReleaseEntry[]): FirmwareReleaseEntry {
  const release = releases.find((entry) => entry.recovery?.path);
  if (!release) {
    throw new Error('Ingen recovery-firmware er publiceret.');
  }
  return release;
}

export async function sha256Hex(binary: string): Promise<string> {
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
}
