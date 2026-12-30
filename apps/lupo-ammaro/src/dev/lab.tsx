/**
 * Banco di prova dell'interfaccia, solo sviluppo: `npx vite --port 1431`, poi /lab.html.
 * Niente login vero, niente server, niente rullo: tutto finto e in memoria (ricaricando si riparte).
 * Non entra in nessuna build (Vite compila solo index.html). Parametri in styles/README.md.
 */
const params = new URLSearchParams(location.search);

const phone = params.get("mobile") === "1";
if (phone || params.has("w")) {
  // La cornice fa scattare davvero le regole di quella larghezza, con la finestra di qualsiasi misura.
  const width = Number(params.get("w") ?? 390);
  const height = Number(params.get("h") ?? (phone ? 844 : 800));
  params.delete("mobile");
  params.delete("w");
  if (phone) params.set("web", "1");
  const scale = Math.min(1, window.innerWidth / width, window.innerHeight / height);
  document.body.style.cssText = "margin:0;background:#888;overflow:hidden";
  const frame = document.createElement("iframe");
  frame.id = "cornice";
  frame.src = `${location.pathname}?${params}`;
  frame.style.cssText = `width:${width}px;height:${height}px;border:0;display:block;margin:0 auto;transform:scale(${scale});transform-origin:top center`;
  document.body.append(frame);
} else {
  void start();
}

async function start(): Promise<void> {
  // localStorage in memoria: il banco non lascia tracce nel browser.
  const memory = new Map<string, string>();
  const storage: Storage = {
    get length() {
      return memory.size;
    },
    clear: () => memory.clear(),
    getItem: (k) => memory.get(k) ?? null,
    key: (i) => [...memory.keys()][i] ?? null,
    removeItem: (k) => void memory.delete(k),
    setItem: (k, v) => void memory.set(k, String(v)),
  };
  Object.defineProperty(window, "localStorage", { configurable: true, value: storage });

  const { seed } = await import("./labData");
  const screen = params.get("screen") ?? "today";
  const theme = params.get("theme") ?? "dark";
  const web = params.get("web") === "1";
  memory.set("wattlab.theme", theme);
  seed({ web, screen, empty: params.get("vuoto") === "1", trainer: params.get("rullo") === "1", memory });

  const [{ createRoot }, React] = await Promise.all([import("react-dom/client"), import("react")]);
  await import("../lib/theme");
  await import("../styles/global.css");
  await import("../styles/training.css");
  const root = createRoot(document.getElementById("root") as HTMLElement);

  if (screen === "blocked") {
    const { MembershipBlockedPage } = await import("../pages/MembershipBlockedPage");
    root.render(
      React.createElement(MembershipBlockedPage, {
        message: "La quota associativa di quest'anno non risulta pagata.",
        onBackToLogin: () => undefined,
      }),
    );
    return;
  }

  const { default: App } = await import("../App");
  root.render(React.createElement(App));
  if (screen !== "login") void open(screen);
}

/** Apre la schermata cliccando la navigazione, come farebbe un socio. */
async function open(screen: string): Promise<void> {
  const routes: Record<string, [string, string?]> = {
    today: ["Oggi"],
    connect: ["Pedala", "Rullo"],
    live: ["Pedala", "Rullo"],
    world: ["Pedala", "Percorsi"],
    workouts: ["Allenamenti", "Bici"],
    gym: ["Allenamenti", "Palestra"],
    calendar: ["Calendario", "Calendario"],
    history: ["Calendario", "Storico"],
    coach: ["Coach"],
    lab: ["Progressi", "Analisi"],
    leaderboard: ["Progressi", "Classifica"],
    profile: ["Profilo"],
  };
  const [group, tab] = routes[screen] ?? ["Oggi"];
  const find = async (selector: string, label: string) => {
    for (let i = 0; i < 100; i++) {
      const el = [...document.querySelectorAll<HTMLButtonElement>(selector)].find((b) => b.textContent?.trim() === label);
      if (el) return el;
      await new Promise((r) => setTimeout(r, 50));
    }
    return null;
  };
  // sul telefono Analisi e Classifica stanno sotto Profilo
  const phone = window.matchMedia("(max-width: 720px)").matches;
  (await find(".app-nav__item", phone && group === "Progressi" ? "Profilo" : group))?.click();
  if (tab && !(screen === "live")) {
    await new Promise((r) => setTimeout(r, 100));
    const el = [...document.querySelectorAll<HTMLButtonElement>(".section-tabs .tab")].find((b) => b.textContent === tab);
    el?.click();
  }
}

export {};
