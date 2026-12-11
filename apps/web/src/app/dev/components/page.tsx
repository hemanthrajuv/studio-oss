// SPDX-License-Identifier: AGPL-3.0-or-later
import type { Metadata } from "next";
import { AppShell } from "@/components/AppShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { Tabs } from "@/components/Tabs";
import { DialogDemo, JobProgressDemo, ToastDemo } from "./demos";

export const metadata: Metadata = { title: "Components · Studio" };

/** Every design-system component on one page, for eyes and for the Playwright check. */
export default function ComponentsPage() {
  return (
    <AppShell
      nav={[
        { href: "/", label: "Desk" },
        { href: "/dev/components", label: "Components", current: true },
      ]}
      tools={<span className="who">Sample shell</span>}
    >
      <div className="wide specimens">
        <h1 className="big">Components</h1>

        <Specimen name="AppShell">
          <p className="muted small">The slate at the top of this page is the AppShell.</p>
        </Specimen>

        <Specimen name="Button">
          <div className="row">
            <Button>Default</Button>
            <Button variant="primary">Primary</Button>
            <Button variant="stamp">Approve</Button>
            <Button variant="quiet">Quiet</Button>
            <Button variant="danger">Delete</Button>
            <Button size="small">Small</Button>
            <Button disabled>Disabled</Button>
          </div>
        </Specimen>

        <Specimen name="Input">
          <Input aria-label="Sample input" placeholder="Working title" />
        </Specimen>

        <Specimen name="Field">
          <Field label="Email" htmlFor="demo-email" hint="We never show it to anyone else.">
            <Input id="demo-email" type="email" placeholder="you@example.com" />
          </Field>
          <Field label="Password" htmlFor="demo-pw" error="At least 10 characters.">
            <Input id="demo-pw" type="password" aria-invalid="true" />
          </Field>
        </Specimen>

        <Specimen name="Card">
          <Card title="The Count" meta="Script · v3">
            <p className="muted">1998, a West Virginia mine collapse. A widow counts the tags on the rescue board.</p>
          </Card>
        </Specimen>

        <Specimen name="Badge">
          <div className="row">
            <Badge>queued</Badge>
            <Badge tone="stamp">approved</Badge>
            <Badge tone="flag">needs a look</Badge>
            <Badge tone="bad">failed</Badge>
          </div>
        </Specimen>

        <Specimen name="Tabs">
          <Tabs
            label="Sample tabs"
            items={[
              { id: "premise", label: "Premise", content: <p>The premise page.</p> },
              { id: "script", label: "Script", content: <p>The script page.</p> },
              { id: "shots", label: "Shots", content: <p>The shot list.</p> },
            ]}
          />
        </Specimen>

        <Specimen name="Dialog">
          <DialogDemo />
        </Specimen>

        <Specimen name="Toast">
          <ToastDemo />
        </Specimen>

        <Specimen name="EmptyState">
          <EmptyState action={<Button variant="primary">New project</Button>}>
            No projects yet. Start one with a title; everything else can come later.
          </EmptyState>
        </Specimen>

        <Specimen name="JobProgress">
          <JobProgressDemo />
        </Specimen>
      </div>
    </AppShell>
  );
}

function Specimen({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <Card className="specimen" data-component={name} aria-label={name}>
      <h3>{name}</h3>
      {children}
    </Card>
  );
}
