"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

export default function Navigation() {
  const path = usePathname();
  return <header><div className="bar">
    <Link href="/" className="brand"><span className="mark" aria-hidden="true">⌁</span> Core Agent</Link>
    <nav aria-label="Workspace">{[["/", "Overview"], ["/jobs/content-creator", "Content creator"]].map(([href, label]) =>
      <Link key={href} href={href} aria-current={path === href ? "page" : undefined}>{label}</Link>
    )}</nav>
  </div></header>;
}
