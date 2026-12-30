import type { ReactNode } from "react";

export function Alert({ tone = "error", children }: { tone?: "error" | "warn" | "ok" | "info"; children: ReactNode }) {
  return (
    <p className={`alert alert--${tone}`} role={tone === "error" ? "alert" : "status"}>
      {children}
    </p>
  );
}
