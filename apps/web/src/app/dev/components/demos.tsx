// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useState } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { JobProgress } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";

export function DialogDemo() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Open dialog</Button>
      <Dialog open={open} onClose={() => setOpen(false)} title="New project">
        <p className="muted">Dialogs hold one short decision.</p>
        <div className="dialog-actions">
          <Button variant="quiet" onClick={() => setOpen(false)}>
            Close
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export function ToastDemo() {
  const say = useToast();
  return (
    <div className="row">
      <Button onClick={() => say("Saved.")}>Show a toast</Button>
      <Button onClick={() => say("Could not reach the server.", { bad: true })}>Show an error toast</Button>
    </div>
  );
}

export function JobProgressDemo() {
  const [run, setRun] = useState(1);
  return (
    <>
      <JobProgress key={run} jobId={`demo-${run}`} title="Demo job" src="/dev/demo-job" />
      <p>
        <Button size="small" variant="quiet" onClick={() => setRun((n) => n + 1)}>
          Run again
        </Button>
      </p>
    </>
  );
}
