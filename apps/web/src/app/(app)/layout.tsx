// SPDX-License-Identifier: AGPL-3.0-or-later
import { SessionProvider } from "@/lib/session/SessionProvider";

export default function SignedInLayout({ children }: { children: React.ReactNode }) {
  return <SessionProvider>{children}</SessionProvider>;
}
