import { describe, expect, it } from 'vitest';
import { bleNameForDeviceId, inferControllerProductType, parseControllerIdentity, parseFactoryLabel } from '../utils/factoryLabel';
import { activeClaimToken } from '../utils/onboardingFlow';

describe('onboarding claim code reuse', () => {
  const now = Date.parse('2026-11-28T17:00:00Z');

  it('reuses a staged code until it expires', () => {
    const flow = { baseUrl: '', claimToken: '755693', expiresAt: '2026-11-28T17:10:00Z' };
    expect(activeClaimToken(flow, now)).toBe('755693');
    expect(activeClaimToken(flow, Date.parse('2026-11-28T17:10:00Z'))).toBeUndefined();
  });

  it('does not reuse a code without a staged expiry', () => {
    expect(activeClaimToken({ baseUrl: '', claimToken: '755693' }, now)).toBeUndefined();
  });
});

describe('factory onboarding label', () => {
  it('parses a valid factory QR URL', () => {
    expect(parseFactoryLabel(
      'https://app.zmartify.dk/app/onboarding/ble?device_id=zmartify-hvac-ahc9000-aabbccddeeff&pairing_code=F5G6-7RJD-Q6RM-6BCF',
    )).toEqual({
      deviceId: 'zmartify-hvac-ahc9000-aabbccddeeff',
      pairingCode: 'F5G6-7RJD-Q6RM-6BCF',
    });
  });

  it('rejects malformed pairing credentials', () => {
    expect(parseFactoryLabel(
      'https://app.zmartify.dk/app/onboarding/ble?device_id=zmartify-hvac-ahc9000-aabbccddeeff&pairing_code=123456',
    )).toBeNull();
  });

  it('normalizes a controller MAC address', () => {
    expect(parseControllerIdentity('AA:BB:CC:DD:EE:FF')).toEqual({
      deviceId: 'zmartify-hvac-ahc9000-aabbccddeeff',
      mac: 'AA:BB:CC:DD:EE:FF',
    });
  });

  it('preserves the controller family in a full device ID', () => {
    expect(parseControllerIdentity('zmartify-hvac-nilan-aabbccddeeff')).toEqual({
      deviceId: 'zmartify-hvac-nilan-aabbccddeeff',
      mac: 'AA:BB:CC:DD:EE:FF',
    });
  });

  it('accepts a stable irrigation controller ID without inventing a MAC', () => {
    expect(parseControllerIdentity('zmartify-irrigation-01')).toEqual({
      deviceId: 'zmartify-irrigation-01',
      mac: '',
    });
    expect(inferControllerProductType('zmartify-irrigation-01')).toBe('irrigation');
  });

  it('derives the BLE name from the last three MAC bytes for NILAN and AHC9000 IDs', () => {
    expect(bleNameForDeviceId('zmartify-hvac-nilan-aabbcc')).toBe('ZMART_AABBCC');
    expect(bleNameForDeviceId('zmartify-hvac-ahc9000-aabbccddeeff')).toBe('ZMART_DDEEFF');
    expect(bleNameForDeviceId('zmartify-irrigation-01')).toBeNull();
  });
});