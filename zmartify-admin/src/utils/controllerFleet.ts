import { Device } from '../types/api';

export type ControllerStatusFilter = 'all' | 'online' | 'offline';

// Lamp colours: green = all good, orange = MQTT but no AHC9000 data, yellow = no MQTT,
// red = onboarded to a site but not online, white = registered with label and ready for site onboarding.
export type ControllerStatusTone = 'green' | 'orange' | 'yellow' | 'red' | 'white' | 'unknown';

export function controllerStatusTone(
  device: Pick<Device, 'online' | 'mqtt_connected' | 'ahc_data' | 'site_id' | 'factory_label_installed'>,
): ControllerStatusTone {
  if (device.site_id == null) {
    return device.factory_label_installed ? 'white' : 'unknown';
  }
  if (device.online !== true) return 'red';
  if (device.mqtt_connected !== true) return 'yellow';
  if (device.ahc_data !== true) return 'orange';
  return 'green';
}

export type ControllerFleetFilters = {
  query: string;
  status: ControllerStatusFilter;
  type: string;
  site: string;
};

export function filterControllers(devices: Device[], filters: ControllerFleetFilters): Device[] {
  const query = filters.query.trim().toLowerCase();
  return devices.filter((device) => {
    const searchable = [device.device_id, device.display_name, device.mac, device.firmware_version, device.device_type]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    const matchesQuery = !query || searchable.includes(query);
    const matchesStatus = filters.status === 'all'
      || (filters.status === 'online' ? device.online === true : device.online !== true);
    const matchesType = filters.type === 'all' || (device.device_type || 'unknown') === filters.type;
    const matchesSite = filters.site === 'all' || String(device.site_id ?? 'unassigned') === filters.site;
    return matchesQuery && matchesStatus && matchesType && matchesSite;
  });
}

export function paginateControllers(devices: Device[], page: number, pageSize: number): Device[] {
  const safePage = Math.max(1, page);
  return devices.slice((safePage - 1) * pageSize, safePage * pageSize);
}