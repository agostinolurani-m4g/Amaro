//! File FIT di un'uscita al rullo (attività, una sessione, un giro).
//! Stessa struttura di `shared/engine/fitWriter.mjs`, che esporta le uscite dallo Storico.
//! Le uscite nel mondo 3D hanno distanza e quota del mondo, mai coordinate GPS:
//! non devono entrare nei segmenti veri di Strava.

use super::SessionSample;
use chrono::{DateTime, Utc};
use std::io;

const FIT_EPOCH: i64 = 631_065_600;
/// Buchi più lunghi tra due campioni sono pause.
const MAX_GAP_MS: i64 = 3000;

// tipi base FIT
const ENUM: u8 = 0x00;
const U8: u8 = 0x02;
const U16: u8 = 0x84;
const U32: u8 = 0x86;

/// Un campo: numero, tipo base, valore (`None` = non disponibile).
type Field = (u8, u8, Option<u32>);

fn timestamp(ms: i64) -> u32 {
    (ms / 1000 - FIT_EPOCH).max(0) as u32
}

fn average(values: impl Iterator<Item = f64>) -> Option<u32> {
    let (sum, count) = values.fold((0.0, 0u32), |(s, n), v| (s + v, n + 1));
    (count > 0).then(|| (sum / f64::from(count)).round() as u32)
}

pub fn build_activity_fit(started_at: DateTime<Utc>, samples: &[SessionSample]) -> Vec<u8> {
    let start_ms = started_at.timestamp_millis();
    let start = timestamp(start_ms);
    let mut fit = FitFile::default();
    // manufacturer 255 = sviluppo
    fit.message(0, 0, &[(0, ENUM, Some(4)), (1, U16, Some(255)), (2, U16, Some(0)), (4, U32, Some(start))]);
    fit.message(1, 21, &[(253, U32, Some(start)), (0, ENUM, Some(0)), (1, ENUM, Some(0))]);

    let world = samples.iter().any(|s| s.distance_m.is_some() || s.elevation_m.is_some());
    let mut distance_m: f64 = 0.0;
    let mut ascent_m = 0.0;
    let mut elevation: Option<f64> = None;
    let mut timer_ms = 0;
    let mut previous = samples.first().map_or(start_ms, |s| s.timestamp_ms);
    for sample in samples {
        let gap = (sample.timestamp_ms - previous).clamp(0, MAX_GAP_MS);
        previous = sample.timestamp_ms;
        timer_ms += gap;
        // Nel mondo i campioni senza stato hanno la velocità del rullo: non va mescolata.
        let speed_kmh = sample.speed_kmh.filter(|_| !world || sample.distance_m.is_some());
        let speed_ms = speed_kmh.map(|kmh| kmh.max(0.0) / 3.6);
        if world {
            // distanza cumulata del mondo, mai decrescente
            distance_m = distance_m.max(sample.distance_m.unwrap_or(0.0));
        } else {
            distance_m += speed_ms.unwrap_or(0.0) * gap as f64 / 1000.0;
        }
        if let Some(height) = sample.elevation_m {
            ascent_m += elevation.map_or(0.0, |before| (height - before).max(0.0));
            elevation = Some(height);
        }
        let mut record = vec![
            (253, U32, Some(timestamp(sample.timestamp_ms))),
            (3, U8, sample.heart_rate.map(u32::from)),
            (4, U8, sample.cadence.map(|c| c.round().clamp(0.0, 254.0) as u32)),
            (5, U32, Some((distance_m * 100.0).round() as u32)),
            (6, U16, speed_ms.map(|v| (v * 1000.0).round().min(65_534.0) as u32)),
            (7, U16, sample.power.map(u32::from)),
        ];
        if world {
            // quota: scala 5, offset 500
            let altitude = sample.elevation_m.map(|h| ((h + 500.0) * 5.0).round().clamp(0.0, 65_534.0) as u32);
            record.push((2, U16, altitude));
        }
        fit.message(2, 20, &record);
    }

    let end = timestamp(previous.max(start_ms));
    let elapsed = (previous - start_ms).max(timer_ms).max(0) as u32;
    let timer = timer_ms as u32;
    let distance = Some((distance_m * 100.0).round() as u32);
    let ascent = elevation.map(|_| (ascent_m.round() as u32).min(65_534));
    let avg_hr = average(samples.iter().filter_map(|s| s.heart_rate.map(f64::from)));
    let max_hr = samples.iter().filter_map(|s| s.heart_rate).max().map(u32::from);
    let avg_cadence = average(samples.iter().filter_map(|s| s.cadence)).map(|c| c.min(254));
    let avg_power = average(samples.iter().filter_map(|s| s.power.map(f64::from)));
    let max_power = samples.iter().filter_map(|s| s.power).max().map(u32::from);

    fit.message(1, 21, &[(253, U32, Some(end)), (0, ENUM, Some(0)), (1, ENUM, Some(4))]);
    let totals = [
        (253, U32, Some(end)),
        (2, U32, Some(start)),
        (7, U32, Some(elapsed)),
        (8, U32, Some(timer)),
        (9, U32, distance),
    ];
    let mut lap = totals.to_vec();
    lap.extend([
        (15, U8, avg_hr),
        (16, U8, max_hr),
        (17, U8, avg_cadence),
        (19, U16, avg_power),
        (20, U16, max_power),
    ]);
    if world {
        lap.push((21, U16, ascent)); // total_ascent
    }
    fit.message(3, 19, &lap);
    let mut session = totals.to_vec();
    session.extend([
        (16, U8, avg_hr),
        (17, U8, max_hr),
        (18, U8, avg_cadence),
        (20, U16, avg_power),
        (21, U16, max_power),
        (5, ENUM, Some(2)), // ciclismo
        (6, ENUM, Some(if world { 58 } else { 6 })), // attività virtuale o indoor
        (25, U16, Some(0)),
        (26, U16, Some(1)),
    ]);
    if world {
        session.push((22, U16, ascent)); // total_ascent
    }
    fit.message(4, 18, &session);
    fit.message(
        5,
        34,
        &[
            (253, U32, Some(end)),
            (0, U32, Some(timer)),
            (1, U16, Some(1)),
            (2, ENUM, Some(0)),
            (3, ENUM, Some(26)),
            (4, ENUM, Some(1)),
        ],
    );
    fit.finish()
}

pub fn write_activity_fit(path: &str, started_at: DateTime<Utc>, samples: &[SessionSample]) -> io::Result<()> {
    std::fs::write(path, build_activity_fit(started_at, samples))
}

#[derive(Default)]
struct FitFile {
    data: Vec<u8>,
    defined: Vec<u8>,
}

impl FitFile {
    /// Scrive un messaggio; la prima volta lo fa precedere dalla sua definizione.
    fn message(&mut self, local: u8, global: u16, fields: &[Field]) {
        let size = |kind: u8| match kind {
            U32 => 4,
            U16 => 2,
            _ => 1,
        };
        if !self.defined.contains(&local) {
            self.defined.push(local);
            self.data.extend([0x40 | local, 0, 0]);
            self.data.extend(global.to_le_bytes());
            self.data.push(fields.len() as u8);
            for (number, kind, _) in fields {
                self.data.extend([*number, size(*kind), *kind]);
            }
        }
        self.data.push(local);
        for (_, kind, value) in fields {
            // tutti i bit a 1 = valore assente
            let bytes = value.unwrap_or(u32::MAX).to_le_bytes();
            self.data.extend(&bytes[..size(*kind) as usize]);
        }
    }

    fn finish(self) -> Vec<u8> {
        let mut file = vec![14, 0x20];
        file.extend(2132u16.to_le_bytes());
        file.extend((self.data.len() as u32).to_le_bytes());
        file.extend(b".FIT");
        file.extend(fit_crc16(&file).to_le_bytes());
        file.extend(self.data);
        file.extend(fit_crc16(&file).to_le_bytes());
        file
    }
}

fn fit_crc16(data: &[u8]) -> u16 {
    data.iter().fold(0u16, |crc, byte| {
        (0..8).fold(crc ^ u16::from(*byte), |c, _| if c & 1 != 0 { (c >> 1) ^ 0xA001 } else { c >> 1 })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(ms: i64, power: Option<u16>, hr: Option<u8>) -> SessionSample {
        SessionSample {
            timestamp_ms: 1_790_000_000_000 + ms,
            power,
            cadence: Some(85.0),
            speed_kmh: Some(36.0),
            heart_rate: hr,
            target_power: None,
            distance_m: None,
            elevation_m: None,
        }
    }

    fn save(bytes: &[u8], variable: &str) {
        if let Ok(path) = std::env::var(variable) {
            std::fs::write(path, bytes).unwrap();
        }
    }

    fn values(bytes: &[u8], kind: fitparser::profile::MesgNum, name: &str) -> Vec<Option<String>> {
        fitparser::from_bytes(bytes)
            .expect("file FIT non valido")
            .iter()
            .filter(|m| m.kind() == kind)
            .map(|m| m.fields().iter().find(|f| f.name() == name).map(|f| f.value().to_string()))
            .collect()
    }

    fn number(value: &Option<String>) -> f64 {
        value.as_deref().expect("campo mancante").parse().expect("non è un numero")
    }

    #[test]
    fn a_standard_reader_understands_the_file() {
        let started_at = DateTime::from_timestamp(1_790_000_000, 0).unwrap();
        // due minuti, con una pausa di un minuto in mezzo
        let samples: Vec<SessionSample> = (0..=120)
            .map(|i| sample(i * 1000 + if i > 60 { 60_000 } else { 0 }, Some(if i == 30 { 400 } else { 200 }), (i > 5).then_some(140)))
            .collect();
        let bytes = build_activity_fit(started_at, &samples);
        if let Ok(path) = std::env::var("FIT_OUT") {
            std::fs::write(path, &bytes).unwrap();
        }
        let messages = fitparser::from_bytes(&bytes).expect("file FIT non valido");
        let records: Vec<_> = messages
            .iter()
            .filter(|m| m.kind() == fitparser::profile::MesgNum::Record)
            .collect();
        assert_eq!(records.len(), samples.len());
        let session = messages
            .iter()
            .find(|m| m.kind() == fitparser::profile::MesgNum::Session)
            .expect("manca la sessione");
        let value = |name: &str| {
            session
                .fields()
                .iter()
                .find(|f| f.name() == name)
                .map(|f| f.value().to_string())
                .unwrap_or_default()
        };
        assert_eq!(value("max_power"), "400");
        assert_eq!(value("avg_heart_rate"), "140");
        assert_eq!(value("total_elapsed_time"), "180");
        assert_eq!(value("total_timer_time"), "122");
    }

    #[test]
    fn a_world_ride_uses_the_world_distance_and_altitude() {
        use fitparser::profile::MesgNum::{Lap, Record, Session};
        let started_at = DateTime::from_timestamp(1_790_000_000, 0).unwrap();
        // primi 3 campioni senza mondo, pausa di un minuto, salita di 60 m e discesa di 20
        let samples: Vec<SessionSample> = (0..=120)
            .map(|i| {
                let mut s = sample(i * 1000 + if i > 60 { 60_000 } else { 0 }, Some(200), Some(140));
                if i >= 3 {
                    // a i=50 il mondo torna un po' indietro: la distanza non deve calare
                    s.distance_m = Some(if i == 50 { 100.0 } else { (i - 3) as f64 * 5.0 });
                    s.elevation_m = Some(1500.0 + if i <= 63 { (i - 3) as f64 } else { 60.0 - (i - 63).min(20) as f64 });
                    s.speed_kmh = Some(18.0);
                }
                s
            })
            .collect();
        let bytes = build_activity_fit(started_at, &samples);
        save(&bytes, "FIT_OUT_WORLD");

        let distance: Vec<f64> = values(&bytes, Record, "distance").iter().map(number).collect();
        assert!(distance.windows(2).all(|w| w[1] >= w[0]), "distanza decrescente");
        assert_eq!(distance[2], 0.0);
        assert_eq!(distance[50], 230.0);
        assert_eq!(distance[120], 585.0);
        let altitude = values(&bytes, Record, "altitude");
        let altitude = if altitude[10].is_some() { altitude } else { values(&bytes, Record, "enhanced_altitude") };
        assert_eq!(number(&altitude[10]), 1507.0);
        assert_eq!(number(&altitude[120]), 1540.0);
        for kind in [Lap, Session] {
            assert_eq!(number(&values(&bytes, kind, "total_distance")[0]), 585.0);
            assert_eq!(number(&values(&bytes, kind, "total_ascent")[0]), 60.0);
        }
        assert_eq!(values(&bytes, Session, "sub_sport")[0].as_deref(), Some("virtual_activity"));
        assert_eq!(number(&values(&bytes, Session, "total_timer_time")[0]), 122.0);
        for name in ["position_lat", "position_long"] {
            assert!(values(&bytes, Record, name).iter().all(Option::is_none));
        }
    }

    #[test]
    fn a_normal_ride_has_no_world_fields() {
        use fitparser::profile::MesgNum::{Lap, Record, Session};
        let samples: Vec<SessionSample> = (0..=10).map(|i| sample(i * 1000, Some(200), None)).collect();
        let bytes = build_activity_fit(DateTime::from_timestamp(1_790_000_000, 0).unwrap(), &samples);
        for name in ["altitude", "enhanced_altitude"] {
            assert!(values(&bytes, Record, name).iter().all(Option::is_none));
        }
        for kind in [Lap, Session] {
            assert_eq!(values(&bytes, kind, "total_ascent")[0], None);
        }
        assert_eq!(values(&bytes, Session, "sub_sport")[0].as_deref(), Some("indoor_cycling"));
        assert_eq!(number(&values(&bytes, Session, "total_distance")[0]), 100.0);
    }

    #[test]
    fn an_empty_session_is_still_a_valid_file() {
        let bytes = build_activity_fit(DateTime::from_timestamp(1_790_000_000, 0).unwrap(), &[]);
        assert!(fitparser::from_bytes(&bytes).is_ok());
    }
}
