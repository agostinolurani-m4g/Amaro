use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TelemetrySample {
    pub timestamp_ms: i64,
    pub power: Option<u16>,
    pub cadence: Option<f64>,
    pub speed_kmh: Option<f64>,
    pub heart_rate: Option<u8>,
    pub target_power: Option<u16>,
    pub resistance: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionSample {
    pub timestamp_ms: i64,
    pub power: Option<u16>,
    pub cadence: Option<f64>,
    pub speed_kmh: Option<f64>,
    pub heart_rate: Option<u8>,
    pub target_power: Option<u16>,
    /// Distanza cumulata nel mondo 3D (m); assente sulle uscite normali.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub distance_m: Option<f64>,
    /// Quota nel mondo 3D (m s.l.m.); assente sulle uscite normali.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub elevation_m: Option<f64>,
}

/// Dove si trova il ciclista nel mondo 3D: finché è recente sostituisce i dati del rullo.
#[derive(Debug, Clone, Copy, PartialEq, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VirtualState {
    pub speed_kmh: f64,
    pub distance_m: f64,
    pub elevation_m: f64,
}

impl VirtualState {
    /// Scarta valori non finiti o fuori da ogni percorso possibile.
    pub fn is_plausible(&self) -> bool {
        // `contains` è falso anche per NaN e infinito
        (0.0..=200.0).contains(&self.speed_kmh)
            && (0.0..=1_000_000.0).contains(&self.distance_m)
            && (-500.0..=9000.0).contains(&self.elevation_m)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionSummary {
    pub started_at: Option<DateTime<Utc>>,
    pub ended_at: Option<DateTime<Utc>>,
    pub duration_secs: u64,
    pub avg_power: Option<u16>,
    pub max_power: Option<u16>,
    pub sample_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ControlMode {
    Erg,
    Resistance,
    Sim,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SimulationParams {
    pub grade_percent: f64,
    pub wind_speed_ms: f64,
}

pub mod recorder;
pub mod fit_writer;
