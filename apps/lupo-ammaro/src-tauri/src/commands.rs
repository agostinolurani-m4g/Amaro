use crate::ble::sensors::SensorList;
use crate::session::recorder::SessionStatus;
use crate::session::{ControlMode, SessionSummary, SimulationParams, VirtualState};
use crate::state::AppState;
use tauri::{AppHandle, State};
use tauri_plugin_dialog::DialogExt;

#[tauri::command]
pub async fn start_scan(state: State<'_, AppState>, app: AppHandle) -> Result<(), String> {
    let mut ble = state.ble.lock().await;
    ble.set_app_handle(app);
    ble.start_scan().await
}

#[tauri::command]
pub async fn stop_scan(state: State<'_, AppState>) -> Result<(), String> {
    state.ble.lock().await.stop_scan().await;
    Ok(())
}

#[tauri::command]
pub async fn connect_trainer(
    state: State<'_, AppState>,
    app: AppHandle,
    device_id: String,
) -> Result<(), String> {
    let mut ble = state.ble.lock().await;
    ble.set_app_handle(app);
    ble.connect(device_id).await
}

#[tauri::command]
pub async fn disconnect_trainer(state: State<'_, AppState>) -> Result<(), String> {
    state.ble.lock().await.disconnect().await
}

#[tauri::command]
pub async fn start_sensor_scan(state: State<'_, AppState>, app: AppHandle) -> Result<(), String> {
    state.sensors.start_scan(app).await
}

#[tauri::command]
pub async fn stop_sensor_scan(state: State<'_, AppState>) -> Result<(), String> {
    state.sensors.stop_scan();
    Ok(())
}

#[tauri::command]
pub async fn connect_sensor(
    state: State<'_, AppState>,
    app: AppHandle,
    device_id: String,
    name: String,
) -> Result<(), String> {
    state.sensors.connect(app, device_id, name).await
}

#[tauri::command]
pub async fn disconnect_sensor(
    state: State<'_, AppState>,
    app: AppHandle,
    device_id: String,
) -> Result<(), String> {
    state.sensors.disconnect(&app, &device_id);
    Ok(())
}

#[tauri::command]
pub async fn list_sensors(state: State<'_, AppState>) -> Result<SensorList, String> {
    Ok(state.sensors.list())
}

#[tauri::command]
pub async fn set_power_meter_enabled(
    state: State<'_, AppState>,
    enabled: bool,
) -> Result<(), String> {
    state.sensors.set_use_power_meter(enabled);
    Ok(())
}

#[tauri::command]
pub async fn set_control_mode(
    state: State<'_, AppState>,
    mode: ControlMode,
    target_power: Option<u16>,
    resistance: Option<f64>,
    simulation: Option<SimulationParams>,
) -> Result<(), String> {
    let mut ble = state.ble.lock().await;
    match mode {
        ControlMode::Erg => {
            let watts = target_power.unwrap_or(150);
            ble.set_target_power(watts).await?;
            let mut recorder = state.recorder.lock().await;
            recorder.set_target_power(watts);
        }
        ControlMode::Resistance => {
            ble.set_resistance(resistance.unwrap_or(50.0)).await?;
        }
        ControlMode::Sim => {
            let sim = simulation.unwrap_or(SimulationParams {
                grade_percent: 0.0,
                wind_speed_ms: 0.0,
            });
            ble.set_simulation(sim.grade_percent, sim.wind_speed_ms)
                .await?;
        }
    }
    Ok(())
}

#[tauri::command]
pub async fn set_target_power(state: State<'_, AppState>, watts: u16) -> Result<(), String> {
    state.ble.lock().await.set_target_power(watts).await?;
    state.recorder.lock().await.set_target_power(watts);
    Ok(())
}

#[tauri::command]
pub async fn start_session(state: State<'_, AppState>) -> Result<(), String> {
    if !state.ble.lock().await.is_connected() {
        return Err("Connect a trainer before starting".into());
    }
    state.recorder.lock().await.start();
    Ok(())
}

/// Stato del mondo 3D per la registrazione; `None` torna ai dati del rullo.
#[tauri::command]
pub async fn set_virtual_state(
    app_state: State<'_, AppState>,
    state: Option<VirtualState>,
) -> Result<(), String> {
    app_state.recorder.lock().await.set_virtual_state(state);
    Ok(())
}

#[tauri::command]
pub async fn pause_session(state: State<'_, AppState>) -> Result<(), String> {
    state.recorder.lock().await.pause();
    Ok(())
}

#[tauri::command]
pub async fn resume_session(state: State<'_, AppState>) -> Result<(), String> {
    state.recorder.lock().await.resume();
    Ok(())
}

#[tauri::command]
pub async fn end_session(state: State<'_, AppState>) -> Result<SessionSummary, String> {
    Ok(state.recorder.lock().await.end())
}

#[tauri::command]
pub async fn get_session_status(state: State<'_, AppState>) -> Result<String, String> {
    let status = state.recorder.lock().await.status();
    Ok(match status {
        SessionStatus::Idle => "idle",
        SessionStatus::Active => "active",
        SessionStatus::Paused => "paused",
    }
    .to_string())
}

#[tauri::command]
pub async fn get_last_session_samples(
    state: State<'_, AppState>,
) -> Result<Vec<crate::session::SessionSample>, String> {
    let recorder = state.recorder.lock().await;
    Ok(recorder
        .last_session()
        .map(|s| s.samples.clone())
        .unwrap_or_default())
}

#[tauri::command]
pub async fn export_fit(state: State<'_, AppState>, app: AppHandle) -> Result<Option<String>, String> {
    let recorder = state.recorder.lock().await;
    let last = recorder
        .last_session()
        .ok_or_else(|| "No session to export".to_string())?;
    let started_at = last.started_at;
    let samples = last.samples.clone();
    drop(recorder);

    if samples.is_empty() {
        return Err("Session has no recorded samples".into());
    }

    let default_name = format!(
        "wattlab_{}.fit",
        started_at.format("%Y%m%d_%H%M%S")
    );

    let path = app
        .dialog()
        .file()
        .set_title("Save FIT activity")
        .set_file_name(&default_name)
        .add_filter("FIT Activity", &["fit"])
        .blocking_save_file();

    let Some(file_path) = path else {
        return Ok(None);
    };

    let path_str = file_path.to_string();
    crate::session::fit_writer::write_activity_fit(&path_str, started_at, &samples)
        .map_err(|e| format!("FIT export failed: {e}"))?;

    Ok(Some(path_str))
}

/// Cartella degli allenamenti personalizzati di Zwift, se esiste: Documenti/Zwift/Workouts/<id utente>.
fn zwift_workouts_dir() -> Option<std::path::PathBuf> {
    let base = dirs::document_dir()?.join("Zwift").join("Workouts");
    if !base.is_dir() {
        return None;
    }
    let mut subdirs: Vec<std::path::PathBuf> = std::fs::read_dir(&base)
        .ok()?
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| p.is_dir())
        .collect();
    subdirs.sort();
    Some(subdirs.into_iter().next().unwrap_or(base))
}

/// Salva un allenamento .zwo con "Salva con nome", partendo dalla cartella di Zwift se c'è.
#[tauri::command]
pub async fn save_zwo(app: AppHandle, file_name: String, content: String) -> Result<Option<String>, String> {
    if content.len() > 512 * 1024 {
        return Err("Allenamento troppo grande.".into());
    }
    let clean: String = file_name
        .chars()
        .filter(|c| c.is_alphanumeric() || matches!(c, '-' | '_' | ' ' | '.'))
        .collect();
    let stem = clean.trim().trim_end_matches(".zwo").trim();
    let default_name = format!("{}.zwo", if stem.is_empty() { "allenamento" } else { stem });

    let mut dialog = app
        .dialog()
        .file()
        .set_title("Salva allenamento per Zwift")
        .set_file_name(&default_name)
        .add_filter("Allenamento Zwift", &["zwo"]);
    if let Some(dir) = zwift_workouts_dir() {
        dialog = dialog.set_directory(dir);
    }
    let Some(file_path) = dialog.blocking_save_file() else {
        return Ok(None);
    };
    let mut path = file_path.into_path().map_err(|e| format!("Percorso non valido: {e}"))?;
    if path.extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("zwo")) != Some(true) {
        path.set_extension("zwo");
    }
    std::fs::write(&path, content.as_bytes()).map_err(|e| format!("Salvataggio non riuscito: {e}"))?;
    Ok(Some(path.to_string_lossy().to_string()))
}

/// Salva con nome un'uscita dello Storico: il contenuto lo prepara `shared/engine/fitWriter.mjs`.
#[tauri::command]
pub async fn save_fit(app: AppHandle, file_name: String, content: Vec<u8>) -> Result<Option<String>, String> {
    if content.len() < 14 || &content[8..12] != b".FIT" {
        return Err("Il file FIT non è valido.".into());
    }
    let default_name: String = file_name
        .chars()
        .filter(|c| c.is_alphanumeric() || matches!(c, '-' | '_' | '.'))
        .collect();
    let Some(file_path) = app
        .dialog()
        .file()
        .set_title("Salva uscita .fit")
        .set_file_name(&default_name)
        .add_filter("Attività FIT", &["fit"])
        .blocking_save_file()
    else {
        return Ok(None);
    };
    let path = file_path.into_path().map_err(|e| format!("Percorso non valido: {e}"))?;
    std::fs::write(&path, content).map_err(|e| format!("Salvataggio non riuscito: {e}"))?;
    Ok(Some(path.to_string_lossy().to_string()))
}
