import type { ReactNode } from "react";
import { NavLink } from "react-router";
import type { Meta } from "../api/types";
import { useGet } from "../hooks";
import { ATTRIBUTION, LABEL } from "../text";

export function Layout({ children }: { children: ReactNode }) {
  const meta = useGet<Meta>("/v1/meta");
  const live = meta.data?.environment === "live";
  return (
    <div className="app">
      <div className="banner" role="note" data-testid="risk-banner">
        {meta.data?.label ?? LABEL}
      </div>
      <header className="top">
        <NavLink to="/" className="brand">
          TenderWatch
        </NavLink>
        {live && (
          <span className="live-badge" data-testid="live-badge" title={meta.data?.dataset}>
            LIVE data, rescored with the frozen 2024 model
          </span>
        )}
        <nav>
          <NavLink to="/" end>
            Buyers
          </NavLink>
          <NavLink to="/tenders">Tenders</NavLink>
          <NavLink to="/suppliers">Suppliers</NavLink>
          {live && <NavLink to="/watch">Watch</NavLink>}
        </nav>
      </header>
      <main>{children}</main>
      <footer data-testid="attribution">
        <p>{meta.data?.attribution ?? ATTRIBUTION}</p>
        <p className="muted">
          Suppliers are shown by tax ID only; natural persons and foreign suppliers are masked.
          Names in titles are withheld.
        </p>
      </footer>
    </div>
  );
}

export function Loading({ what }: { what: string }) {
  return <p className="muted">Loading {what}…</p>;
}

export function Failed({ error }: { error: string }) {
  return <p className="error">Could not load: {error}</p>;
}
