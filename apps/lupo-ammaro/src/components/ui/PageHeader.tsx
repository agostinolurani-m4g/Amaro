import type { ReactNode } from "react";

interface Props {
  title: ReactNode;
  sub?: ReactNode;
  /** Pulsanti o chip a destra del titolo */
  actions?: ReactNode;
}

export function PageHeader({ title, sub, actions }: Props) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p className="page-head__sub">{sub}</p>}
      </div>
      {actions && <div className="page-head__actions">{actions}</div>}
    </header>
  );
}
