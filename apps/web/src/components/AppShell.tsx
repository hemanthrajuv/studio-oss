// SPDX-License-Identifier: AGPL-3.0-or-later
import Link from "next/link";
import type { ReactNode } from "react";

export interface NavItem {
  href: string;
  label: string;
  current?: boolean;
}

export interface AppShellProps {
  nav?: NavItem[];
  /** Right side of the slate: who is signed in, org switcher, sign out. */
  tools?: ReactNode;
  /** Optional second bar, e.g. the project title. */
  subrail?: ReactNode;
  /** Optional strip under the bars, e.g. the agents-paused banner (agent-security). */
  banner?: ReactNode;
  children: ReactNode;
}

/** The slate (top bar) over the desk. Sections only appear once they exist. */
export function AppShell({ nav = [], tools, subrail, banner, children }: AppShellProps) {
  return (
    <>
      <header className="slate">
        <Link className="home" href="/" title="Desk">
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <rect x="3.5" y="2" width="13" height="16" fill="none" stroke="currentColor" strokeWidth="1.6" />
            <path d="M6.5 7h7M6.5 10h5M6.5 13h7" stroke="currentColor" strokeWidth="1.6" />
          </svg>
          Studio
        </Link>
        {nav.length > 0 && (
          <nav className="rail" aria-label="Sections">
            {nav.map((n) => (
              <Link key={n.href} href={n.href} aria-current={n.current ? "page" : undefined}>
                {n.label}
              </Link>
            ))}
          </nav>
        )}
        <div className="spacer" />
        <div className="tools">{tools}</div>
      </header>
      {subrail && <div className="subrail">{subrail}</div>}
      {banner}
      <main>{children}</main>
    </>
  );
}
