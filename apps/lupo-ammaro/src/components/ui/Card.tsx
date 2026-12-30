import type { HTMLAttributes, ReactNode } from "react";

interface Props extends Omit<HTMLAttributes<HTMLElement>, "title"> {
  title?: ReactNode;
  /** A destra del titolo */
  actions?: ReactNode;
  /** `brand` solo per record, traguardi e maglia Amaro */
  tone?: "accent" | "brand";
}

export function Card({ title, actions, tone, className, children, ...rest }: Props) {
  return (
    <section className={["card", tone && `card--${tone}`, className].filter(Boolean).join(" ")} {...rest}>
      {(title || actions) && (
        <div className="card__head">
          {title && <h3>{title}</h3>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}
