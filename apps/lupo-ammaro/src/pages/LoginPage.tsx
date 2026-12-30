import { FormEvent, useState } from "react";
import {
  AmaroAuthError,
  login,
  openDownloadPortal,
} from "../lib/amaroAuth";
import { Alert, BrandMark, ThemeButton } from "../components/ui";
import type { AuthSession } from "../types";
import "../styles/login.css";

interface LoginPageProps {
  onLogin: (session: AuthSession) => void;
  onMembershipBlocked?: (message: string) => void;
}

export function LoginPage({ onLogin, onMembershipBlocked }: LoginPageProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const session = await login(email.trim(), password);
      onLogin(session);
    } catch (e) {
      if (e instanceof AmaroAuthError) {
        if (e.status === 403 && onMembershipBlocked) {
          onMembershipBlocked(e.message);
        } else {
          setError(e.message);
        }
      } else {
        const detail = e instanceof Error && e.message ? e.message : "";
        setError(
          detail
            ? `Impossibile contattare il server Amaro (${detail}).`
            : "Impossibile contattare il server Amaro. Riprova più tardi.",
        );
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="login-shell">
      <ThemeButton className="login-theme" />
      <div className="login-page">
        <div className="login-brand">
          <BrandMark />
          <span>Amaro Lab</span>
        </div>
        <h1>Accedi</h1>
        <p className="login-page__sub">Con l&apos;account dell&apos;area tesserati.</p>

        <form className="login-form" onSubmit={(e) => void handleSubmit(e)}>
          <label className="field">
            <span>Email</span>
            <input
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="maria@esempio.com"
              required
            />
          </label>

          <label className="field">
            <span>Password</span>
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>

          <button type="submit" className="btn btn--primary btn--large btn--block" disabled={loading}>
            {loading ? "Accesso in corso..." : "Entra"}
          </button>

          {error && <Alert>{error}</Alert>}
        </form>

        <div className="login-form--footer">
          <button type="button" className="btn btn--ghost btn--block" onClick={() => void openDownloadPortal()}>
            Scarica Amaro Lab per PC
          </button>
        </div>
      </div>
    </main>
  );
}
