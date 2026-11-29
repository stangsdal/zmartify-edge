import { useEffect, useState } from 'react';
import { Capacitor, CapacitorHttp } from '@capacitor/core';
import {
  IonAlert,
  IonButton,
  IonButtons,
  IonContent,
  IonHeader,
  IonIcon,
  IonInput,
  IonItem,
  IonLabel,
  IonLoading,
  IonModal,
  IonPage,
  IonSearchbar,
  IonSegment,
  IonSegmentButton,
  IonSelect,
  IonSelectOption,
  IonSpinner,
  IonTitle,
  IonToolbar,
} from '@ionic/react';
import {
  addOutline,
  cloudUploadOutline,
  downloadOutline,
  openOutline,
  refreshOutline,
  trashOutline,
} from 'ionicons/icons';
import { useHistory } from 'react-router-dom';
import QRCode from 'qrcode';
import { deviceApi } from '../api/devices';
import {
  FirmwareCatalogRelease,
  loadFirmwareCatalog,
} from '../api/firmwareCatalog';
import { AppHeader } from '../components/AppHeader';
import { PageSubNav, systemsHubNav } from '../components/PageSubNav';
import { formatMacInput, formatPairingCodeInput } from '../utils/factoryLabel';
import { Device, DeviceOtaStatus, FactoryLabelStatus } from '../types/api';
import {
  ControllerStatusFilter,
  filterControllers,
  paginateControllers,
} from '../utils/controllerFleet';

type ControllersPageProps = {
  canManageFleet: boolean;
};

type ControllerView = 'fleet' | 'setup';

type BulkDeployResult = {
  deviceId: string;
  displayName: string;
  ok: boolean;
  message: string;
};

const pageSize = 25;

// Unknown means no state has been reported yet, which is not the same as offline.
function controllerStatusLabel(online: boolean | null | undefined): string {
  if (online === true) return 'Online';
  if (online === false) return 'Offline';
  return 'Unknown';
}

function normalized(value?: string): string {
  return (value || '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

function compatibleReleases(device: Device, releases: FirmwareCatalogRelease[]): FirmwareCatalogRelease[] {
  const identity = normalized([device.device_type, device.device_id, device.display_name].filter(Boolean).join(' '));
  return releases.filter((release) => identity.includes(normalized(release.id)));
}

function ControllerFirmwarePanel({ device, releases }: { device: Device; releases: FirmwareCatalogRelease[] }) {
  const [otaStatus, setOtaStatus] = useState<DeviceOtaStatus | null>(null);
  const [selectedReleaseId, setSelectedReleaseId] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const matches = compatibleReleases(device, releases);
  const deployable = matches.filter((release) => release.otaUrl && release.otaFilename);
  const selectedRelease = deployable.find((release) => `${release.id}:${release.version}` === selectedReleaseId) || deployable[0];

  const refreshStatus = async () => {
    try {
      setError('');
      setOtaStatus(await deviceApi.getFirmwareOtaStatus(device.device_id));
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    }
  };

  useEffect(() => {
    setSelectedReleaseId('');
    setMessage('');
    void refreshStatus();
  }, [device.device_id]);

  const deploy = async () => {
    if (!selectedRelease) return;
    try {
      setBusy(true);
      setError('');
      setMessage(`Staging ${selectedRelease.name} ${selectedRelease.version}...`);
      await deviceApi.stageCatalogFirmware(device.device_id, selectedRelease.id, selectedRelease.version);
      const triggered = await deviceApi.triggerFirmwareOta(device.device_id);
      setMessage(`Version ${selectedRelease.version} staged; controller poll ${triggered.status}.`);
      await refreshStatus();
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
      setMessage('');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="controller-detail__section">
      <div className="controller-detail__section-heading">
        <div>
          <h3>Firmware</h3>
          <p>Release selection is restricted to this controller family.</p>
        </div>
        <button type="button" className="controller-icon-button" onClick={() => { void refreshStatus(); }} title="Refresh OTA status">
          <IonIcon icon={refreshOutline} aria-hidden="true" />
        </button>
      </div>

      {deployable.length ? (
        <IonItem className="controller-field">
          <IonLabel position="stacked">Release</IonLabel>
          <IonSelect interface="popover" value={selectedRelease ? `${selectedRelease.id}:${selectedRelease.version}` : ''} onIonChange={(event) => setSelectedReleaseId(event.detail.value)}>
            {deployable.map((release) => (
              <IonSelectOption key={`${release.id}:${release.version}`} value={`${release.id}:${release.version}`}>{release.name} {release.version}</IonSelectOption>
            ))}
          </IonSelect>
        </IonItem>
      ) : (
        <p className="controller-notice">
          {matches.length
            ? 'This catalog release only contains a USB recovery image. Publish a separate OTA artifact to enable staging.'
            : 'No compatible firmware release is published for this controller type.'}
        </p>
      )}

      {otaStatus ? (
        <dl className="controller-facts">
          <div><dt>Status</dt><dd>{otaStatus.state}</dd></div>
          <div><dt>Controller</dt><dd>{otaStatus.current_version || device.firmware_version || 'Unknown'}</dd></div>
          <div><dt>Staged</dt><dd>{otaStatus.staged_version || 'None'}</dd></div>
          <div><dt>Last seen</dt><dd>{otaStatus.last_seen_at || 'Unknown'}</dd></div>
        </dl>
      ) : null}
      {error ? <p className="controller-message controller-message--error">{error}</p> : null}
      {message ? <p className="controller-message controller-message--success">{message}</p> : null}
      <IonButton size="small" onClick={() => { void deploy(); }} disabled={!selectedRelease || busy}>
        <IonIcon slot="start" icon={cloudUploadOutline} />
        {busy ? 'Deploying...' : 'Stage and deploy'}
      </IonButton>
    </section>
  );
}

export function ControllersPage({ canManageFleet }: ControllersPageProps) {
  const history = useHistory();
  const [view, setView] = useState<ControllerView>(canManageFleet ? 'fleet' : 'setup');
  const [devices, setDevices] = useState<Device[]>([]);
  const [releases, setReleases] = useState<FirmwareCatalogRelease[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [selectedDeviceIds, setSelectedDeviceIds] = useState<string[]>([]);
  const [bulkReleaseId, setBulkReleaseId] = useState('');
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResults, setBulkResults] = useState<BulkDeployResult[]>([]);
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<ControllerStatusFilter>('all');
  const [typeFilter, setTypeFilter] = useState('all');
  const [siteFilter, setSiteFilter] = useState('all');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(canManageFleet);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [factoryLabel, setFactoryLabel] = useState<{ deviceId: string; dataUrl: string; pairingCode: string } | null>(null);
  const [labelStatus, setLabelStatus] = useState<FactoryLabelStatus | null>(null);
  const [showRegister, setShowRegister] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Device | null>(null);
  const [showLanReset, setShowLanReset] = useState(false);
  const [lanIp, setLanIp] = useState('');
  const [lanCode, setLanCode] = useState('');
  const [newDeviceId, setNewDeviceId] = useState('');
  const [newDisplayName, setNewDisplayName] = useState('');
  const [newMac, setNewMac] = useState('');

  const fetchDevices = async () => {
    if (!canManageFleet) return;
    try {
      setLoading(true);
      setError('');
      setDevices(await deviceApi.list());
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { void fetchDevices(); }, [canManageFleet]);
  useEffect(() => {
    if (!canManageFleet || !selectedDeviceId) {
      setLabelStatus(null);
      return;
    }
    let cancelled = false;
    deviceApi.getFactoryLabelStatus(selectedDeviceId)
      .then((status) => { if (!cancelled) setLabelStatus(status); })
      .catch(() => { if (!cancelled) setLabelStatus(null); });
    return () => { cancelled = true; };
  }, [canManageFleet, selectedDeviceId]);
  useEffect(() => {
    loadFirmwareCatalog()
      .then(setReleases)
      .catch((errorValue) => setError(errorValue instanceof Error ? errorValue.message : String(errorValue)))
      .finally(() => setCatalogLoading(false));
  }, []);

  const types = Array.from(new Set(devices.map((device) => device.device_type || 'unknown'))).sort();
  const sites = Array.from(new Set(devices.map((device) => String(device.site_id ?? 'unassigned')))).sort();
  const filtered = filterControllers(devices, { query, status: statusFilter, type: typeFilter, site: siteFilter });
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const visibleDevices = paginateControllers(filtered, currentPage, pageSize);
  const selectedDevice = devices.find((device) => device.device_id === selectedDeviceId) || null;
  const selectedDevices = devices.filter((device) => selectedDeviceIds.includes(device.device_id));
  const bulkDeployable = releases.filter((release) => (
    release.otaUrl
    && release.otaFilename
    && selectedDevices.every((device) => compatibleReleases(device, [release]).length > 0)
  ));
  const selectedBulkRelease = bulkDeployable.find((release) => `${release.id}:${release.version}` === bulkReleaseId)
    || bulkDeployable[0];
  const allVisibleSelected = visibleDevices.length > 0
    && visibleDevices.every((device) => selectedDeviceIds.includes(device.device_id));
  const onlineCount = devices.filter((device) => device.online === true).length;
  const offlineCount = devices.filter((device) => device.online === false).length;
  const latestUsbReleases = releases.filter((release) => release.version === release.latest);

  const resetPage = () => setPage(1);

  const toggleSelectedDevice = (deviceId: string) => {
    setSelectedDeviceIds((current) => current.includes(deviceId)
      ? current.filter((id) => id !== deviceId)
      : [...current, deviceId]);
    setBulkReleaseId('');
    setBulkResults([]);
  };

  const toggleVisibleDevices = () => {
    const visibleIds = visibleDevices.map((device) => device.device_id);
    setSelectedDeviceIds((current) => allVisibleSelected
      ? current.filter((id) => !visibleIds.includes(id))
      : Array.from(new Set([...current, ...visibleIds])));
    setBulkReleaseId('');
    setBulkResults([]);
  };

  const deploySelected = async () => {
    if (!selectedBulkRelease || !selectedDevices.length) return;
    setBulkBusy(true);
    setBulkResults([]);
    const results = await Promise.all(selectedDevices.map(async (device): Promise<BulkDeployResult> => {
      try {
        await deviceApi.stageCatalogFirmware(device.device_id, selectedBulkRelease.id, selectedBulkRelease.version);
        const triggered = await deviceApi.triggerFirmwareOta(device.device_id);
        return {
          deviceId: device.device_id,
          displayName: device.display_name,
          ok: true,
          message: `Controller poll ${triggered.status}`,
        };
      } catch (errorValue) {
        return {
          deviceId: device.device_id,
          displayName: device.display_name,
          ok: false,
          message: errorValue instanceof Error ? errorValue.message : String(errorValue),
        };
      }
    }));
    setBulkResults(results);
    setBulkBusy(false);
  };

  const showFactoryLabel = async (deviceId: string) => {
    try {
      setBusy(true);
      setError('');
      const label = await deviceApi.getFactoryLabel(deviceId);
      const dataUrl = await QRCode.toDataURL(label.qr_url, { width: 240, margin: 1 });
      setFactoryLabel({ deviceId, dataUrl, pairingCode: label.pairing_code });
    } catch (errorValue) {
      setFactoryLabel(null);
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    } finally {
      setBusy(false);
    }
  };

  const downloadFactoryLabels = async () => {
    try {
      setBusy(true);
      setError('');
      const csvContent = await deviceApi.exportFactoryLabels();
      const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'zmartify-device-labels.csv';
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    } finally {
      setBusy(false);
    }
  };

  const registerDevice = async () => {
    if (!newDeviceId.trim() || !newDisplayName.trim()) {
      setError('Controller ID and display name are required.');
      return;
    }
    try {
      setBusy(true);
      await deviceApi.create(newDeviceId.trim(), newDisplayName.trim(), newMac.trim() || undefined);
      setNewDeviceId('');
      setNewDisplayName('');
      setNewMac('');
      setShowRegister(false);
      await fetchDevices();
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    } finally {
      setBusy(false);
    }
  };

  const resetControllerOnLan = async (ipAddress: string, factoryCode: string) => {
    const ip = ipAddress.trim();
    if (!/^(\d{1,3}\.){3}\d{1,3}$/.test(ip)) {
      setError('Enter the controller IP address, e.g. 192.168.1.32.');
      return;
    }
    try {
      setBusy(true);
      setError('');
      const response = await CapacitorHttp.request({
        url: `http://${ip}/onboarding/reset`,
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        data: { factory_code: factoryCode.trim() },
        connectTimeout: 10000,
        readTimeout: 10000,
      });
      if (response.status === 403) {
        throw new Error('The controller rejected the factory code. Check the code on the label.');
      }
      if (response.status !== 200) {
        throw new Error(`Reset failed (HTTP ${response.status}).`);
      }
      setNotice('Controller is resetting. It restarts and opens Bluetooth setup for about 10 minutes.');
      setError('');
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    } finally {
      setBusy(false);
    }
  };

  const deleteDevice = async () => {
    if (!deleteTarget) return;
    try {
      setBusy(true);
      await deviceApi.delete(deleteTarget.device_id);
      if (selectedDeviceId === deleteTarget.device_id) setSelectedDeviceId('');
      setDeleteTarget(null);
      await fetchDevices();
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : String(errorValue));
    } finally {
      setBusy(false);
    }
  };

  return (
    <IonPage>
      <AppHeader title="Controllers" subtitle="Onboarding, fleet operations and firmware releases" />
      <IonContent className="ion-padding">
        {canManageFleet ? <PageSubNav items={systemsHubNav} /> : null}
        <IonLoading isOpen={busy} message="Processing..." />
        <IonModal isOpen={showLanReset} onDidDismiss={() => setShowLanReset(false)}>
          <IonHeader>
            <IonToolbar>
              <IonTitle>Reset controller on LAN</IonTitle>
              <IonButtons slot="end"><IonButton onClick={() => setShowLanReset(false)}>Close</IonButton></IonButtons>
            </IonToolbar>
          </IonHeader>
          <IonContent className="ion-padding">
            <p className="controller-muted">Clears Wi-Fi and onboarding so the controller opens Bluetooth setup. Enter the controller IP and the factory code from its label.</p>
            <IonItem>
              <IonLabel position="stacked">IP address</IonLabel>
              <IonInput value={lanIp} placeholder="192.168.1.32" onIonInput={(event) => setLanIp(event.detail.value || '')} />
            </IonItem>
            <IonItem>
              <IonLabel position="stacked">Factory code</IonLabel>
              <IonInput value={lanCode} placeholder="XXXX-XXXX-XXXX-XXXX" onIonInput={(event) => setLanCode(formatPairingCodeInput(event.detail.value || ''))} />
            </IonItem>
            <IonButton expand="block" color="danger" className="ion-margin-top" onClick={() => { setShowLanReset(false); void resetControllerOnLan(lanIp, lanCode); }}>
              Reset controller
            </IonButton>
          </IonContent>
        </IonModal>
        <IonAlert
          isOpen={deleteTarget !== null}
          onDidDismiss={() => setDeleteTarget(null)}
          header="Delete controller"
          message={`Delete ${deleteTarget?.display_name || deleteTarget?.device_id || 'this controller'} from the registry?`}
          buttons={[
            { text: 'Cancel', role: 'cancel' },
            { text: 'Delete', role: 'destructive', handler: () => { void deleteDevice(); } },
          ]}
        />

        <div className="controllers-workspace">
          <IonSegment value={view} onIonChange={(event) => setView(event.detail.value as ControllerView)}>
            {canManageFleet ? <IonSegmentButton value="fleet"><IonLabel>Fleet</IonLabel></IonSegmentButton> : null}
            <IonSegmentButton value="setup"><IonLabel>Add controller</IonLabel></IonSegmentButton>
          </IonSegment>

          {view === 'fleet' && canManageFleet ? (
            <>
              <section className="controller-summary">
                <div><span>Controllers</span><strong>{devices.length}</strong></div>
                <div><span>Online</span><strong>{onlineCount}</strong></div>
                <div><span>Offline</span><strong>{offlineCount}</strong></div>
                <div><span>Filtered</span><strong>{filtered.length}</strong></div>
              </section>

              <section className="controller-toolbar" aria-label="Controller filters">
                <IonSearchbar
                  value={query}
                  debounce={200}
                  placeholder="Search ID, name, MAC or firmware"
                  onIonInput={(event) => { setQuery(event.detail.value || ''); resetPage(); }}
                />
                <label>Status<select value={statusFilter} onChange={(event) => { setStatusFilter(event.target.value as ControllerStatusFilter); resetPage(); }}>
                  <option value="all">All</option><option value="online">Online</option><option value="offline">Offline</option>
                </select></label>
                <label>Type<select value={typeFilter} onChange={(event) => { setTypeFilter(event.target.value); resetPage(); }}>
                  <option value="all">All</option>{types.map((type) => <option key={type} value={type}>{type}</option>)}
                </select></label>
                <label>Site<select value={siteFilter} onChange={(event) => { setSiteFilter(event.target.value); resetPage(); }}>
                  <option value="all">All</option>{sites.map((site) => <option key={site} value={site}>{site === 'unassigned' ? 'Unassigned' : site}</option>)}
                </select></label>
                <button type="button" className="controller-icon-button" onClick={() => { void fetchDevices(); }} title="Refresh controllers">
                  <IonIcon icon={refreshOutline} aria-hidden="true" />
                </button>
                <button type="button" className="controller-icon-button" onClick={() => { void downloadFactoryLabels(); }} title="Download labels for never-connected controllers">
                  <IonIcon icon={downloadOutline} aria-hidden="true" />
                </button>
              </section>

              {error ? <p className="controller-message controller-message--error">{error}</p> : null}
              {selectedDevices.length ? (
                <section className="controller-bulk-bar" aria-label="Bulk firmware update">
                  <div>
                    <strong>{selectedDevices.length} selected</strong>
                    <span>Stage and deploy one compatible release to all selected controllers.</span>
                  </div>
                  {bulkDeployable.length ? (
                    <label>Release<select value={selectedBulkRelease ? `${selectedBulkRelease.id}:${selectedBulkRelease.version}` : ''} onChange={(event) => { setBulkReleaseId(event.target.value); setBulkResults([]); }}>
                      {bulkDeployable.map((release) => <option key={`${release.id}:${release.version}`} value={`${release.id}:${release.version}`}>{release.name} {release.version}</option>)}
                    </select></label>
                  ) : <p className="controller-message controller-message--error">No common OTA release matches every selected controller.</p>}
                  <IonButton size="small" disabled={!selectedBulkRelease || bulkBusy} onClick={() => { void deploySelected(); }}>
                    <IonIcon slot="start" icon={cloudUploadOutline} />
                    {bulkBusy ? 'Deploying...' : `Update ${selectedDevices.length}`}
                  </IonButton>
                  <button type="button" className="controller-bulk-clear" onClick={() => { setSelectedDeviceIds([]); setBulkResults([]); }}>Clear</button>
                  {bulkResults.length ? (
                    <ul className="controller-bulk-results">
                      {bulkResults.map((result) => <li key={result.deviceId} className={result.ok ? 'is-success' : 'is-error'}><strong>{result.displayName}</strong>: {result.message}</li>)}
                    </ul>
                  ) : null}
                </section>
              ) : null}
              <div className={`controller-fleet-layout${selectedDevice ? ' has-detail' : ''}`}>
                <section className="controller-list-panel">
                  {loading ? <div className="controller-loading"><IonSpinner name="crescent" /> Loading controllers...</div> : null}
                  {!loading && !visibleDevices.length ? <p className="controller-empty">No controllers match these filters.</p> : null}
                  {!loading && visibleDevices.length ? (
                    <div className="controller-table-wrap">
                      <table className="controller-table">
                        <thead><tr><th className="controller-select-cell"><input type="checkbox" checked={allVisibleSelected} onChange={toggleVisibleDevices} aria-label="Select all controllers on this page" /></th><th>Controller</th><th>Status</th><th>Type</th><th>Site</th><th>Firmware</th></tr></thead>
                        <tbody>{visibleDevices.map((device) => (
                          <tr key={device.device_id} className={selectedDeviceId === device.device_id ? 'is-selected' : ''} onClick={() => setSelectedDeviceId(device.device_id)}>
                            <td className="controller-select-cell"><input type="checkbox" checked={selectedDeviceIds.includes(device.device_id)} onClick={(event) => event.stopPropagation()} onChange={() => toggleSelectedDevice(device.device_id)} aria-label={`Select ${device.display_name}`} /></td>
                            <td><strong>{device.display_name}</strong><span>{device.device_id}</span></td>
                            <td><span className={`controller-status ${device.online ? 'is-online' : 'is-offline'}`}>{controllerStatusLabel(device.online)}</span></td>
                            <td>{device.device_type || 'Unknown'}</td>
                            <td>{device.site_id == null ? 'Unassigned' : (
                              <span className="controller-site" tabIndex={0}>
                                {device.site_id}
                                <span className="controller-site__tooltip" role="tooltip">
                                  <span><strong>Site</strong>{device.site_name || 'Unknown'}</span>
                                  <span><strong>Domain</strong>{device.domain_name || 'Unknown'}</span>
                                  <span><strong>User</strong>{device.site_users?.length ? device.site_users.join(', ') : 'None assigned'}</span>
                                </span>
                              </span>
                            )}</td>
                            <td>{device.firmware_version || 'Unknown'}</td>
                          </tr>
                        ))}</tbody>
                      </table>
                    </div>
                  ) : null}
                  <footer className="controller-pagination">
                    <span>{filtered.length ? `${(currentPage - 1) * pageSize + 1}-${Math.min(currentPage * pageSize, filtered.length)} of ${filtered.length}` : '0 controllers'}</span>
                    <div>
                      <IonButton fill="clear" size="small" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)}>Previous</IonButton>
                      <span>{currentPage} / {pageCount}</span>
                      <IonButton fill="clear" size="small" disabled={currentPage >= pageCount} onClick={() => setPage(currentPage + 1)}>Next</IonButton>
                    </div>
                  </footer>
                </section>

                {selectedDevice ? (
                  <aside className="controller-detail">
                    <div className="controller-detail__heading">
                      <div><p className="controller-eyebrow">{selectedDevice.device_id}</p><h2>{selectedDevice.display_name}</h2></div>
                      <button type="button" className="controller-detail__close" onClick={() => setSelectedDeviceId('')} aria-label="Close controller details">×</button>
                    </div>
                    <dl className="controller-facts">
                      <div><dt>Status</dt><dd>{controllerStatusLabel(selectedDevice.online)}</dd></div>
                      <div><dt>MQTT</dt><dd>{selectedDevice.mqtt_connected ? 'Connected' : 'Disconnected'}</dd></div>
                      <div><dt>MAC</dt><dd>{selectedDevice.mac || 'Unknown'}</dd></div>
                      <div><dt>Site</dt><dd>{selectedDevice.site_id ?? 'Unassigned'}</dd></div>
                      {canManageFleet && labelStatus?.device_id === selectedDevice.device_id ? (
                        <div>
                          <dt>Label</dt>
                          <dd>{labelStatus.installed && labelStatus.installed_at ? `Skrevet ${new Date(labelStatus.installed_at).toLocaleString('da-DK')}` : 'Ikke skrevet'}</dd>
                        </div>
                      ) : null}
                    </dl>
                    <div className="controller-actions">
                      <IonButton size="small" fill="outline" onClick={() => history.push(`/app/devices/${encodeURIComponent(selectedDevice.device_id)}/history`)}>History</IonButton>
                      {canManageFleet && (
                        <IonButton size="small" fill="outline" disabled={busy} onClick={() => void showFactoryLabel(selectedDevice.device_id)}>Vis QR-kode</IonButton>
                      )}
                      {canManageFleet && (
                        <IonButton size="small" fill="outline" onClick={() => history.push(`/app/devices/${encodeURIComponent(selectedDevice.device_id)}/usb-install`)}>USB-installation</IonButton>
                      )}
                      <IonButton size="small" fill="outline" color="danger" onClick={() => setDeleteTarget(selectedDevice)}>
                        <IonIcon slot="start" icon={trashOutline} /> Delete
                      </IonButton>
                    </div>
                    {canManageFleet && factoryLabel?.deviceId === selectedDevice.device_id ? (
                      <div className="controller-label-qr">
                        <img src={factoryLabel.dataUrl} alt={`QR-kode for ${selectedDevice.device_id}`} width={240} height={240} />
                        <p>Label-kode: <strong>{factoryLabel.pairingCode}</strong></p>
                      </div>
                    ) : null}
                    <ControllerFirmwarePanel device={selectedDevice} releases={releases} />
                  </aside>
                ) : null}
              </div>
            </>
          ) : null}

          {view === 'setup' ? (
            <>
              {notice ? <p className="controller-message controller-message--success">{notice}</p> : null}
            <div className="controller-setup-grid">
              <section className="controller-setup-primary">
                <p className="controller-eyebrow">Network onboarding</p>
                <h2>Connect a controller</h2>
                <p className="controller-muted">Discover a controller on the local network, claim it and assign it to a site.</p>
                <IonButton onClick={() => history.push('/app/onboarding/discover')}>
                  <IonIcon slot="start" icon={addOutline} /> Start onboarding
                </IonButton>
              </section>
              <section className="controller-setup-secondary">
                <p className="controller-eyebrow">USB recovery</p>
                <h2>Install or recover firmware</h2>
                <p className="controller-muted">Choose the exact controller family. USB installation may reset network and onboarding settings.</p>
                {catalogLoading ? <IonSpinner name="crescent" /> : latestUsbReleases.map((release) => (
                  <IonButton key={release.id} href={release.installerUrl} target="_blank" fill="outline">
                    <IonIcon slot="start" icon={openOutline} /> {release.name} {release.version}
                  </IonButton>
                ))}
              </section>
              {Capacitor.isNativePlatform() ? (
                <section className="controller-setup-secondary">
                  <p className="controller-eyebrow">LAN recovery</p>
                  <h2>Reset controller for a new Wi-Fi or house</h2>
                  <p className="controller-muted">Requires the controller on the same network. Clears Wi-Fi and onboarding, then the controller accepts Bluetooth setup.</p>
                  <IonButton fill="outline" color="danger" onClick={() => setShowLanReset(true)}>Reset controller</IonButton>
                </section>
              ) : null}
              {canManageFleet ? (
                <section className="controller-register">
                  <div className="controller-detail__section-heading">
                    <div><p className="controller-eyebrow">Registry</p><h2>Manual registration</h2></div>
                    <IonButton fill="clear" size="small" onClick={() => setShowRegister(!showRegister)}>{showRegister ? 'Cancel' : 'Open form'}</IonButton>
                  </div>
                  {showRegister ? (
                    <div className="controller-register__fields">
                      <IonItem><IonLabel position="stacked">Controller ID</IonLabel><IonInput value={newDeviceId} onIonInput={(event) => setNewDeviceId(event.detail.value || '')} /></IonItem>
                      <IonItem><IonLabel position="stacked">Display name</IonLabel><IonInput value={newDisplayName} onIonInput={(event) => setNewDisplayName(event.detail.value || '')} /></IonItem>
                      <IonItem><IonLabel position="stacked">MAC address</IonLabel><IonInput value={newMac} placeholder="28:84:85:55:05:E8" onIonInput={(event) => setNewMac(formatMacInput(event.detail.value || ''))} /></IonItem>
                      <IonButton onClick={() => { void registerDevice(); }}>Register controller</IonButton>
                    </div>
                  ) : null}
                </section>
              ) : null}
            </div>
            </>
          ) : null}
        </div>
      </IonContent>
    </IonPage>
  );
}