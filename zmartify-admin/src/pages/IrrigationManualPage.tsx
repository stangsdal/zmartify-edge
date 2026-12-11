import { useEffect, useMemo, useRef, useState } from 'react';
import { IonContent, IonPage } from '@ionic/react';
import { AppHeader } from '../components/AppHeader';
import { SiteSelector } from '../components/SiteSelector';
import { MobileEvent, mobileApi, subscribeRealtimeTopics } from '../api/mobile';
import { toIrrigationFeedback } from '../utils/irrigationErrors';
import { useIrrigationRunState } from '../hooks/useIrrigationRunState';
import { useAccess } from '../auth/AccessContext';

const durations = [30, 60, 300, 600, 900, 1800];
const formatDuration = (seconds: number) => (seconds < 60 ? `${seconds} sec` : `${seconds / 60} min`);
const ZONE_END_GRACE_MS = 3000;

const zoneKey = (deviceId: string, zoneRef: string) => `${deviceId}:${zoneRef}`;

export function IrrigationManualPage() {
  const { context, selectedSiteId, selectSite, can } = useAccess();
  const selectedSite = selectedSiteId ? String(selectedSiteId) : '';
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [queue, setQueue] = useState<string[]>([]);
  const [activeKey, setActiveKey] = useState('');
  const [activeDeadline, setActiveDeadline] = useState(0);
  const [duration, setDuration] = useState(600);
  const [feedback, setFeedback] = useState('');
  const [lastCommandId, setLastCommandId] = useState('');
  const [traceRows, setTraceRows] = useState<MobileEvent[]>([]);
  const queueRef = useRef<string[]>([]);
  const sawRunningRef = useRef(false);
  const { zoneRuns, startZone, stopZone } = useIrrigationRunState(selectedSite);
  const canOperate = selectedSiteId != null && can(selectedSiteId, 'irrigation', 'operate');

  useEffect(() => {
    queueRef.current = [];
    setQueue([]);
    setActiveKey('');
    setSelectedKeys([]);
    setFeedback('');
    setLastCommandId('');
  }, [selectedSite]);

  useEffect(() => {
    if (!selectedSite) return;

    let cleanup: (() => void) | undefined;
    const connectRealtime = async () => {
      const site = await mobileApi.getSite(selectedSite);
      const topics = site.devices.map((device) => `device:${device.device_id}:irrigation`);
      cleanup = subscribeRealtimeTopics(topics, (event) => {
        const receivedAt = new Date().toISOString();
        const envelope = (event.payload || {}) as Record<string, unknown>;
        const mappedType = typeof envelope.event_type === 'string' ? envelope.event_type : event.event_type;
        const wrapped = envelope.payload;
        const outcome = (wrapped && typeof wrapped === 'object' ? wrapped : envelope) as Record<string, unknown>;

        setTraceRows((prev) => {
          const next: MobileEvent = {
            event_id: `rt-manual-${receivedAt}-${mappedType}`,
            event_type: mappedType,
            created_at: receivedAt,
            device_id: typeof outcome.device_id === 'string'
              ? outcome.device_id
              : (typeof envelope.device_id === 'string' ? envelope.device_id : undefined),
            payload: outcome,
          };
          return [next, ...prev].slice(0, 25);
        });
      });
    };

    connectRealtime().catch(console.error);
    return () => cleanup?.();
  }, [selectedSite]);

  const activeZone = useMemo(() => zoneRuns.find((zoneRun) =>
    zoneKey(zoneRun.deviceId, zoneRun.zoneRef) === activeKey,
  ) || null, [activeKey, zoneRuns]);

  const matchingTraceRows = useMemo(() => {
    if (!activeZone) return traceRows.slice(0, 8);
    return traceRows
      .filter((row) => {
        const payload = (row.payload || {}) as Record<string, unknown>;
        const sameDevice = !row.device_id || row.device_id === activeZone.deviceId;
        const sameCommand = !lastCommandId || payload.command_id === lastCommandId;
        const irrigationSignal = row.event_type.includes('irrigation') || row.event_type === 'controller_fault';
        return sameDevice && (sameCommand || irrigationSignal);
      })
      .slice(0, 8);
  }, [lastCommandId, activeZone, traceRows]);

  const startKey = async (key: string) => {
    const zoneRun = zoneRuns.find((item) => zoneKey(item.deviceId, item.zoneRef) === key);
    if (!zoneRun) return;
    const name = zoneRun.zone.name || zoneRun.zone.local_ref;
    sawRunningRef.current = false;
    setActiveKey(key);
    setActiveDeadline(Date.now() + duration * 1000 + ZONE_END_GRACE_MS);
    try {
      const result = await startZone(zoneRun.deviceId, zoneRun.zoneRef, duration);
      setLastCommandId(typeof result.command_id === 'string' ? result.command_id : '');
      setFeedback(`Starting ${name} for ${formatDuration(duration)}.`);
    } catch (error) {
      setFeedback(toIrrigationFeedback(error));
    }
  };

  const advance = () => {
    const [next, ...rest] = queueRef.current;
    queueRef.current = rest;
    setQueue(rest);
    if (!next) {
      setActiveKey('');
      setFeedback('Manual run sequence completed.');
      return;
    }
    void startKey(next);
  };

  useEffect(() => {
    if (!activeKey) return undefined;
    if (activeZone?.status === 'running') sawRunningRef.current = true;
    if (activeZone?.status === 'rejected' || (activeZone?.status === 'idle' && sawRunningRef.current)) {
      advance();
      return undefined;
    }
    const timer = window.setTimeout(advance, Math.max(activeDeadline - Date.now(), 0));
    return () => window.clearTimeout(timer);
  }, [activeKey, activeDeadline, activeZone]);

  const toggleKey = (key: string) => {
    setSelectedKeys((previous) => (
      previous.includes(key) ? previous.filter((item) => item !== key) : [...previous, key]
    ));
  };

  const allKeys = zoneRuns.map((zoneRun) => zoneKey(zoneRun.deviceId, zoneRun.zoneRef));
  const allSelected = allKeys.length > 0 && allKeys.every((key) => selectedKeys.includes(key));

  const startSequence = () => {
    const keys = allKeys.filter((key) => selectedKeys.includes(key));
    if (!keys.length) {
      setFeedback('Select at least one zone before starting manual run.');
      return;
    }
    queueRef.current = keys.slice(1);
    setQueue(keys.slice(1));
    setFeedback('');
    setLastCommandId('');
    void startKey(keys[0]);
  };

  const stopSequence = async () => {
    const run = activeZone;
    queueRef.current = [];
    setQueue([]);
    setActiveKey('');
    if (!run || run.status === 'idle') {
      setFeedback('Manual run sequence stopped.');
      return;
    }
    try {
      await stopZone(run.deviceId, run.zoneRef);
      setFeedback(`Stopping ${run.zone.name || run.zone.local_ref}. Remaining zones cancelled.`);
    } catch (error) {
      setFeedback(toIrrigationFeedback(error));
    }
  };

  return (
    <IonPage>
      <AppHeader title="Manual run" subtitle="Temporary zone activation with bounded duration" />
      <IonContent className="ion-padding">
        <div className="space-y-4 pb-20 lg:pb-8">
          <SiteSelector
            label="Site"
            options={(context?.sites || []).map((site) => ({ site_id: String(site.id), site_name: site.name }))}
            value={selectedSite}
            onChange={(siteId) => selectSite(Number(siteId))}
          />

          <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
            <div className="flex items-center justify-between">
              <p className="text-sm text-muted">Zones</p>
              {zoneRuns.length ? (
                <button
                  type="button"
                  className="text-sm font-semibold text-teal-700"
                  onClick={() => setSelectedKeys(allSelected ? [] : allKeys)}
                >
                  {allSelected ? 'Clear all' : 'Select all'}
                </button>
              ) : null}
            </div>
            <div className="divide-y divide-slate-100 mt-2">
              {zoneRuns.map((zone) => {
                const key = zoneKey(zone.deviceId, zone.zoneRef);
                const checked = selectedKeys.includes(key);
                const starting = zone.status === 'starting';
                const stopping = zone.status === 'stopping';
                const running = zone.status === 'running';
                const statusText = !zone.zone.enabled ? 'Disabled' : starting ? 'Starting...' : stopping ? 'Stopping...' : running ? 'Running' : 'Ready';
                return (
                  <label key={key} className="flex items-center gap-3 py-2 cursor-pointer">
                    <input
                      type="checkbox"
                      className="h-4 w-4"
                      checked={checked}
                      disabled={!canOperate || Boolean(activeKey)}
                      onChange={() => toggleKey(key)}
                    />
                    <span className="flex-1 min-w-0">
                      <span className="block font-semibold truncate">{zone.zone.name || zone.zone.local_ref}</span>
                      <span className="block text-xs text-muted truncate">{zone.displayName}</span>
                    </span>
                    <span className={`text-xs font-semibold ${running ? 'text-teal-700' : 'text-muted'}`}>{statusText}</span>
                  </label>
                );
              })}
              {!zoneRuns.length ? <p className="text-sm text-muted py-2">No irrigation zones available.</p> : null}
            </div>
          </section>

          <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
            <p className="text-sm text-muted">Duration</p>
            <div className="grid grid-cols-3 gap-2 mt-2">
              {durations.map((value) => (
                <button
                  key={value}
                  type="button"
                  className={`rounded-xl px-3 py-2 border text-sm font-semibold ${duration === value ? 'border-teal-500 bg-teal-50' : 'border-slate-200'}`}
                  onClick={() => setDuration(value)}
                >
                  {formatDuration(value)}
                </button>
              ))}
            </div>
          </section>

          {canOperate ? <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
            <p className="text-sm text-muted">Run</p>
            <p className="text-base mt-1 font-semibold">
              {selectedKeys.length
                ? `${selectedKeys.length} zone${selectedKeys.length === 1 ? '' : 's'} · ${formatDuration(duration)} each, one at a time`
                : 'Select zones to run'}
            </p>
            {activeKey ? (
              <p className="text-sm mt-1 text-muted">
                Running {activeZone?.zone.name || activeZone?.zone.local_ref || 'zone'}
                {queue.length ? ` · ${queue.length} remaining` : ''}
              </p>
            ) : null}
            <div className="mt-3 flex gap-2">
              {activeKey ? (
                <button type="button" className="flex-1 rounded-xl px-3 py-2 bg-red-600 text-white font-semibold" onClick={() => { void stopSequence(); }}>
                  Stop sequence
                </button>
              ) : (
                <button
                  type="button"
                  className="flex-1 rounded-xl px-3 py-2 bg-teal-600 text-white font-semibold disabled:opacity-50"
                  disabled={!selectedKeys.length}
                  onClick={startSequence}
                >
                  Start manual run
                </button>
              )}
            </div>
            {feedback ? <p className="text-sm mt-2 text-muted">{feedback}</p> : null}
            {lastCommandId ? (
              <details className="text-xs text-muted mt-2">
                <summary>Command details</summary>
                <p className="mt-1">Command ID: {lastCommandId}</p>
              </details>
            ) : null}
          </section> : null}

          <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
            <p className="text-sm text-muted">Feedback trace</p>
            <div className="space-y-2 mt-2">
              {matchingTraceRows.map((row) => {
                const payload = row.payload || {};
                const detail = [
                  typeof payload.action === 'string' ? payload.action : null,
                  typeof payload.detail === 'string' ? payload.detail : null,
                  typeof payload.result === 'string' ? `result ${payload.result}` : null,
                  typeof payload.command_id === 'string' ? `cmd ${payload.command_id}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ');
                return (
                  <div key={row.event_id} className="rounded-xl border border-slate-200 px-3 py-2">
                    <p className="text-sm font-semibold">{row.event_type.replace(/_/g, ' ')}</p>
                    <p className="text-xs text-muted mt-1">{detail || 'Realtime irrigation feedback'}</p>
                    <p className="text-xs text-muted mt-1">{new Date(row.created_at).toLocaleString()}</p>
                  </div>
                );
              })}
              {!matchingTraceRows.length ? <p className="text-sm text-muted">No feedback events received yet.</p> : null}
            </div>
          </section>
        </div>
      </IonContent>
    </IonPage>
  );
}
