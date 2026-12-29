/** Banco di prova senza login né rullo: `npm run dev`, poi /world.html. Non entra in nessuna build. */
import { useState } from "react";
import ReactDOM from "react-dom/client";
import { WorldPage, type WorldChoice } from "../pages/WorldPage";
import { WorldRidePage } from "../pages/WorldRidePage";
import "../styles/global.css";

const profile = { name: "Prova", heightCm: 175, weightKg: 70, ftpWatts: 230 };

function Bench() {
  const [choice, setChoice] = useState<WorldChoice | null>(null);
  if (!choice) {
    return (
      <main style={{ padding: 28 }}>
        <WorldPage connected={false} riderKg={70} onConnect={() => undefined} onStart={setChoice} />
      </main>
    );
  }
  return (
    <WorldRidePage
      choice={choice}
      connection={{ status: "disconnected" }}
      telemetry={null}
      profile={profile}
      onExit={() => setChoice(null)}
      onSessionEnd={() => undefined}
    />
  );
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(<Bench />);
