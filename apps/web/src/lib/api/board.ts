// SPDX-License-Identifier: AGPL-3.0-or-later
// API shapes for projects-and-board (templates, stages, gates, desk, home, tasks, notifications,
// activity, budgets): aliases of the generated OpenAPI schema (pnpm gen:api) where the routes exist.

import type { components } from "./schema";

type S = components["schemas"];

// Built by pb1 (templates, stages, gates, activity): generated aliases.
export type TemplateStage = S["TemplateStage"];
export type ProjectTemplate = S["TemplateOut"];
export type GateCheck = S["GateCheckOut"];
export type GatePass = S["GatePassOut"];
export type Stage = S["StageOut"];
export type GateState = Stage["state"];
export type ActivityEntry = S["ActivityOut"];
export type ActivityPage = S["ActivityPage"];

// Built by pb2, group 4 (tasks, notifications, My tasks): generated aliases.
export type Task = S["TaskOut"];
export type TaskStatusValue = Task["status"];
export type MyTask = S["MyTaskOut"];
export type MyGate = S["MyGateOut"];
export type MyTasks = S["MyTasksOut"];
export type Notification = S["NotificationOut"];
export type NotificationList = S["NotificationList"];

// Built by pb2, groups 5-6 (budgets, desk, home): generated aliases.
export type NextStep = S["NextStep"];
export type BlockedItem = S["BlockedItem"];
export type BudgetWarning = S["BudgetWarning"];
export type DeskStage = S["DeskStage"];
export type Desk = S["DeskOut"];
export type HomeProject = S["HomeProject"];
export type NeedsItem = S["NeedsItem"];
export type Home = S["HomeOut"];
export type BudgetRow = S["BudgetRow"];
export type Budget = S["BudgetOut"];
export type BudgetHistoryEntry = S["BudgetHistoryOut"];
