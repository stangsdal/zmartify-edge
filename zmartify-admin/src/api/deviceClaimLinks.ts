import { apiClient } from './client';

export type SiteDeviceQuota = {
  site_id: number;
  max_devices: number;
  device_count: number;
  reserved_slots: number;
  available_slots: number;
};

export type DeviceClaimLink = {
  uuid: string;
  site_id: number;
  recipient_email: string;
  max_devices: number;
  claimed_devices: number;
  expires_at: string;
};

export type DeviceClaimLinkRedeemRequest = {
  token: string;
  base_url: string;
  claim_token: string;
  display_name?: string;
};

export const deviceClaimLinksApi = {
  quota: (siteId: number): Promise<SiteDeviceQuota> =>
    apiClient.get(`/api/v2/sites/${siteId}/device-quota`),

  setQuota: (siteId: number, maxDevices: number): Promise<SiteDeviceQuota> =>
    apiClient.put(`/api/v2/sites/${siteId}/device-quota`, { max_devices: maxDevices }),

  createLink: (siteId: number, recipientEmail: string, maxDevices: number): Promise<DeviceClaimLink> =>
    apiClient.post(`/api/v2/sites/${siteId}/device-claim-links`, {
      recipient_email: recipientEmail,
      max_devices: maxDevices,
    }),

  redeem: (payload: DeviceClaimLinkRedeemRequest): Promise<{ device: { device_id: string } }> =>
    apiClient.post('/api/v2/device-claim-links/redeem', payload),
};
