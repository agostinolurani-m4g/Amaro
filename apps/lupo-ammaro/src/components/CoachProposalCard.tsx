import type { CoachProposal } from "../types";
import "../styles/coach-today.css";

interface Props {
  proposal: CoachProposal;
  busy?: boolean;
  onApply: () => void;
  onDismiss: () => void;
}

export function CoachProposalCard({ proposal, busy, onApply, onDismiss }: Props) {
  // Proposta solo informativa (nessuna modifica al piano): basta un "Ok".
  const infoOnly = proposal.planPatch.length === 0;
  return (
    <div className="card card--accent proposal-card" role="group" aria-label="Proposta del coach">
      <h3>{proposal.title}</h3>
      <p className="muted-copy">{proposal.reason}</p>
      <div className="proposal-card__actions">
        {infoOnly ? (
          <button type="button" className="btn btn--tonal btn--small" disabled={busy} onClick={onDismiss}>
            Ok, capito
          </button>
        ) : (
          <>
            <button type="button" className="btn btn--tonal btn--small" disabled={busy} onClick={onApply}>
              Accetta
            </button>
            <button type="button" className="btn btn--ghost btn--small" disabled={busy} onClick={onDismiss}>
              No grazie
            </button>
          </>
        )}
      </div>
    </div>
  );
}
