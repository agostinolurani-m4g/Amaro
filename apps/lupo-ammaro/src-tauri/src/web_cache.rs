//! Cache dell'interfaccia (WebView2), da svuotare quando cambia la versione dell'app.
//!
//! Senza, dopo un aggiornamento la WebView può servire la pagina della versione vecchia, che cerca
//! file non più presenti nell'app: la finestra resta nera. Va fatto prima di creare la finestra.
//! `Local Storage` e gli altri dati non si toccano.

use std::path::{Path, PathBuf};

const CACHES: [&str; 3] = ["Service Worker", "Cache", "Code Cache"];
const MARKER: &str = "versione-interfaccia.txt";

/// Cartella dati della WebView: la stessa variabile d'ambiente che usa WebView2, oppure quella di Tauri.
fn webview_dir(identifier: &str) -> Option<PathBuf> {
    std::env::var_os("WEBVIEW2_USER_DATA_FOLDER")
        .map(PathBuf::from)
        .or_else(|| dirs::data_local_dir().map(|d| d.join(identifier)))
}

pub fn clear_if_updated(identifier: &str, version: &str) {
    if let Some(dir) = webview_dir(identifier) {
        clear_in(&dir, version);
    }
}

fn clear_in(dir: &Path, version: &str) {
    let marker = dir.join(MARKER);
    if std::fs::read_to_string(&marker).is_ok_and(|v| v.trim() == version) {
        return;
    }
    let profile = dir.join("EBWebView").join("Default");
    let mut done = true;
    for name in CACHES {
        let path = profile.join(name);
        if path.exists() {
            if let Err(e) = std::fs::remove_dir_all(&path) {
                log::warn!("Cache {name} non svuotata: {e}");
                done = false;
            }
        }
    }
    // se qualcosa era bloccato (app già aperta) si riprova al prossimo avvio
    if done && std::fs::create_dir_all(dir).is_ok() {
        let _ = std::fs::write(&marker, version);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn svuota_le_cache_solo_quando_cambia_versione() {
        let dir = std::env::temp_dir().join(format!("amaro-cache-{}", uuid::Uuid::new_v4()));
        let profile = dir.join("EBWebView").join("Default");
        let fill = || {
            for name in ["Service Worker", "Cache", "Code Cache", "Local Storage"] {
                std::fs::create_dir_all(profile.join(name)).unwrap();
                std::fs::write(profile.join(name).join("x"), "x").unwrap();
            }
        };
        fill();
        clear_in(&dir, "0.2.1");
        for name in CACHES {
            assert!(!profile.join(name).exists());
        }
        assert!(profile.join("Local Storage").join("x").exists());

        fill();
        clear_in(&dir, "0.2.1");
        assert!(profile.join("Cache").exists());
        clear_in(&dir, "0.2.2");
        assert!(!profile.join("Cache").exists());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
