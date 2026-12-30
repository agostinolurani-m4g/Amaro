use super::{SessionSample, SessionSummary, TelemetrySample, VirtualState};
use crate::ble::sensors::Reading;
use chrono::{DateTime, Utc};
use std::time::Instant;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SessionStatus {
    Idle,
    Active,
    Paused,
}

pub struct LastSession {
    pub started_at: DateTime<Utc>,
    pub samples: Vec<SessionSample>,
}

pub struct SessionRecorder {
    status: SessionStatus,
    started_at: Option<DateTime<Utc>>,
    paused_at: Option<DateTime<Utc>>,
    total_paused_ms: i64,
    samples: Vec<SessionSample>,
    current_target_power: Option<u16>,
    last_session: Option<LastSession>,
    /// Ultimo stato arrivato dal mondo 3D; scade come i sensori.
    virtual_state: Option<Reading<VirtualState>>,
}

impl SessionRecorder {
    pub fn new() -> Self {
        Self {
            status: SessionStatus::Idle,
            started_at: None,
            paused_at: None,
            total_paused_ms: 0,
            samples: Vec::new(),
            current_target_power: None,
            last_session: None,
            virtual_state: None,
        }
    }

    pub fn status(&self) -> SessionStatus {
        self.status
    }

    pub fn start(&mut self) {
        self.status = SessionStatus::Active;
        self.started_at = Some(Utc::now());
        self.paused_at = None;
        self.total_paused_ms = 0;
        self.samples.clear();
        self.virtual_state = None;
    }

    pub fn pause(&mut self) {
        if self.status == SessionStatus::Active {
            self.status = SessionStatus::Paused;
            self.paused_at = Some(Utc::now());
        }
    }

    pub fn resume(&mut self) {
        if self.status == SessionStatus::Paused {
            if let Some(paused_at) = self.paused_at.take() {
                self.total_paused_ms += (Utc::now() - paused_at).num_milliseconds();
            }
            self.status = SessionStatus::Active;
        }
    }

    pub fn end(&mut self) -> SessionSummary {
        let ended_at = Utc::now();
        let summary = self.build_summary(ended_at);
        if let Some(started_at) = self.started_at {
            self.last_session = Some(LastSession {
                started_at,
                samples: self.samples.clone(),
            });
        }
        self.status = SessionStatus::Idle;
        self.started_at = None;
        self.paused_at = None;
        self.total_paused_ms = 0;
        self.samples.clear();
        self.virtual_state = None;
        summary
    }

    pub fn set_target_power(&mut self, watts: u16) {
        self.current_target_power = Some(watts);
    }

    /// `None` spegne il mondo 3D; uno stato non plausibile viene ignorato.
    pub fn set_virtual_state(&mut self, state: Option<VirtualState>) {
        self.set_virtual_state_at(state, Instant::now());
    }

    fn set_virtual_state_at(&mut self, state: Option<VirtualState>, now: Instant) {
        match state {
            None => self.virtual_state = None,
            Some(s) if s.is_plausible() => self.virtual_state = Some(Reading::new(s, now)),
            Some(_) => {}
        }
    }

    pub fn ingest(&mut self, telemetry: &TelemetrySample) {
        self.ingest_at(telemetry, Instant::now());
    }

    fn ingest_at(&mut self, telemetry: &TelemetrySample, now: Instant) {
        if self.status != SessionStatus::Active {
            return;
        }

        let world = self.virtual_state.and_then(|r| r.fresh(now));
        self.samples.push(SessionSample {
            timestamp_ms: telemetry.timestamp_ms,
            power: telemetry.power,
            cadence: telemetry.cadence,
            speed_kmh: world.map(|w| w.speed_kmh).or(telemetry.speed_kmh),
            heart_rate: telemetry.heart_rate,
            target_power: telemetry
                .target_power
                .or(self.current_target_power),
            distance_m: world.map(|w| w.distance_m),
            elevation_m: world.map(|w| w.elevation_m),
        });
    }

    pub fn samples(&self) -> &[SessionSample] {
        &self.samples
    }

    pub fn started_at(&self) -> Option<DateTime<Utc>> {
        self.started_at
    }

    pub fn last_session(&self) -> Option<&LastSession> {
        self.last_session.as_ref()
    }

    fn build_summary(&self, ended_at: DateTime<Utc>) -> SessionSummary {
        let duration_secs = self
            .started_at
            .map(|start| {
                let elapsed_ms = (ended_at - start).num_milliseconds() - self.total_paused_ms;
                (elapsed_ms.max(0) as u64) / 1000
            })
            .unwrap_or(0);

        let powers: Vec<u16> = self
            .samples
            .iter()
            .filter_map(|s| s.power)
            .collect();

        let avg_power = if powers.is_empty() {
            None
        } else {
            Some((powers.iter().map(|p| *p as u64).sum::<u64>() / powers.len() as u64) as u16)
        };

        let max_power = powers.iter().copied().max();

        SessionSummary {
            started_at: self.started_at,
            ended_at: Some(ended_at),
            duration_secs,
            avg_power,
            max_power,
            sample_count: self.samples.len(),
        }
    }
}

impl Default for SessionRecorder {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn telemetry() -> TelemetrySample {
        TelemetrySample {
            timestamp_ms: 0,
            power: Some(200),
            cadence: Some(85.0),
            speed_kmh: Some(36.0),
            heart_rate: None,
            target_power: None,
            resistance: None,
        }
    }

    const WORLD: VirtualState = VirtualState { speed_kmh: 12.0, distance_m: 500.0, elevation_m: 1500.0 };

    fn last(r: &SessionRecorder) -> (Option<f64>, Option<f64>, Option<f64>) {
        let s = r.samples().last().expect("nessun campione");
        (s.speed_kmh, s.distance_m, s.elevation_m)
    }

    const TRAINER: (Option<f64>, Option<f64>, Option<f64>) = (Some(36.0), None, None);
    const VIRTUAL: (Option<f64>, Option<f64>, Option<f64>) = (Some(12.0), Some(500.0), Some(1500.0));

    #[test]
    fn the_world_replaces_the_trainer_until_it_expires() {
        let t = Instant::now();
        let mut r = SessionRecorder::new();
        r.start();
        r.ingest_at(&telemetry(), t);
        assert_eq!(last(&r), TRAINER);
        r.set_virtual_state_at(Some(WORLD), t);
        r.ingest_at(&telemetry(), t + Duration::from_secs(5));
        assert_eq!(last(&r), VIRTUAL);
        r.ingest_at(&telemetry(), t + Duration::from_millis(5001));
        assert_eq!(last(&r), TRAINER);
        r.set_virtual_state_at(Some(WORLD), t);
        r.set_virtual_state_at(None, t);
        r.ingest_at(&telemetry(), t);
        assert_eq!(last(&r), TRAINER);
    }

    #[test]
    fn a_pause_records_nothing_and_an_old_state_is_not_reused() {
        let t = Instant::now();
        let mut r = SessionRecorder::new();
        r.start();
        r.set_virtual_state_at(Some(WORLD), t);
        r.pause();
        r.ingest_at(&telemetry(), t);
        assert!(r.samples().is_empty());
        r.resume();
        r.ingest_at(&telemetry(), t + Duration::from_secs(60));
        assert_eq!(last(&r), TRAINER);
    }

    #[test]
    fn start_and_end_forget_the_world() {
        let t = Instant::now();
        let mut r = SessionRecorder::new();
        r.set_virtual_state_at(Some(WORLD), t);
        r.start();
        r.ingest_at(&telemetry(), t);
        assert_eq!(last(&r), TRAINER);
        r.set_virtual_state_at(Some(WORLD), t);
        r.end();
        r.start();
        r.ingest_at(&telemetry(), t);
        assert_eq!(last(&r), TRAINER);
    }

    #[test]
    fn absurd_values_are_discarded() {
        let t = Instant::now();
        let mut r = SessionRecorder::new();
        r.start();
        r.set_virtual_state_at(Some(WORLD), t);
        for bad in [
            VirtualState { speed_kmh: f64::NAN, ..WORLD },
            VirtualState { speed_kmh: -1.0, ..WORLD },
            VirtualState { speed_kmh: 900.0, ..WORLD },
            VirtualState { distance_m: f64::INFINITY, ..WORLD },
            VirtualState { distance_m: -5.0, ..WORLD },
            VirtualState { elevation_m: 20_000.0, ..WORLD },
        ] {
            r.set_virtual_state_at(Some(bad), t);
            r.ingest_at(&telemetry(), t);
            assert_eq!(last(&r), VIRTUAL);
        }
    }
}
