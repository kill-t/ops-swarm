import { createRouter, createWebHistory } from "vue-router";

import IncidentWorkroomView from "./views/IncidentWorkroomView.vue";
import EvaluationDashboardView from "./views/EvaluationDashboardView.vue";
import FollowUpGovernanceView from "./views/FollowUpGovernanceView.vue";
import WorkbenchView from "./views/WorkbenchView.vue";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", redirect: "/workbench" },
    { path: "/workbench", name: "workbench", component: WorkbenchView },
    {
      path: "/incidents/:incidentId?",
      name: "incidents",
      component: IncidentWorkroomView,
    },
    {
      path: "/evaluations/:runId?",
      name: "evaluations",
      component: EvaluationDashboardView,
    },
    {
      path: "/follow-up",
      name: "follow-up",
      component: FollowUpGovernanceView,
    },
  ],
});
