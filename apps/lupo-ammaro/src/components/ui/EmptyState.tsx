import type { ReactNode } from "react";

interface Props {
  icon?: ReactNode;
  title: ReactNode;
  text?: ReactNode;
  /** Pulsanti */
  children?: ReactNode;
}

export function EmptyState({ icon, title, text, children }: Props) {
  return (
    <div className="empty">
      {icon && <span className="empty__icon">{icon}</span>}
      <p className="empty__title">{title}</p>
      {text && <p className="empty__text">{text}</p>}
      {children && <div className="empty__actions">{children}</div>}
    </div>
  );
}
