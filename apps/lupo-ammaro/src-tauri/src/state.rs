use crate::ble::manager::BleManager;
use crate::ble::sensors::{SensorManager, SharedHub};
use crate::session::recorder::SessionRecorder;
use std::sync::Arc;
use tokio::sync::Mutex;

pub struct AppState {
    pub ble: Arc<Mutex<BleManager>>,
    pub recorder: Arc<Mutex<SessionRecorder>>,
    /// Sensori aggiuntivi: fuori dal mutex del rullo.
    pub sensors: SensorManager,
}

impl AppState {
    pub fn new() -> Self {
        let recorder = Arc::new(Mutex::new(SessionRecorder::new()));
        let hub = SharedHub::default();
        Self {
            ble: Arc::new(Mutex::new(BleManager::new(recorder.clone(), hub.clone()))),
            recorder,
            sensors: SensorManager::new(hub),
        }
    }
}
