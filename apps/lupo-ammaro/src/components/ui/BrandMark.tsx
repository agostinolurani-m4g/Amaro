/** Il segno di Amaro Lab, come `public/icon.svg`: fulmine nella ruota, su quadrato granata. */
export function BrandMark() {
  return (
    <span className="app-nav__brand" aria-hidden>
      <svg viewBox="30 30 196 196" width="24" height="24">
        <circle cx="128" cy="128" r="88" fill="none" stroke="currentColor" strokeWidth="20" />
        <path d="M148 56 82 142h40l-16 58 68-88h-40Z" fill="currentColor" />
      </svg>
    </span>
  );
}
