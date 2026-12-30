interface Props<T extends string> {
  items: readonly { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
  className?: string;
}

/** Schede sottolineate. */
export function Tabs<T extends string>({ items, value, onChange, label, className }: Props<T>) {
  return (
    <nav className={className ? `tabs ${className}` : "tabs"} aria-label={label}>
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          className="tab"
          aria-current={item.id === value ? "page" : undefined}
          onClick={() => onChange(item.id)}
        >
          {item.label}
        </button>
      ))}
    </nav>
  );
}
