/** The header of the run pages: brand, app name, back to Horizon's board. */
export function BrandBar({ brand, horizonUrl }: { brand: string; horizonUrl?: string | null }) {
  return (
    <header className="brand-bar">
      <div className="brand-inner">
        <a className="brand-name brand-home" href="/runs">
          {brand}
        </a>
        <span className="brand-divider" aria-hidden="true" />
        <span className="brand-app">Invoice reader</span>
        {horizonUrl && (
          <nav className="brand-user" aria-label="Horizon">
            <a href={horizonUrl}>← Horizon</a>
          </nav>
        )}
      </div>
    </header>
  );
}
