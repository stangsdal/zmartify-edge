import { useEffect, useState } from 'react';
import { IonContent, IonPage } from '@ionic/react';
import { AppHeader } from '../components/AppHeader';
import { PageSubNav, systemsHubNav } from '../components/PageSubNav';
import { mobileApi, MobileSiteSummary } from '../api/mobile';
import { systemApi } from '../api/system';
import { deviceApi } from '../api/devices';
import { Device } from '../types/api';
import { controllerStatusTone } from '../utils/controllerFleet';
import { parseApiError } from '../utils/apiError';

type FleetBucket = 'running' | 'degraded' | 'failed' | 'ready';

const bucketLabels: Record<FleetBucket, string> = {
  running: 'Running',
  degraded: 'Degraded',
  failed: 'Failed',
  ready: 'Ready for onboarding',
};

const bucketClasses: Record<FleetBucket, string> = {
  running: 'bg-emerald-50 text-emerald-800',
  degraded: 'bg-amber-50 text-amber-800',
  failed: 'bg-rose-50 text-rose-800',
  ready: 'bg-slate-100 text-slate-700',
};

function fleetBucket(device: Device): FleetBucket | null {
  switch (controllerStatusTone(device)) {
    case 'green': return 'running';
    case 'orange':
    case 'yellow': return 'degraded';
    case 'red': return 'failed';
    case 'white': return 'ready';
    default: return null;
  }
}

function siteKey(domainName?: string | null, siteName?: string | null): string {
  return `${domainName ?? ''}/${siteName ?? ''}`;
}

function siteOverall(counts: Record<FleetBucket, number>): FleetBucket | null {
  if (counts.failed > 0) return 'failed';
  if (counts.degraded > 0) return 'degraded';
  if (counts.running > 0) return 'running';
  return null;
}

interface RegistryStatus {
  phase?: string;
  status?: string;
}

interface AclStatus {
  acl_file?: {
    exists?: boolean;
    size_bytes?: number;
    sha256?: string | null;
  };
  generation_logs?: Array<{
    id: number;
    success: boolean;
    message: string;
    generated_at: string;
  }>;
}

export function SystemsPage() {
  const [sites, setSites] = useState<MobileSiteSummary[]>([]);
  const [devices, setDevices] = useState<Device[]>([]);
  const [health, setHealth] = useState<any>(null);
  const [registry, setRegistry] = useState<RegistryStatus | null>(null);
  const [acl, setAcl] = useState<AclStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const load = async () => {
      try {
        setLoading(true);
        const [sitesData, devicesData, healthData, registryData, aclData] = await Promise.all([
          mobileApi.listSites(),
          deviceApi.list(),
          systemApi.getStatus(),
          systemApi.getRegistryStatus(),
          systemApi.getAclStatus(),
        ]);
        setSites(sitesData.sites || []);
        setDevices((devicesData || []) as Device[]);
        setHealth(healthData || null);
        setRegistry((registryData || null) as RegistryStatus | null);
        setAcl((aclData || null) as AclStatus | null);
        setError('');
      } catch (e) {
        setError(parseApiError(e));
      } finally {
        setLoading(false);
      }
    };

    load().catch(console.error);
  }, []);

  const fleetTotals: Record<FleetBucket, number> = { running: 0, degraded: 0, failed: 0, ready: 0 };
  const siteCounts = new Map<string, Record<FleetBucket, number>>();
  for (const device of devices) {
    const bucket = fleetBucket(device);
    if (!bucket) continue;
    fleetTotals[bucket] += 1;
    if (device.site_id == null) continue;
    const key = siteKey(device.domain_name, device.site_name);
    const counts = siteCounts.get(key) || { running: 0, degraded: 0, failed: 0, ready: 0 };
    counts[bucket] += 1;
    siteCounts.set(key, counts);
  }
  const aclFileExists = Boolean(acl?.acl_file?.exists);
  const aclSizeKb = acl?.acl_file?.size_bytes ? (acl.acl_file.size_bytes / 1024).toFixed(1) : '0.0';
  const latestAclLog = acl?.generation_logs?.[0] || null;

  return (
    <IonPage>
      <AppHeader title="Systems" subtitle="Platform health and controller status" />
      <IonContent className="ion-padding">
        <PageSubNav items={systemsHubNav} />
        <div className="space-y-4 pb-20 lg:pb-8">
          {error ? <p className="text-sm text-rose-600">{error}</p> : null}
          {loading ? <p className="text-sm text-muted">Loading systems overview...</p> : null}

          <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <article className="rounded-2xl app-surface p-4 shadow-soft app-system-card app-system-card--irrigation">
              <p className="text-xs uppercase tracking-wide text-muted">API health</p>
              <p className="text-xl font-bold mt-1">{health?.ok ? 'Healthy' : 'Unknown'}</p>
            </article>
            <article className="rounded-2xl app-surface p-4 shadow-soft app-system-card app-system-card--weather">
              <p className="text-xs uppercase tracking-wide text-muted">Registry</p>
              <p className="text-base font-bold mt-1">{registry?.status || 'Unknown'}</p>
              <p className="text-xs text-muted mt-1">Phase {registry?.phase || 'n/a'}</p>
            </article>
            <article className="rounded-2xl app-surface p-4 shadow-soft app-system-card app-system-card--hvac">
              <p className="text-xs uppercase tracking-wide text-muted">ACL file</p>
              <p className="text-xl font-bold mt-1">{aclFileExists ? 'Present' : 'Missing'}</p>
              <p className="text-xs text-muted mt-1">{aclSizeKb} KB</p>
            </article>
            <article className="rounded-2xl app-surface p-4 shadow-soft app-system-card app-system-card--weather">
              <p className="text-xs uppercase tracking-wide text-muted">Controllers</p>
              <p className="text-xl font-bold mt-1">{devices.length}</p>
              <p className="text-xs text-muted mt-1">{sites.length} sites</p>
            </article>
          </section>

          <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {(Object.keys(bucketLabels) as FleetBucket[]).map((bucket) => (
              <article key={bucket} className={`rounded-2xl p-4 shadow-soft ${bucketClasses[bucket]}`}>
                <p className="text-xs uppercase tracking-wide">{bucketLabels[bucket]}</p>
                <p className="text-xl font-bold mt-1">{fleetTotals[bucket]}</p>
              </article>
            ))}
          </section>

          <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
            <h3 className="text-lg font-semibold">ACL generation</h3>
            {latestAclLog ? (
              <div className="mt-2 text-sm text-muted">
                <p>Latest: {latestAclLog.success ? 'Success' : 'Failed'}</p>
                <p>Time: {latestAclLog.generated_at || 'n/a'}</p>
                <p>Message: {latestAclLog.message || 'n/a'}</p>
              </div>
            ) : (
              <p className="text-sm text-muted mt-2">No ACL generation logs available yet.</p>
            )}
          </section>

          <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {sites.map((site) => {
              const counts = siteCounts.get(siteKey(site.domain_name, site.site_name)) || { running: 0, degraded: 0, failed: 0, ready: 0 };
              const overall = siteOverall(counts);
              const controllerCount = counts.running + counts.degraded + counts.failed;
              return (
                <article key={site.site_id} className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
                  <p className="text-xs uppercase tracking-wide text-muted">{site.domain_name}</p>
                  <div className="flex items-start justify-between gap-2 mt-1">
                    <h3 className="text-lg font-semibold">{site.site_name}</h3>
                    <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold ${overall ? bucketClasses[overall] : 'bg-slate-100 text-slate-600'}`}>
                      {overall ? bucketLabels[overall] : 'No controllers'}
                    </span>
                  </div>
                  <p className="text-sm text-muted mt-1">{controllerCount} controllers installed</p>
                  <div className="grid grid-cols-3 gap-2 mt-3 text-xs">
                    <div className="rounded-lg p-2 bg-emerald-50 text-emerald-800">Running {counts.running}</div>
                    <div className="rounded-lg p-2 bg-amber-50 text-amber-800">Degraded {counts.degraded}</div>
                    <div className="rounded-lg p-2 bg-rose-50 text-rose-800">Failed {counts.failed}</div>
                  </div>
                </article>
              );
            })}
            {!sites.length ? <p className="text-sm text-muted">No systems detected yet.</p> : null}
          </section>
        </div>
      </IonContent>
    </IonPage>
  );
}
