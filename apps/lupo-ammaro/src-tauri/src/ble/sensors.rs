//! Sensori BLE aggiuntivi (fascia cardio / orologio, cadenza, misuratore di potenza).
//!
//! Vivono separati dal rullo: hanno un adattatore proprio (su Windows `Manager::adapters()`
//! crea ogni volta un watcher nuovo), quindi scansione e connessione non toccano
//! `BleManager` né il suo mutex.

use crate::ble::ftms::{parse_hr_measurement, HR_MEASUREMENT, HR_SERVICE};
use crate::session::TelemetrySample;
use btleplug::api::{Central, Manager as _, Peripheral as _, ScanFilter};
use btleplug::platform::{Adapter, Manager, Peripheral};
use futures::StreamExt;
use log::{info, warn};
use serde::Serialize;
use std::collections::HashMap;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};
use tokio::sync::{oneshot, watch};
use uuid::Uuid;

pub const CSC_SERVICE: Uuid = Uuid::from_u128(0x00001816_0000_1000_8000_00805f9b34fb);
pub const CSC_MEASUREMENT: Uuid = Uuid::from_u128(0x00002a5b_0000_1000_8000_00805f9b34fb);
pub const CPS_SERVICE: Uuid = Uuid::from_u128(0x00001818_0000_1000_8000_00805f9b34fb);
pub const CPS_MEASUREMENT: Uuid = Uuid::from_u128(0x00002a63_0000_1000_8000_00805f9b34fb);
pub const BATTERY_SERVICE: Uuid = Uuid::from_u128(0x0000180f_0000_1000_8000_00805f9b34fb);
pub const BATTERY_LEVEL: Uuid = Uuid::from_u128(0x00002a19_0000_1000_8000_00805f9b34fb);

/// Oltre questa età un valore non si usa più.
pub const MAX_AGE: Duration = Duration::from_secs(5);
/// Senza nuovi giri per questo tempo la cadenza è zero.
const CRANK_IDLE: Duration = Duration::from_millis(2500);

const SCAN_DURATION: Duration = Duration::from_secs(15);
const FIND_TIMEOUT: Duration = Duration::from_secs(12);
const GATT_TIMEOUT: Duration = Duration::from_secs(12);

// ---------------------------------------------------------------- parser

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CrankData {
    pub revolutions: u16,
    /// Tempo dell'ultimo evento, in 1/1024 s.
    pub event_time: u16,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CyclingPower {
    pub watts: i16,
    pub crank: Option<CrankData>,
}

fn u16_at(data: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_le_bytes([*data.get(at)?, *data.get(at + 1)?]))
}

fn crank_at(data: &[u8], at: usize) -> Option<CrankData> {
    Some(CrankData {
        revolutions: u16_at(data, at)?,
        event_time: u16_at(data, at + 2)?,
    })
}

/// CSC Measurement (0x2A5B). `None` se il pacchetto è malformato,
/// `Some(None)` se non contiene dati di pedivella (sensore di sola velocità).
pub fn parse_csc_measurement(data: &[u8]) -> Option<Option<CrankData>> {
    let flags = *data.first()?;
    let mut offset = 1;
    if flags & 0x01 != 0 {
        offset += 6; // giri ruota u32 + tempo u16
        if data.len() < offset {
            return None;
        }
    }
    if flags & 0x02 == 0 {
        return Some(None);
    }
    crank_at(data, offset).map(Some)
}

/// Cycling Power Measurement (0x2A63).
pub fn parse_cps_measurement(data: &[u8]) -> Option<CyclingPower> {
    let flags = u16_at(data, 0)?;
    let watts = u16_at(data, 2)? as i16;
    let mut offset = 4;
    if flags & 0x0001 != 0 {
        offset += 1; // bilanciamento pedali
    }
    if flags & 0x0004 != 0 {
        offset += 2; // coppia accumulata
    }
    if flags & 0x0010 != 0 {
        offset += 6; // dati ruota
    }
    let crank = if flags & 0x0020 != 0 {
        crank_at(data, offset)
    } else {
        None
    };
    Some(CyclingPower { watts, crank })
}

/// Cadenza dalle differenze fra giri e tempi evento, con riporto u16.
#[derive(Debug, Default)]
pub struct CadenceTracker {
    last: Option<(CrankData, Instant)>,
    rpm: Option<f64>,
}

impl CadenceTracker {
    pub fn update(&mut self, crank: CrankData, now: Instant) -> Option<f64> {
        let Some((previous, changed_at)) = self.last else {
            self.last = Some((crank, now));
            return None;
        };
        let revolutions = crank.revolutions.wrapping_sub(previous.revolutions);
        let ticks = crank.event_time.wrapping_sub(previous.event_time);
        if revolutions == 0 || ticks == 0 {
            if now.duration_since(changed_at) >= CRANK_IDLE {
                self.rpm = Some(0.0);
            }
            return self.rpm;
        }
        self.last = Some((crank, now));
        // Il tempo evento si riavvolge ogni 64 s: dopo una pausa così lunga si riparte.
        if now.duration_since(changed_at) >= Duration::from_secs(60) {
            self.rpm = None;
            return None;
        }
        let rpm = f64::from(revolutions) * 60.0 * 1024.0 / f64::from(ticks);
        // Valori assurdi = contatore azzerato dal sensore.
        self.rpm = (rpm <= 250.0).then_some(rpm);
        self.rpm
    }
}

// ---------------------------------------------------------------- unione dati

#[derive(Debug, Clone, Copy)]
pub struct Reading<T> {
    pub value: T,
    pub at: Instant,
}

impl<T: Copy> Reading<T> {
    pub fn new(value: T, at: Instant) -> Self {
        Self { value, at }
    }

    pub fn fresh(&self, now: Instant) -> Option<T> {
        (now.saturating_duration_since(self.at) <= MAX_AGE).then_some(self.value)
    }
}

fn fresh<T: Copy>(reading: Option<Reading<T>>, now: Instant) -> Option<T> {
    reading.and_then(|r| r.fresh(now))
}

#[derive(Debug, Clone, Copy, Default)]
pub struct SensorReadings {
    pub heart_rate: Option<Reading<u8>>,
    /// Cadenza da sensore CSC.
    pub cadence: Option<Reading<f64>>,
    /// Cadenza ricavata dal misuratore di potenza.
    pub power_cadence: Option<Reading<f64>>,
    pub power: Option<Reading<u16>>,
}

struct Entry {
    id: String,
    name: String,
    generation: u64,
    status: &'static str,
    kinds: Vec<&'static str>,
    battery: Option<u8>,
    error: Option<String>,
    readings: SensorReadings,
    stop: watch::Sender<bool>,
}

/// Stato dei sensori, in ordine di collegamento.
#[derive(Default)]
pub struct SensorHub {
    entries: Vec<Entry>,
    next_generation: u64,
    pub use_power_meter: bool,
}

pub type SharedHub = Arc<Mutex<SensorHub>>;

pub fn lock_hub(hub: &SharedHub) -> MutexGuard<'_, SensorHub> {
    hub.lock().unwrap_or_else(|e| e.into_inner())
}

impl SensorHub {
    /// Applica i sensori a un campione del rullo.
    pub fn merge(&self, sample: &mut TelemetrySample, trainer_hr: Option<Reading<u8>>, now: Instant) {
        let all: Vec<SensorReadings> = self.entries.iter().map(|e| e.readings).collect();
        merge_readings(&all, self.use_power_meter, sample, trainer_hr, now);
    }

    fn entry_mut(&mut self, id: &str, generation: u64) -> Option<&mut Entry> {
        self.entries
            .iter_mut()
            .find(|e| e.id == id && e.generation == generation)
    }

    fn remove(&mut self, id: &str) -> Option<Entry> {
        let index = self.entries.iter().position(|e| e.id == id)?;
        Some(self.entries.remove(index))
    }
}

/// Precedenze: battito e cadenza del sensore dedicato battono il rullo; la potenza
/// del misuratore vale solo se scelta. Valori scaduti: si torna al rullo o a `None`.
pub fn merge_readings(
    sensors: &[SensorReadings],
    use_power_meter: bool,
    sample: &mut TelemetrySample,
    trainer_hr: Option<Reading<u8>>,
    now: Instant,
) {
    sample.heart_rate = sensors
        .iter()
        .find_map(|s| fresh(s.heart_rate, now))
        .or_else(|| fresh(trainer_hr, now));

    let cadence = sensors
        .iter()
        .find_map(|s| fresh(s.cadence, now))
        .or_else(|| sensors.iter().find_map(|s| fresh(s.power_cadence, now)));
    if cadence.is_some() {
        sample.cadence = cadence;
    }

    if use_power_meter {
        if let Some(watts) = sensors.iter().find_map(|s| fresh(s.power, now)) {
            sample.power = Some(watts);
        }
    }
}

// ---------------------------------------------------------------- payload

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SensorScanResult {
    pub id: String,
    pub name: String,
    pub kinds: Vec<&'static str>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SensorStatePayload {
    pub id: String,
    pub name: String,
    /// "connecting" | "connected" | "reconnecting" | "disconnected"
    pub status: &'static str,
    pub kinds: Vec<&'static str>,
    pub battery: Option<u8>,
    pub heart_rate: Option<u8>,
    pub cadence: Option<f64>,
    pub power: Option<u16>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SensorList {
    pub sensors: Vec<SensorStatePayload>,
    pub use_power_meter: bool,
    pub scanning: bool,
}

impl Entry {
    fn payload(&self, now: Instant) -> SensorStatePayload {
        SensorStatePayload {
            id: self.id.clone(),
            name: self.name.clone(),
            status: self.status,
            kinds: self.kinds.clone(),
            battery: self.battery,
            heart_rate: fresh(self.readings.heart_rate, now),
            cadence: fresh(self.readings.cadence, now)
                .or_else(|| fresh(self.readings.power_cadence, now)),
            power: fresh(self.readings.power, now),
            error: self.error.clone(),
        }
    }
}

fn kinds_of(services: impl Iterator<Item = Uuid>) -> Vec<&'static str> {
    let services: Vec<Uuid> = services.collect();
    [
        (HR_SERVICE, "hr"),
        (CSC_SERVICE, "cadence"),
        (CPS_SERVICE, "power"),
    ]
    .into_iter()
    .filter(|(uuid, _)| services.contains(uuid))
    .map(|(_, kind)| kind)
    .collect()
}

fn retry_delay(attempt: u32) -> Duration {
    let secs = match attempt {
        0 => 2,
        1 => 5,
        2 => 10,
        3 => 20,
        _ => 30,
    };
    Duration::from_secs(secs)
}

// ---------------------------------------------------------------- scansione condivisa

/// Un solo watcher per scansione manuale e riconnessioni, con conteggio degli utenti.
/// L'adattatore si ricrea a ogni ciclo: btleplug accumula un handler a ogni `start_scan`.
#[derive(Default)]
struct Radio {
    adapter: Option<Arc<Adapter>>,
    users: usize,
}

impl Radio {
    async fn acquire(&mut self) -> Result<Arc<Adapter>, String> {
        let adapter = match &self.adapter {
            Some(adapter) => adapter.clone(),
            None => {
                let adapter = Manager::new()
                    .await
                    .map_err(|e| format!("Bluetooth non disponibile: {e}"))?
                    .adapters()
                    .await
                    .map_err(|e| format!("Bluetooth non disponibile: {e}"))?
                    .into_iter()
                    .next()
                    .ok_or("Nessun adattatore Bluetooth trovato.")?;
                adapter.start_scan(ScanFilter::default()).await.map_err(|e| {
                    format!("Ricerca non riuscita, controlla che il Bluetooth sia acceso ({e}).")
                })?;
                let adapter = Arc::new(adapter);
                self.adapter = Some(adapter.clone());
                adapter
            }
        };
        self.users += 1;
        Ok(adapter)
    }

    async fn release(&mut self) {
        self.users = self.users.saturating_sub(1);
        if self.users == 0 {
            if let Some(adapter) = self.adapter.take() {
                if let Err(e) = adapter.stop_scan().await {
                    warn!("sensori stop_scan: {e}");
                }
            }
        }
    }
}

// ---------------------------------------------------------------- gestore

#[derive(Clone)]
pub struct SensorManager {
    hub: SharedHub,
    radio: Arc<tokio::sync::Mutex<Radio>>,
    scan_stop: Arc<Mutex<Option<watch::Sender<bool>>>>,
}

fn emit_state(app: &AppHandle, payload: SensorStatePayload) {
    if let Err(e) = app.emit("sensor-state", payload) {
        warn!("emit sensor-state: {e}");
    }
}

struct Link {
    peripheral: Peripheral,
    kinds: Vec<&'static str>,
    name: Option<String>,
    battery: Option<u8>,
    stream: futures::stream::BoxStream<'static, btleplug::api::ValueNotification>,
}

impl SensorManager {
    pub fn new(hub: SharedHub) -> Self {
        Self {
            hub,
            radio: Arc::default(),
            scan_stop: Arc::default(),
        }
    }

    fn scan_slot(&self) -> MutexGuard<'_, Option<watch::Sender<bool>>> {
        self.scan_stop.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn list(&self) -> SensorList {
        let now = Instant::now();
        let scanning = self.scan_slot().as_ref().is_some_and(|s| !s.is_closed());
        let hub = lock_hub(&self.hub);
        SensorList {
            sensors: hub.entries.iter().map(|e| e.payload(now)).collect(),
            use_power_meter: hub.use_power_meter,
            scanning,
        }
    }

    pub fn set_use_power_meter(&self, enabled: bool) {
        lock_hub(&self.hub).use_power_meter = enabled;
    }

    pub async fn start_scan(&self, app: AppHandle) -> Result<(), String> {
        self.stop_scan();
        let adapter = self.radio.lock().await.acquire().await?;
        let (stop_tx, mut stop) = watch::channel(false);
        *self.scan_slot() = Some(stop_tx);
        let _ = app.emit("sensor-scan-state", true);

        let manager = self.clone();
        tokio::spawn(async move {
            let deadline = Instant::now() + SCAN_DURATION;
            let mut seen = HashMap::<String, (String, Vec<&'static str>)>::new();
            while Instant::now() < deadline {
                tokio::select! {
                    _ = stop.changed() => break,
                    _ = tokio::time::sleep(Duration::from_millis(500)) => {}
                }
                let peripherals = match adapter.peripherals().await {
                    Ok(p) => p,
                    Err(e) => {
                        warn!("ricerca sensori: {e}");
                        continue;
                    }
                };
                for peripheral in peripherals {
                    let Ok(Some(props)) = peripheral.properties().await else {
                        continue;
                    };
                    let kinds = kinds_of(props.services.iter().copied());
                    if kinds.is_empty() {
                        continue;
                    }
                    let id = peripheral.id().to_string();
                    let name = props
                        .local_name
                        .filter(|n| !n.trim().is_empty())
                        .unwrap_or_else(|| "Sensore senza nome".to_string());
                    let found = (name.clone(), kinds.clone());
                    if seen.get(&id) == Some(&found) {
                        continue;
                    }
                    seen.insert(id.clone(), found);
                    let _ = app.emit("sensor-scan-result", SensorScanResult { id, name, kinds });
                }
            }
            manager.radio.lock().await.release().await;
            // Se nel frattempo è partita un'altra ricerca, il suo stato resta "in corso".
            drop(stop);
            let running = manager.scan_slot().as_ref().is_some_and(|s| !s.is_closed());
            if !running {
                let _ = app.emit("sensor-scan-state", false);
            }
        });
        Ok(())
    }

    pub fn stop_scan(&self) {
        if let Some(stop) = self.scan_slot().take() {
            let _ = stop.send(true);
        }
    }

    pub async fn connect(&self, app: AppHandle, id: String, name: String) -> Result<(), String> {
        let (stop_tx, stop) = watch::channel(false);
        let generation = {
            let mut hub = lock_hub(&self.hub);
            if hub.entries.iter().any(|e| e.id == id) {
                return Ok(()); // già collegato o in riconnessione
            }
            hub.next_generation += 1;
            let generation = hub.next_generation;
            hub.entries.push(Entry {
                id: id.clone(),
                name,
                generation,
                status: "connecting",
                kinds: vec![],
                battery: None,
                error: None,
                readings: SensorReadings::default(),
                stop: stop_tx,
            });
            generation
        };
        self.publish(&app, &id, generation);

        let (first_tx, first_rx) = oneshot::channel();
        let manager = self.clone();
        tokio::spawn(async move { manager.run(app, id, generation, stop, first_tx).await });
        first_rx.await.unwrap_or(Ok(()))
    }

    pub fn disconnect(&self, app: &AppHandle, id: &str) {
        let removed = lock_hub(&self.hub).remove(id);
        if let Some(mut entry) = removed {
            let _ = entry.stop.send(true);
            entry.status = "disconnected";
            entry.readings = SensorReadings::default();
            emit_state(app, entry.payload(Instant::now()));
        }
    }

    fn publish(&self, app: &AppHandle, id: &str, generation: u64) {
        let payload = lock_hub(&self.hub)
            .entry_mut(id, generation)
            .map(|e| e.payload(Instant::now()));
        if let Some(payload) = payload {
            emit_state(app, payload);
        }
    }

    fn update(&self, id: &str, generation: u64, change: impl FnOnce(&mut Entry)) {
        if let Some(entry) = lock_hub(&self.hub).entry_mut(id, generation) {
            change(entry);
        }
    }

    /// Vita di un sensore: collega, ascolta, ricollega finché l'utente non scollega.
    async fn run(
        self,
        app: AppHandle,
        id: String,
        generation: u64,
        mut stop: watch::Receiver<bool>,
        first: oneshot::Sender<Result<(), String>>,
    ) {
        let mut first = Some(first);
        let mut attempt = 0;
        while !*stop.borrow() {
            match self.open(&id, &stop).await {
                Ok(link) => {
                    if *stop.borrow() {
                        let _ = link.peripheral.disconnect().await;
                        break;
                    }
                    self.update(&id, generation, |e| {
                        e.status = "connected";
                        e.kinds = link.kinds.clone();
                        e.battery = link.battery;
                        e.error = None;
                        if let Some(name) = &link.name {
                            e.name = name.clone();
                        }
                    });
                    self.publish(&app, &id, generation);
                    if let Some(tx) = first.take() {
                        let _ = tx.send(Ok(()));
                    }
                    attempt = 0;
                    self.listen(&app, &id, generation, link, &mut stop).await;
                    if *stop.borrow() {
                        break;
                    }
                    info!("sensore {id}: collegamento perso");
                }
                Err(err) => {
                    if *stop.borrow() {
                        break;
                    }
                    warn!("sensore {id}: {err}");
                    // Il primo tentativo fallito si segnala e basta: niente riprove.
                    if let Some(tx) = first.take() {
                        if let Some(mut entry) = lock_hub(&self.hub).remove(&id) {
                            entry.status = "disconnected";
                            entry.error = Some(err.clone());
                            emit_state(&app, entry.payload(Instant::now()));
                        }
                        let _ = tx.send(Err(err));
                        return;
                    }
                    attempt += 1;
                }
            }
            self.update(&id, generation, |e| {
                e.status = "reconnecting";
                e.readings = SensorReadings::default();
            });
            self.publish(&app, &id, generation);
            tokio::select! {
                _ = stop.changed() => break,
                _ = tokio::time::sleep(retry_delay(attempt)) => {}
            }
        }
    }

    async fn open(&self, id: &str, stop: &watch::Receiver<bool>) -> Result<Link, String> {
        let adapter = self.radio.lock().await.acquire().await?;
        let found = find_and_connect(&adapter, id, stop).await;
        self.radio.lock().await.release().await;
        let peripheral = found?;

        match prepare(&peripheral).await {
            Ok(link) => Ok(link),
            Err(e) => {
                let _ = peripheral.disconnect().await;
                Err(e)
            }
        }
    }

    async fn listen(
        &self,
        app: &AppHandle,
        id: &str,
        generation: u64,
        mut link: Link,
        stop: &mut watch::Receiver<bool>,
    ) {
        let mut csc = CadenceTracker::default();
        let mut cps = CadenceTracker::default();
        let mut ticker = tokio::time::interval(Duration::from_secs(1));
        loop {
            tokio::select! {
                _ = stop.changed() => break,
                _ = ticker.tick() => {
                    if !link.peripheral.is_connected().await.unwrap_or(false) {
                        break;
                    }
                }
                notification = link.stream.next() => {
                    let Some(n) = notification else { break };
                    let now = Instant::now();
                    self.update(id, generation, |e| {
                        apply(e, n.uuid, &n.value, &mut csc, &mut cps, now)
                    });
                }
            }
            self.publish(app, id, generation);
        }
        let _ = link.peripheral.disconnect().await;
    }
}

fn set_kind(kinds: &mut Vec<&'static str>, kind: &'static str, present: bool) {
    if !present {
        kinds.retain(|k| *k != kind);
    } else if !kinds.contains(&kind) {
        kinds.push(kind);
    }
}

fn apply(
    entry: &mut Entry,
    uuid: Uuid,
    value: &[u8],
    csc: &mut CadenceTracker,
    cps: &mut CadenceTracker,
    now: Instant,
) {
    if uuid == HR_MEASUREMENT {
        entry.readings.heart_rate = parse_hr_measurement(value).map(|v| Reading::new(v, now));
    } else if uuid == CSC_MEASUREMENT {
        match parse_csc_measurement(value) {
            Some(Some(crank)) => {
                set_kind(&mut entry.kinds, "cadence", true);
                entry.readings.cadence = csc.update(crank, now).map(|v| Reading::new(v, now));
            }
            // Sensore impostato come solo velocità.
            Some(None) => set_kind(&mut entry.kinds, "cadence", false),
            None => {}
        }
    } else if uuid == CPS_MEASUREMENT {
        if let Some(parsed) = parse_cps_measurement(value) {
            entry.readings.power = Some(Reading::new(parsed.watts.max(0) as u16, now));
            if let Some(crank) = parsed.crank {
                set_kind(&mut entry.kinds, "cadence", true);
                entry.readings.power_cadence =
                    cps.update(crank, now).map(|v| Reading::new(v, now));
            }
        }
    }
}

async fn find_and_connect(
    adapter: &Adapter,
    id: &str,
    stop: &watch::Receiver<bool>,
) -> Result<Peripheral, String> {
    let deadline = Instant::now() + FIND_TIMEOUT;
    let mut last_error = None;
    while Instant::now() < deadline && !*stop.borrow() {
        tokio::time::sleep(Duration::from_millis(350)).await;
        let peripherals = adapter
            .peripherals()
            .await
            .map_err(|e| format!("Ricerca non riuscita: {e}"))?;
        let Some(peripheral) = peripherals.into_iter().find(|p| p.id().to_string() == id) else {
            continue;
        };
        match tokio::time::timeout(GATT_TIMEOUT, peripheral.connect()).await {
            Ok(Ok(())) => return Ok(peripheral),
            Ok(Err(e)) => last_error = Some(e.to_string()),
            Err(_) => last_error = Some("tempo scaduto".to_string()),
        }
        let _ = peripheral.disconnect().await;
        tokio::time::sleep(Duration::from_millis(450)).await;
    }
    Err(match last_error {
        Some(e) => format!(
            "Collegamento non riuscito ({e}). Chiudi le altre app che usano il sensore e riprova."
        ),
        None => "Sensore non trovato. Accendilo, indossalo o avvia la trasmissione \
                 e controlla che non sia già collegato a un altro dispositivo."
            .to_string(),
    })
}

/// Scopre i servizi, legge la batteria e attiva le notifiche.
async fn prepare(peripheral: &Peripheral) -> Result<Link, String> {
    tokio::time::timeout(GATT_TIMEOUT, peripheral.discover_services())
        .await
        .map_err(|_| "Il sensore non risponde. Riprova.".to_string())?
        .map_err(|e| format!("Lettura del sensore non riuscita: {e}"))?;

    let services = peripheral.services();
    let characteristics: Vec<_> = services
        .iter()
        .flat_map(|s| s.characteristics.iter().cloned())
        .collect();

    let stream = peripheral
        .notifications()
        .await
        .map_err(|e| format!("Il sensore non invia dati: {e}"))?;

    let mut kinds = Vec::new();
    for (service, measurement) in [
        (HR_SERVICE, HR_MEASUREMENT),
        (CSC_SERVICE, CSC_MEASUREMENT),
        (CPS_SERVICE, CPS_MEASUREMENT),
    ] {
        let Some(characteristic) = characteristics.iter().find(|c| c.uuid == measurement) else {
            continue;
        };
        match tokio::time::timeout(GATT_TIMEOUT, peripheral.subscribe(characteristic)).await {
            Ok(Ok(())) => kinds.extend(kinds_of(std::iter::once(service))),
            Ok(Err(e)) => warn!("sottoscrizione {measurement}: {e}"),
            Err(_) => warn!("sottoscrizione {measurement}: tempo scaduto"),
        }
    }
    if kinds.is_empty() {
        return Err(
            "Questo dispositivo non offre battito, cadenza o potenza in Bluetooth standard."
                .to_string(),
        );
    }

    let mut battery = None;
    if services.iter().any(|s| s.uuid == BATTERY_SERVICE) {
        if let Some(c) = characteristics.iter().find(|c| c.uuid == BATTERY_LEVEL) {
            if let Ok(Ok(value)) = tokio::time::timeout(GATT_TIMEOUT, peripheral.read(c)).await {
                battery = value.first().copied().filter(|v| *v <= 100);
            }
        }
    }

    let name = peripheral
        .properties()
        .await
        .ok()
        .flatten()
        .and_then(|p| p.local_name)
        .filter(|n| !n.trim().is_empty());

    Ok(Link {
        peripheral: peripheral.clone(),
        kinds,
        name,
        battery,
        stream,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn crank(revolutions: u16, event_time: u16) -> CrankData {
        CrankData {
            revolutions,
            event_time,
        }
    }

    fn ms(n: u64) -> Duration {
        Duration::from_millis(n)
    }

    #[test]
    fn csc_crank_only_and_with_wheel() {
        assert_eq!(
            parse_csc_measurement(&[0x02, 0x0A, 0x00, 0x00, 0x04]),
            Some(Some(crank(10, 1024)))
        );
        assert_eq!(
            parse_csc_measurement(&[0x03, 1, 0, 0, 0, 2, 0, 0x0A, 0x00, 0x00, 0x04]),
            Some(Some(crank(10, 1024)))
        );
    }

    #[test]
    fn csc_wheel_only_and_truncated() {
        assert_eq!(parse_csc_measurement(&[0x01, 1, 0, 0, 0, 2, 0]), Some(None));
        assert_eq!(parse_csc_measurement(&[0x02, 0x0A]), None);
        assert_eq!(parse_csc_measurement(&[0x01, 1]), None);
        assert_eq!(parse_csc_measurement(&[]), None);
    }

    #[test]
    fn cps_power_only_and_signed() {
        assert_eq!(
            parse_cps_measurement(&[0, 0, 0xFA, 0x00]),
            Some(CyclingPower {
                watts: 250,
                crank: None
            })
        );
        assert_eq!(parse_cps_measurement(&[0, 0, 0xFF, 0xFF]).unwrap().watts, -1);
        assert_eq!(parse_cps_measurement(&[0, 0, 1]), None);
    }

    #[test]
    fn cps_skips_optional_fields_before_crank() {
        // bilanciamento, coppia, ruota e pedivella
        let data = [
            0x35, 0x00, 0xC8, 0x00, 50, 1, 0, 9, 0, 0, 0, 9, 0, 0x07, 0x00, 0x00, 0x08,
        ];
        let parsed = parse_cps_measurement(&data).unwrap();
        assert_eq!(parsed.watts, 200);
        assert_eq!(parsed.crank, Some(crank(7, 2048)));
    }

    #[test]
    fn cadence_from_differences_with_wrap() {
        let t0 = Instant::now();
        let mut tracker = CadenceTracker::default();
        assert_eq!(tracker.update(crank(65535, 65024), t0), None);
        // 1 giro (riporto) in 1024 tick = 60 rpm
        assert_eq!(tracker.update(crank(0, 512), t0 + ms(1000)), Some(60.0));
        assert_eq!(tracker.update(crank(3, 2560), t0 + ms(3000)), Some(90.0));
    }

    #[test]
    fn cadence_drops_to_zero_when_cranks_stop() {
        let t0 = Instant::now();
        let mut tracker = CadenceTracker::default();
        tracker.update(crank(1, 0), t0);
        tracker.update(crank(2, 1024), t0 + ms(1000));
        assert_eq!(tracker.update(crank(2, 1024), t0 + ms(2000)), Some(60.0));
        assert_eq!(tracker.update(crank(2, 1024), t0 + ms(3600)), Some(0.0));
    }

    #[test]
    fn cadence_rejects_counter_reset() {
        let t0 = Instant::now();
        let mut tracker = CadenceTracker::default();
        tracker.update(crank(5000, 0), t0);
        assert_eq!(tracker.update(crank(0, 1024), t0 + ms(1000)), None);
    }

    fn trainer_sample() -> TelemetrySample {
        TelemetrySample {
            timestamp_ms: 0,
            power: Some(200),
            cadence: Some(80.0),
            speed_kmh: Some(30.0),
            heart_rate: None,
            target_power: None,
            resistance: None,
        }
    }

    fn sensor_at(t: Instant) -> SensorReadings {
        SensorReadings {
            heart_rate: Some(Reading::new(150, t)),
            cadence: Some(Reading::new(95.0, t)),
            power_cadence: Some(Reading::new(70.0, t)),
            power: Some(Reading::new(230, t)),
        }
    }

    #[test]
    fn sensors_win_but_power_needs_opt_in() {
        let t0 = Instant::now();
        let trainer_hr = Some(Reading::new(120, t0));
        let mut sample = trainer_sample();
        merge_readings(&[sensor_at(t0)], false, &mut sample, trainer_hr, t0);
        assert_eq!(sample.heart_rate, Some(150));
        assert_eq!(sample.cadence, Some(95.0));
        assert_eq!(sample.power, Some(200));

        let mut sample = trainer_sample();
        merge_readings(&[sensor_at(t0)], true, &mut sample, trainer_hr, t0);
        assert_eq!(sample.power, Some(230));
    }

    #[test]
    fn stale_sensor_values_fall_back_to_trainer_or_none() {
        let t0 = Instant::now();
        let now = t0 + ms(5001);
        let mut sample = trainer_sample();
        merge_readings(
            &[sensor_at(t0)],
            true,
            &mut sample,
            Some(Reading::new(120, now)),
            now,
        );
        assert_eq!(sample.heart_rate, Some(120));
        assert_eq!(sample.cadence, Some(80.0));
        assert_eq!(sample.power, Some(200));

        // anche il battito del rullo scade
        let mut sample = trainer_sample();
        merge_readings(&[], false, &mut sample, Some(Reading::new(120, t0)), now);
        assert_eq!(sample.heart_rate, None);
    }

    #[test]
    fn kinds_and_retry() {
        assert_eq!(
            kinds_of([CPS_SERVICE, HR_SERVICE].into_iter()),
            vec!["hr", "power"]
        );
        assert!(retry_delay(1) > retry_delay(0));
        assert_eq!(retry_delay(40), Duration::from_secs(30));
    }
}
