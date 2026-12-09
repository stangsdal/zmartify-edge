import { useEffect, useMemo, useState, useRef } from 'react';
import { IonContent, IonIcon, IonPage, useIonViewWillLeave } from '@ionic/react';
import { cloudOfflineOutline, cloudyOutline, flameOutline, partlySunnyOutline, rainyOutline, snowOutline, sunnyOutline, thunderstormOutline } from 'ionicons/icons';
import { useHistory } from 'react-router-dom';
import { AppHeader } from '../components/AppHeader';
import { SiteSelector } from '../components/SiteSelector';
import { RoomCard } from '../components/RoomCard';
import { AdvancedThermostatSettings } from '../components/AdvancedThermostatSettings';
import { mobileApi, MobileSiteDevice, MobileSiteWeather, MobileZone } from '../api/mobile';
import { NilanControlPanel } from '../components/NilanControlPanel';
import { apiClient } from '../api/client';
import { useAccess } from '../auth/AccessContext';
import { HvacZoneMode, mostCommonHvacMode, setpointForMode, ZONE_MODE_BY_NAME } from '../utils/hvacMode';
import { reconcileDesiredSetpoint } from '../utils/optimisticSetpoint';

interface RoomWithRef extends MobileZone {
  zone_ref: string;
  controller_number: number;
}

const roomIdentity = (deviceId: string, zoneId: number) => `${deviceId}:${zoneId}`;
const HVAC_ZONE_MODES: HvacZoneMode[] = ['MANUAL', 'ECO', 'KOMFORT', 'HOLIDAY', 'STANDBY', 'PARTY'];
const SETPOINT_STABILITY_DELAY_MS = 1400;

export function RoomsPage() {
  const { context, selectedSiteId, selectSite, can } = useAccess();
  const history = useHistory();
  const [rooms, setRooms] = useState<RoomWithRef[]>([]);
  const [siteDevices, setSiteDevices] = useState<MobileSiteDevice[]>([]);
  const [advancedRoom, setAdvancedRoom] = useState<RoomWithRef | null>(null);
  const [bulkModeBusy, setBulkModeBusy] = useState(false);
  const [bulkModeError, setBulkModeError] = useState('');
  const [weather, setWeather] = useState<MobileSiteWeather | null>(null);
  const socketsRef = useRef<Map<string, WebSocket>>(new Map());
  const socketPingTimersRef = useRef<Map<string, number>>(new Map());
  const socketReconnectTimersRef = useRef<Map<string, number>>(new Map());
  const setpointTimersRef = useRef<Map<string, number>>(new Map());
  const desiredSetpointsRef = useRef<Map<string, number>>(new Map());
  const desiredModesRef = useRef<Map<string, number>>(new Map());
  const desiredConfigurationsRef = useRef<Map<string, NonNullable<MobileZone['configuration']>>>(new Map());
  const emptyResponseStreakRef = useRef(0);

  const blurActiveElement = () => {
    const active = document.activeElement;
    if (active instanceof HTMLElement) {
      active.blur();
    }
  };

  const navigateWithBlur = (to: string) => {
    blurActiveElement();
    history.push(to);
  };

  useIonViewWillLeave(() => {
    blurActiveElement();
  });

  useEffect(() => {
    if (!selectedSiteId) {
      setWeather(null);
      return;
    }
    const loadWeather = async () => {
      try {
        setWeather(await mobileApi.getSiteWeather(String(selectedSiteId)));
      } catch {
        setWeather(null);
      }
    };
    void loadWeather();
    const refreshTimer = window.setInterval(() => { void loadWeather(); }, 15 * 60 * 1000);
    return () => window.clearInterval(refreshTimer);
  }, [selectedSiteId]);

  const handleSetpointChange = (room: RoomWithRef, target: number) => {
    const next = Math.max(5, Math.min(35, Math.round(target * 2) / 2));
    if (!room.zone_ref) return;
    desiredSetpointsRef.current.set(room.zone_ref, next);
    setRooms((prev) => prev.map((r) => (r.zone_ref === room.zone_ref ? { ...r, target_temperature_c: next } : r)));

    const previousTimer = setpointTimersRef.current.get(room.zone_ref);
    if (previousTimer !== undefined) {
      window.clearTimeout(previousTimer);
    }
    const timer = window.setTimeout(() => {
      const requestedTarget = desiredSetpointsRef.current.get(room.zone_ref);
      if (requestedTarget === undefined) return;
      void mobileApi.setZoneSetpoint(room.zone_ref, requestedTarget).catch((error) => {
        console.error('setpoint change failed', error);
      });
    }, SETPOINT_STABILITY_DELAY_MS);
    setpointTimersRef.current.set(room.zone_ref, timer);
  };

  const handleModeChange = async (room: RoomWithRef, mode: HvacZoneMode) => {
    if (!room.zone_ref) return;
    const requestedMode = ZONE_MODE_BY_NAME[mode];
    const profileTarget = setpointForMode(room.setpoint_profiles, mode);
    desiredModesRef.current.set(room.zone_ref, requestedMode);
    if (profileTarget !== undefined) {
      desiredSetpointsRef.current.set(room.zone_ref, profileTarget);
    }
    setRooms((prev) => prev.map((r) => (r.zone_ref === room.zone_ref ? {
      ...r,
      setpoint_mode: requestedMode,
      target_temperature_c: profileTarget ?? r.target_temperature_c,
    } : r)));
    try {
      await mobileApi.setZoneMode(room.zone_ref, requestedMode);
    } catch (error) {
      desiredModesRef.current.delete(room.zone_ref);
      desiredSetpointsRef.current.delete(room.zone_ref);
      setRooms((prev) => prev.map((r) => (r.zone_ref === room.zone_ref ? {
        ...r,
        setpoint_mode: room.setpoint_mode,
        target_temperature_c: room.target_temperature_c,
      } : r)));
      console.error('mode change failed', error);
    }
  };

  const handleAllModesChange = async (mode: HvacZoneMode) => {
    const affectedRooms = sortedRooms.filter((room) => Boolean(room.zone_ref));
    if (!affectedRooms.length) return;

    const requestedMode = ZONE_MODE_BY_NAME[mode];
    const previousRooms = new Map(affectedRooms.map((room) => [room.zone_ref, room]));
    setBulkModeBusy(true);
    setBulkModeError('');
    for (const room of affectedRooms) {
      desiredModesRef.current.set(room.zone_ref, requestedMode);
      const profileTarget = setpointForMode(room.setpoint_profiles, mode);
      if (profileTarget !== undefined) desiredSetpointsRef.current.set(room.zone_ref, profileTarget);
    }
    setRooms((previous) => previous.map((room) => {
      if (!previousRooms.has(room.zone_ref)) return room;
      const profileTarget = setpointForMode(room.setpoint_profiles, mode);
      return {
        ...room,
        setpoint_mode: requestedMode,
        target_temperature_c: profileTarget ?? room.target_temperature_c,
      };
    }));

    const results = await Promise.allSettled(
      affectedRooms.map((room) => mobileApi.setZoneMode(room.zone_ref, requestedMode))
    );
    const failedRefs = new Set(
      results.flatMap((result, index) => result.status === 'rejected' ? [affectedRooms[index].zone_ref] : [])
    );
    if (failedRefs.size) {
      for (const zoneRef of failedRefs) {
        desiredModesRef.current.delete(zoneRef);
        desiredSetpointsRef.current.delete(zoneRef);
      }
      setRooms((previous) => previous.map((room) => {
        const snapshot = failedRefs.has(room.zone_ref) ? previousRooms.get(room.zone_ref) : undefined;
        return snapshot ? { ...room, setpoint_mode: snapshot.setpoint_mode, target_temperature_c: snapshot.target_temperature_c } : room;
      }));
      setBulkModeError(`${failedRefs.size} of ${affectedRooms.length} zones could not be updated.`);
    }
    setBulkModeBusy(false);
  };

  const handleRename = async (room: RoomWithRef) => {
    const zoneKey = room.zone_key || `zone-${room.zone_id}`;
    const nextName = window.prompt('Descriptive room name', room.name === zoneKey ? '' : room.name);
    if (!nextName) return;
    const trimmed = nextName.trim();
    if (!trimmed || trimmed === room.name) return;

    if (!room.zone_ref) return;

    try {
      const renamed = await mobileApi.renameZoneByRef(room.zone_ref, trimmed);
      setRooms((prev) => prev.map((item) => (item.zone_ref === room.zone_ref ? { ...item, name: renamed.name } : item)));
    } catch (error) {
      window.alert(String(error));
    }
  };

  const subscribeToZoneUpdates = (zoneRef: string) => {
    const token = apiClient.getAuthToken();
    if (!token) return;

    const rawBase = localStorage.getItem('api_base_url') || window.location.origin;
    const wsBase = rawBase.startsWith('https://')
      ? rawBase.replace('https://', 'wss://')
      : rawBase.replace('http://', 'ws://');

    const endpoint = `${wsBase}/mobile/ws/zones/${encodeURIComponent(zoneRef)}?token=${encodeURIComponent(token)}`;
    const socket = new WebSocket(endpoint);

    socket.onopen = () => {
      const previousTimer = socketPingTimersRef.current.get(zoneRef);
      if (previousTimer !== undefined) window.clearInterval(previousTimer);
      const pingTimer = window.setInterval(() => {
        if (socket.readyState === WebSocket.OPEN) socket.send('ping');
      }, 15000);
      socketPingTimersRef.current.set(zoneRef, pingTimer);
    };

    socket.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (payload?.type === 'zone_update' && payload.zone) {
          const incomingZone = payload.zone as MobileZone;
          const desiredTarget = desiredSetpointsRef.current.get(zoneRef);
          const reconciledSetpoint = reconcileDesiredSetpoint(incomingZone, desiredTarget);
          if (reconciledSetpoint.settled) {
            desiredSetpointsRef.current.delete(zoneRef);
          }
          const nextZone = reconciledSetpoint.zone;
          const desiredConfiguration = desiredConfigurationsRef.current.get(zoneRef);
          const desiredMode = desiredModesRef.current.get(zoneRef);
          if (desiredMode !== undefined && nextZone.setpoint_mode === desiredMode) {
            desiredModesRef.current.delete(zoneRef);
          }
          setRooms((prev) =>
            prev.map((room) =>
              room.zone_ref === zoneRef
                ? { ...room, ...nextZone, setpoint_mode: desiredMode ?? nextZone.setpoint_mode, configuration: desiredConfiguration || nextZone.configuration }
                : room
            )
          );
        }
      } catch {
        // Ignore malformed messages
      }
    };

    socket.onerror = () => {
      socket?.close();
    };

    socket.onclose = () => {
      const pingTimer = socketPingTimersRef.current.get(zoneRef);
      if (pingTimer !== undefined) {
        window.clearInterval(pingTimer);
        socketPingTimersRef.current.delete(zoneRef);
      }
      if (socketsRef.current.get(zoneRef) !== socket) return;
      socketsRef.current.delete(zoneRef);
      if (socketReconnectTimersRef.current.has(zoneRef)) return;
      const reconnectTimer = window.setTimeout(() => {
        socketReconnectTimersRef.current.delete(zoneRef);
        if (!socketsRef.current.has(zoneRef)) subscribeToZoneUpdates(zoneRef);
      }, 2000);
      socketReconnectTimersRef.current.set(zoneRef, reconnectTimer);
    };

    socketsRef.current.set(zoneRef, socket);
  };

  useEffect(() => {
    if (!selectedSiteId) return;
    let cancelled = false;

    const loadRooms = async () => {
      const selectedSite = context?.sites.find((site) => site.id === selectedSiteId);
      if (!selectedSite) return;
      const [siteZones, siteDetail] = await Promise.all([
        mobileApi.getSiteZones(selectedSite.uuid),
        mobileApi.getSite(selectedSite.uuid),
      ]);
      const uniqueRooms = new Map<string, RoomWithRef>();
      for (const [deviceIndex, device] of (siteZones.devices || []).entries()) {
        for (const zone of device.zones || []) {
          const identity = roomIdentity(device.device_id, zone.zone_id);
          if (!uniqueRooms.has(identity)) {
            const zoneRef = zone.zone_uuid || identity;
            const desiredTarget = desiredSetpointsRef.current.get(zoneRef);
            const reconciledSetpoint = reconcileDesiredSetpoint(zone, desiredTarget);
            if (reconciledSetpoint.settled) {
              desiredSetpointsRef.current.delete(zoneRef);
            }
            const desiredConfiguration = desiredConfigurationsRef.current.get(zoneRef);
            const desiredMode = desiredModesRef.current.get(zoneRef);
            if (desiredMode !== undefined && zone.setpoint_mode === desiredMode) {
              desiredModesRef.current.delete(zoneRef);
            }
            uniqueRooms.set(identity, {
              ...reconciledSetpoint.zone,
              device_id: reconciledSetpoint.zone.device_id || device.device_id,
              zone_ref: zoneRef,
              controller_number: deviceIndex + 1,
              setpoint_mode: desiredMode ?? zone.setpoint_mode,
              configuration: desiredConfiguration || zone.configuration,
            });
          }
        }
      }
      const nextRooms = Array.from(uniqueRooms.values());

      if (cancelled) return;

      setSiteDevices(siteDetail.devices || []);
      setRooms((prev) => {
        if (nextRooms.length === 0 && prev.length > 0) {
          // Keep the last complete snapshot while the backend briefly returns no zones.
          emptyResponseStreakRef.current += 1;
          return prev;
        } else {
          emptyResponseStreakRef.current = 0;
        }
        if (!prev.length) return nextRooms;

        const nextRoomKeys = new Set(nextRooms.map((room) => room.zone_ref));
        const nextDeviceIds = new Set(nextRooms.map((room) => room.device_id).filter((deviceId): deviceId is string => Boolean(deviceId)));
        const temporarilyMissing = prev.filter((room) => (
          room.device_id !== undefined && nextDeviceIds.has(room.device_id) && !nextRoomKeys.has(room.zone_ref)
        ));
        return [...nextRooms, ...temporarilyMissing];
      });
    };

    emptyResponseStreakRef.current = 0;
    setSiteDevices([]);
    loadRooms().catch(console.error);
    const refreshTimer = window.setInterval(() => {
      loadRooms().catch(console.error);
    }, 60000);

    return () => {
      cancelled = true;
      emptyResponseStreakRef.current = 0;
      window.clearInterval(refreshTimer);
    };
  }, [context, selectedSiteId]);

  useEffect(() => {
    const activeRefs = new Set(rooms.map((room) => room.zone_ref));

    // Subscribe new room streams.
    for (const room of rooms) {
      if (!socketsRef.current.has(room.zone_ref)) {
        subscribeToZoneUpdates(room.zone_ref);
      }
    }

    // Unsubscribe removed room streams.
    for (const [zoneRef, socket] of socketsRef.current.entries()) {
      if (!activeRefs.has(zoneRef)) {
        socket?.close();
        socketsRef.current.delete(zoneRef);
      }
    }
  }, [rooms]);

  useEffect(() => {
    return () => {
      setpointTimersRef.current.forEach((timer) => window.clearTimeout(timer));
      setpointTimersRef.current.clear();
      desiredSetpointsRef.current.clear();
      desiredConfigurationsRef.current.clear();
      socketsRef.current.forEach((socket) => socket?.close());
      socketsRef.current.clear();
      socketPingTimersRef.current.forEach((timer) => window.clearInterval(timer));
      socketPingTimersRef.current.clear();
      socketReconnectTimersRef.current.forEach((timer) => window.clearTimeout(timer));
      socketReconnectTimersRef.current.clear();
    };
  }, []);

  const sortedRooms = useMemo(() => {
    return [...rooms].sort((a, b) => (
      a.controller_number - b.controller_number || a.zone_id - b.zone_id
    ));
  }, [rooms]);

  const avgTemp = useMemo(() => {
    const values = sortedRooms
      .map((room) => room.current_temperature_c)
      .filter((v): v is number => typeof v === 'number');
    if (!values.length) return null;
    return values.reduce((acc, value) => acc + value, 0) / values.length;
  }, [sortedRooms]);

  const activeRooms = useMemo(
    () => sortedRooms.filter((room) => room.demand === true).length,
    [sortedRooms]
  );

  const offlineRooms = useMemo(() => sortedRooms.filter((room) => room.online === false).length, [sortedRooms]);
  const siteMode = useMemo(
    () => mostCommonHvacMode(sortedRooms.map((room) => room.setpoint_mode)),
    [sortedRooms]
  );
  const weatherSummary = useMemo(() => {
    const current = weather?.current;
    const rainMm = (weather?.forecast || []).reduce(
      (total, point) => total + (typeof point.precipitation_mm === 'number' ? point.precipitation_mm : 0),
      0,
    );
    const code = current?.weather_code;
    if (code === 0) return { current, rainMm, label: 'Clear', icon: sunnyOutline };
    if (typeof code === 'number' && code <= 3) return { current, rainMm, label: 'Partly cloudy', icon: partlySunnyOutline };
    if (typeof code === 'number' && code >= 95) return { current, rainMm, label: 'Thunderstorm', icon: thunderstormOutline };
    if (typeof code === 'number' && ((code >= 71 && code <= 77) || code === 85 || code === 86)) {
      return { current, rainMm, label: 'Snow', icon: snowOutline };
    }
    if (typeof code === 'number' && ((code >= 51 && code <= 67) || (code >= 80 && code <= 82))) {
      return { current, rainMm, label: 'Rain', icon: rainyOutline };
    }
    return { current, rainMm, label: code == null ? 'No weather data' : 'Cloudy', icon: cloudyOutline };
  }, [weather]);
  const canOperate = selectedSiteId != null && can(selectedSiteId, 'hvac', 'operate');
  const canConfigure = selectedSiteId != null && can(selectedSiteId, 'hvac', 'configure');
  const site = context?.sites.find((candidate) => candidate.id === selectedSiteId);
  const siteBase = site ? `/app/sites/${site.uuid || site.id}` : '/app/home';

  return (
    <IonPage>
      <AppHeader title="Control" subtitle="HVAC zone overview and quick actions" />
      <IonContent className="ion-padding">
        <div className="space-y-4 pb-20 lg:pb-8">
          <SiteSelector
            label="Site"
            options={(context?.sites || [])
              .filter((site) => site.products.some((product) => product.type === 'hvac' && product.allowed))
              .map((site) => ({ site_id: String(site.id), site_name: site.name }))}
            value={selectedSiteId ? String(selectedSiteId) : ''}
            onChange={(siteId) => selectSite(Number(siteId))}
          />

          {weatherSummary.current ? (
            <section className="app-surface shadow-soft flex flex-wrap items-center gap-x-5 gap-y-2 rounded-xl px-4 py-3">
              <div className="flex min-w-[9rem] items-center gap-3">
                <IonIcon icon={weatherSummary.icon} className="text-2xl text-amber-500" aria-hidden="true" />
                <div>
                  <p className="text-xs uppercase text-muted">Outside</p>
                  <p className="text-lg font-bold">
                    {weatherSummary.current.temperature_c == null ? '--' : `${weatherSummary.current.temperature_c.toFixed(1)}°C`}
                  </p>
                </div>
              </div>
              <div>
                <p className="text-xs text-muted">Weather</p>
                <p className="text-sm font-semibold">{weatherSummary.label}</p>
              </div>
              <div>
                <p className="text-xs text-muted">Rain · 12h</p>
                <p className="text-sm font-semibold">{weatherSummary.rainMm.toFixed(1)} mm</p>
              </div>
              <div>
                <p className="text-xs text-muted">Wind</p>
                <p className="text-sm font-semibold">
                  {weatherSummary.current.wind_speed_kmh == null ? '--' : `${weatherSummary.current.wind_speed_kmh.toFixed(0)} km/h`}
                </p>
              </div>
            </section>
          ) : null}

          <section className="hvac-summary-card app-surface shadow-soft">
            <div>
              <p className="text-xs uppercase text-muted">Average indoor</p>
              <p className="hvac-summary-card__temperature">{avgTemp === null ? '--' : `${avgTemp.toFixed(1)}°C`}</p>
            </div>
            <div className="hvac-summary-card__controls">
              <label className="hvac-summary-card__mode">
                <span>All zones</span>
                <select
                  aria-label="Mode for all zones"
                  value={siteMode}
                  disabled={!canOperate || bulkModeBusy || !sortedRooms.length}
                  onChange={(event) => void handleAllModesChange(event.target.value as HvacZoneMode)}
                >
                  {HVAC_ZONE_MODES.map((mode) => (
                    <option key={mode} value={mode}>{mode === 'KOMFORT' ? 'Comfort' : mode}</option>
                  ))}
                </select>
                {bulkModeError ? <small role="alert">{bulkModeError}</small> : null}
              </label>
              <div className="hvac-summary-card__status">
                <span className={activeRooms > 0 ? 'is-heating' : ''} title={`${activeRooms} zones heating`}>
                  <IonIcon icon={flameOutline} aria-hidden="true" />
                  <strong>{activeRooms}</strong>
                  <small>heating</small>
                </span>
                <span className={offlineRooms > 0 ? 'is-offline' : ''} title={`${offlineRooms} zones offline`}>
                  <IonIcon icon={cloudOfflineOutline} aria-hidden="true" />
                  <strong>{offlineRooms}</strong>
                  <small>offline</small>
                </span>
              </div>
            </div>
          </section>

          <NilanControlPanel devices={siteDevices} canOperate={canOperate} />

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {sortedRooms.map((room) => (
              <RoomCard
                key={room.zone_ref}
                zone={room}
                controllerLabel={`C${room.controller_number}`}
                onOpen={() => navigateWithBlur(`${siteBase}/hvac/zones/${encodeURIComponent(room.zone_ref)}`)}
                onHistory={() => navigateWithBlur(`${siteBase}/hvac/history?zoneRef=${encodeURIComponent(room.zone_ref)}`)}
                onRename={() => {
                  void handleRename(room);
                }}
                onAdvancedSettings={() => setAdvancedRoom(room)}
                onSetpointChange={(delta) => {
                  void handleSetpointChange(room, delta);
                }}
                onModeChange={(mode) => {
                  void handleModeChange(room, mode);
                }}
                canOperate={canOperate}
                canConfigure={canConfigure}
              />
            ))}
            {!sortedRooms.length ? <p className="text-sm text-muted">No rooms found for this property.</p> : null}
          </div>

          <AdvancedThermostatSettings
            zone={advancedRoom}
            zoneRef={advancedRoom?.zone_ref ?? null}
            isOpen={advancedRoom !== null}
            onDismiss={() => setAdvancedRoom(null)}
            onSaved={(updatedZone) => {
              if (advancedRoom?.zone_ref && updatedZone.configuration) {
                desiredConfigurationsRef.current.set(advancedRoom.zone_ref, updatedZone.configuration);
              }
              setRooms((prev) => prev.map((room) => room.zone_ref === advancedRoom?.zone_ref ? { ...room, ...updatedZone } : room));
            }}
          />

        </div>
      </IonContent>
    </IonPage>
  );
}
