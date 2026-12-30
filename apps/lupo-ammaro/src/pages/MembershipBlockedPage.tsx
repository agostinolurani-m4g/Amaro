import { BrandMark, ThemeButton } from "../components/ui";
import { openDownloadPortal } from "../lib/amaroAuth";
import "../styles/login.css";

interface MembershipBlockedPageProps {
  message: string;
  onBackToLogin: () => void;
}

export function MembershipBlockedPage({
  message,
  onBackToLogin,
}: MembershipBlockedPageProps) {
  return (
    <main className="login-shell">
      <ThemeButton className="login-theme" />
      <div className="login-page">
        <div className="login-brand">
          <BrandMark />
          <span>Amaro Lab</span>
        </div>
        <h1>Tessera non attiva</h1>
        <p className="login-page__sub">{message}</p>
        <p className="login-page__sub">Rinnova la quota, poi accedi di nuovo.</p>

        <div className="login-form">
          <button
            type="button"
            className="btn btn--primary btn--large btn--block"
            onClick={() => void openDownloadPortal()}
          >
            Apri l&apos;area tesserati
          </button>
        </div>
        <div className="login-form--footer">
          <button type="button" className="btn btn--ghost btn--block" onClick={onBackToLogin}>
            Torna al login
          </button>
        </div>
      </div>
    </main>
  );
}
