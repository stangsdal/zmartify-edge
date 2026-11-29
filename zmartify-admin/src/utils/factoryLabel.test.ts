import { describe, expect, it } from 'vitest';
import { formatMacInput, formatPairingCodeInput } from './factoryLabel';

describe('formatPairingCodeInput', () => {
  it('groups typed characters into XXXX-XXXX-XXXX-XXXX while typing', () => {
    expect(formatPairingCodeInput('abcd')).toBe('ABCD');
    expect(formatPairingCodeInput('abcde')).toBe('ABCD-E');
    expect(formatPairingCodeInput('ABCD2345EFGH6723')).toBe('ABCD-2345-EFGH-6723');
  });

  it('drops characters outside the base32 alphabet and caps the length', () => {
    expect(formatPairingCodeInput('ab-cd 01 89 zz99xx')).toBe('ABCD-ZZXX');
    expect(formatPairingCodeInput('ABCD2345EFGH6723JKLM')).toBe('ABCD-2345-EFGH-6723');
  });
});

describe('formatMacInput', () => {
  it('inserts a colon between each pair of hex digits', () => {
    expect(formatMacInput('28848555 05e8')).toBe('28:84:85:55:05:E8');
    expect(formatMacInput('2884')).toBe('28:84');
  });

  it('ignores non-hex characters and caps at six octets', () => {
    expect(formatMacInput('28:84:85:55:05:e8:ff')).toBe('28:84:85:55:05:E8');
    expect(formatMacInput('zz')).toBe('');
  });
});
