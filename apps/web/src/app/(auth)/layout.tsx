// SPDX-License-Identifier: AGPL-3.0-or-later
import { AppShell } from "@/components/AppShell";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
