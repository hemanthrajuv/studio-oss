// SPDX-License-Identifier: AGPL-3.0-or-later
import Link from "next/link";

export default function NotFound() {
  return (
    <main>
      <div className="narrow blank">
        <p>There is nothing on the desk at this address.</p>
        <Link className="btn" href="/">Back to the desk</Link>
      </div>
    </main>
  );
}
