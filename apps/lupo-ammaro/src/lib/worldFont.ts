/**
 * Space Grotesk serve solo al canvas dei Percorsi (scritte sull'asfalto, maglie, etichette):
 * il resto dell'app usa Inter. Si carica subito, altrimenti le prime texture escono col font di ripiego.
 */
import "@fontsource/space-grotesk/400.css";
import "@fontsource/space-grotesk/500.css";
import "@fontsource/space-grotesk/600.css";
import "@fontsource/space-grotesk/700.css";
import "@fontsource/space-grotesk/latin-ext-400.css";
import "@fontsource/space-grotesk/latin-ext-500.css";
import "@fontsource/space-grotesk/latin-ext-600.css";
import "@fontsource/space-grotesk/latin-ext-700.css";

for (const weight of [500, 600, 700]) {
  void document.fonts?.load(`${weight} 40px "Space Grotesk"`).catch(() => undefined);
}
