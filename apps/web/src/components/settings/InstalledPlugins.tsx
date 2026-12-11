// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// open-source-release 7.5: Settings → Installed plugins, for workspace owners. What GET /api/admin/plugins found at
// start-up: the built-in providers and every installed plugin, loaded (with version, licence, capabilities and the
// licences of the models it can call) or skipped with the reason. Plugins are installed by whoever runs the
// server; this section only reports them.
import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Card } from "@/components/Card";
import "@/components/board/board.css"; // .ledger
import { api, ApiError } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useCan } from "@/lib/session/useCan";

type PluginsOut = components["schemas"]["PluginsOut"];
type Plugin = PluginsOut["plugins"][number];

export function InstalledPlugins() {
  const owner = useCan("workspace.manage");
  const [data, setData] = useState<PluginsOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!owner) return;
    api
      .get<PluginsOut>("/admin/plugins")
      .then(setData)
      .catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the plugins."));
  }, [owner]);

  if (!owner) return null;
  const installed = data?.plugins.filter((p) => !p.builtin) ?? [];
  const skipped = installed.filter((p) => !p.loaded).length;
  return (
    <Card
      title="Installed plugins"
      meta={data ? `SDK ${data.sdk_version} · ${installed.length} installed${skipped ? `, ${skipped} skipped` : ""}` : undefined}
      style={{ marginTop: 18 }}
      data-testid="installed-plugins"
    >
      <p className="hint">
        Providers found when the server started. Plugins are installed into the API and worker images by whoever runs Studio, then it is
        restarted; a plugin that cannot load is skipped and says why here.
      </p>
      {error && (
        <p className="err" role="alert">
          {error}
        </p>
      )}
      {data && (
        <table className="ledger">
          <thead>
            <tr>
              <th>Provider</th>
              <th>Version</th>
              <th>Licence</th>
              <th>Can make</th>
              <th>State</th>
            </tr>
          </thead>
          <tbody>
            {data.plugins.map((p) => (
              <Row key={p.id} p={p} />
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function Row({ p }: { p: Plugin }) {
  const licences = Object.entries(p.model_licences);
  return (
    <tr data-plugin={p.id} data-state={p.loaded ? "loaded" : "skipped"}>
      <td>
        <strong>{p.label || p.name}</strong>
        {p.builtin && (
          <>
            {" "}
            <Badge>built in</Badge>
          </>
        )}
        <div className="small muted">
          {p.id}
          {!p.builtin && ` · from ${p.origin}`}
          {p.sdk && ` · SDK ${p.sdk}`}
        </div>
        {licences.length > 0 && (
          <ul className="small muted" data-testid="model-licences">
            {licences.map(([model, lic]) => (
              <li key={model}>
                {model}: {lic}
              </li>
            ))}
          </ul>
        )}
      </td>
      <td>{p.version ?? "—"}</td>
      <td data-testid="licence">{p.licence ?? <span className="muted">—</span>}</td>
      <td>{p.capabilities.length ? p.capabilities.join(", ") : "—"}</td>
      <td>
        {p.loaded ? (
          <Badge tone="stamp">loaded</Badge>
        ) : (
          <>
            <Badge tone="bad">skipped</Badge>
            <div className="small err" data-testid="skip-reason">
              {p.reason}
            </div>
          </>
        )}
      </td>
    </tr>
  );
}
