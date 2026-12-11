// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./takes.css";
import Link from "next/link";
import { usePathname } from "next/navigation";

/** The shot workspace's views: Keyframes (generation-core), Takes and Blocking (takes-and-edits). */
export function ShotTabs({ projectId, shotId }: { projectId: string; shotId: string }) {
  const here = usePathname();
  const base = `/p/${projectId}/shots/${shotId}`;
  const tabs: [string, string][] = [
    [base, "Keyframes"],
    [`${base}/takes`, "Takes"],
    [`${base}/blocking`, "Blocking"],
  ];
  return (
    <nav className="shot-tabs" aria-label="Shot views">
      {tabs.map(([href, label]) => (
        <Link key={href} href={href} aria-current={here === href ? "page" : undefined}>
          {label}
        </Link>
      ))}
    </nav>
  );
}
