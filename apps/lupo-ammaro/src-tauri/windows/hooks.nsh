; Il nome dell'app e' cambiato: l'installer NSIS riconosce le installazioni dal productName,
; quindi senza questo chi ha "Lupo Ammaro" (o la prima "WattLab") si ritroverebbe due app.
; Si toglie la vecchia con il suo disinstallatore, in silenzio. I dati restano: stanno in
; %APPDATA%\wattlab e nelle cartelle com.agolu.wattlab, e il disinstallatore di Tauri le
; cancella solo se si spunta la casella, che in modo silenzioso (/S) non esiste.
; Mai passare /UPDATE: lascerebbe i collegamenti della vecchia app.

!macro AMARO_TOGLI_VECCHIA VECCHIA
  ; Installazione per utente (currentUser): la chiave e' in HKCU.
  ReadRegStr $R4 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${VECCHIA}" "InstallLocation"
  ; Il modello di Tauri salva il percorso fra virgolette.
  StrCpy $R5 $R4 1
  ${If} $R5 == '"'
    StrCpy $R4 $R4 -1 1
  ${EndIf}

  ${If} $R4 != ""
  ${AndIf} ${FileExists} "$R4\uninstall.exe"
    ; App aperta (magari durante un allenamento): chiede conferma prima di chiuderla.
    !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${VECCHIA}"

    DetailPrint "Rimozione di ${VECCHIA} (i dati restano)..."
    ClearErrors
    ; _?= fa aspettare la fine: deve essere l'ultimo e senza virgolette, anche con spazi.
    ExecWait '"$R4\uninstall.exe" /S _?=$R4' $R5
    ${If} ${Errors}
    ${OrIf} $R5 != 0
      DetailPrint "${VECCHIA} non rimossa."
      ${If} $PassiveMode != 1
        MessageBox MB_ICONEXCLAMATION "Non è stato possibile togliere ${VECCHIA}. L'installazione continua: puoi rimuoverla da Impostazioni, App. I tuoi dati non si toccano." /SD IDOK
      ${EndIf}
    ${Else}
      ; Con _?= il disinstallatore non puo' cancellare se stesso. RMDir senza /r:
      ; la cartella sparisce solo se e' vuota.
      Delete "$R4\uninstall.exe"
      RMDir "$R4"
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  Push $R0
  Push $R1
  Push $R2
  Push $R3
  Push $R4
  Push $R5

  !insertmacro AMARO_TOGLI_VECCHIA "Lupo Ammaro"
  !insertmacro AMARO_TOGLI_VECCHIA "WattLab"

  Pop $R5
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1
  Pop $R0

  ; Se si era scelta la cartella della vecchia app, va ricreata.
  SetOutPath $INSTDIR
!macroend
