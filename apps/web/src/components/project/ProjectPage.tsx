// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { JobProgress, type JobState } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { useCan } from "@/lib/session/useCan";
import type { Asset, Job, SignedUrl } from "@/lib/api/types";

function bytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function ProjectPage({ projectId }: { projectId: string }) {
  const say = useToast();
  const [assets, setAssets] = useState<Asset[] | null>(null);
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [uploading, setUploading] = useState(false);
  const [over, setOver] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [starting, setStarting] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const pid = encodeURIComponent(projectId);
  // Hide what the server would refuse anyway: a client only looks at what is shared with them.
  const canEdit = useCan("content.edit", projectId);
  const canRun = useCan("generation.run", projectId);

  const loadAssets = useCallback(async () => {
    const list = await api.get<Asset[]>(`/projects/${pid}/assets`);
    setAssets(list);
    // Images are shown through short-lived signed URLs, issued per asset.
    const entries = await Promise.all(
      list
        .filter((a) => a.content_type.startsWith("image/"))
        .map(async (a) => {
          try {
            const s = await api.get<SignedUrl>(`/assets/${encodeURIComponent(a.id)}/url`);
            return [a.id, s.url] as const;
          } catch {
            return null;
          }
        }),
    );
    setUrls(Object.fromEntries(entries.filter((x): x is readonly [string, string] => x !== null)));
  }, [pid]);

  useEffect(() => {
    loadAssets().catch((e) => {
      setAssets([]);
      say(e instanceof Error ? `Could not load assets: ${e.message}` : "Could not load assets.", { bad: true });
    });
  }, [loadAssets, say]);

  const upload = async (files: FileList | File[] | null) => {
    const list = Array.from(files ?? []);
    if (!list.length) return;
    setUploading(true);
    try {
      for (const f of list) {
        const form = new FormData();
        form.append("file", f);
        try {
          await api.upload<Asset>(`/projects/${pid}/assets`, form);
          say(`Uploaded ${f.name}.`);
        } catch (e) {
          const why =
            e instanceof ApiError && e.status === 413
              ? "it is over the size limit"
              : e instanceof ApiError && e.status === 415
                ? "that file type is not allowed"
                : e instanceof Error
                  ? e.message
                  : "upload failed";
          say(`${f.name}: ${why}.`, { bad: true });
        }
      }
      await loadAssets();
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    void upload(e.dataTransfer.files);
  };

  const startDemo = async () => {
    setStarting(true);
    try {
      const j = await api.post<Job>(`/projects/${pid}/jobs`, {
        kind: "demo.echo",
        input: { message: "Hello from the desk", steps: 5, delay: 0.4 },
      });
      setJob(j);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start the job.", { bad: true });
    } finally {
      setStarting(false);
    }
  };

  const cancelJob = async () => {
    if (!job) return;
    try {
      await api.post<Job>(`/jobs/${encodeURIComponent(job.id)}/cancel`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not cancel.", { bad: true });
    }
  };

  const onJobDone = (state: JobState) => {
    if (state === "succeeded") say("Demo job finished.");
    else if (state === "failed") say("Demo job failed.", { bad: true });
  };

  return (
      <div className="wide">
        <div className="two">
          <Card title="Assets" meta={assets ? `${assets.length} file${assets.length === 1 ? "" : "s"}` : ""}>
            {canEdit && (
            <div
              className={over ? "dropzone over" : "dropzone"}
              onDragOver={(e) => {
                e.preventDefault();
                setOver(true);
              }}
              onDragLeave={() => setOver(false)}
              onDrop={onDrop}
            >
              <p style={{ margin: "0 0 10px" }}>Drop images, video, audio or documents here.</p>
              <input
                ref={fileRef}
                type="file"
                multiple
                className="sr-only"
                id="asset-file"
                aria-label="Upload files"
                onChange={(e) => upload(e.target.files)}
              />
              <Button onClick={() => fileRef.current?.click()} busy={uploading}>
                {uploading ? "Uploading…" : "Choose files"}
              </Button>
            </div>
            )}
            <div style={{ marginTop: canEdit ? 22 : 0 }}>
              {assets === null ? (
                <p className="muted">Loading…</p>
              ) : assets.length === 0 ? (
                <EmptyState>Nothing here yet. Reference stills, a script PDF or a temp track all belong here.</EmptyState>
              ) : (
                <div className="sheet" data-testid="assets">
                  {assets.map((a, i) => (
                    <figure className="frame" key={a.id} data-asset={a.id}>
                      <div className="shot">
                        {urls[a.id] ? (
                          // eslint-disable-next-line @next/next/no-img-element -- signed, short-lived URL; no optimiser
                          <img src={urls[a.id]} alt={a.filename ?? "asset"} />
                        ) : (
                          <div className="noimg">{a.content_type}</div>
                        )}
                        <span className="edge-num">{String(i + 1).padStart(3, "0")}</span>
                      </div>
                      <figcaption>
                        <b>{a.filename ?? a.id.slice(0, 8)}</b>
                        <br />
                        {a.content_type} · {bytes(a.size)}
                      </figcaption>
                    </figure>
                  ))}
                </div>
              )}
            </div>
          </Card>
          <aside className="margin">
            {canRun && (
            <section>
              <h4>Background work</h4>
              <p className="hint">
                Long work runs as a job and reports here as it goes. This demo job only echoes, it calls no model and
                costs nothing.
              </p>
              <div className="row">
                <Button onClick={startDemo} busy={starting}>
                  Run a demo job
                </Button>
                {job && <Badge>{job.kind}</Badge>}
              </div>
            </section>
            )}
            {job && <JobProgress key={job.id} jobId={job.id} title="Demo job" onCancel={cancelJob} onDone={onJobDone} />}
          </aside>
        </div>
      </div>
  );
}
