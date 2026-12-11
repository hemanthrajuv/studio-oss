// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { use } from "react";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { ProjectMembers } from "@/components/project/ProjectMembers";
import { useCan } from "@/lib/session/useCan";

/** Project settings: who holds a role on this project, and what is shared with its clients. */
export default function Page({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  const canManage = useCan("members.manage", projectId);
  return (
    <div className="wide">
      <div className="two">
        <Card title="Project members">
          {canManage ? (
            <div className="margin">
              <ProjectMembers projectId={projectId} />
            </div>
          ) : (
            <EmptyState>Producers and owners decide who works on this project.</EmptyState>
          )}
        </Card>
        <aside className="margin">
          <section>
            <h4>Clients</h4>
            <p className="hint">
              A client added here sees this project&apos;s title and only the items you share with them. Revoking a share
              takes effect on their next click; taking them off the project revokes everything.
            </p>
          </section>
        </aside>
      </div>
    </div>
  );
}
