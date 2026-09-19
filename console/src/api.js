const BASE = ""; // same origin via Vite proxy in dev, same origin in prod too

async function req(path, options) {
  const res = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`${res.status} ${path}: ${detail}`);
  }
  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  getToken: (identity, room) =>
    req(`/token?identity=${encodeURIComponent(identity)}${room ? `&room=${encodeURIComponent(room)}` : ""}`),
  listConversations: (params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return req(`/api/conversations${qs ? `?${qs}` : ""}`);
  },
  getConversation: (id) => req(`/api/conversations/${encodeURIComponent(id)}`),
  listAppointmentTypes: () => req("/api/appointment-types"),
  setAppointmentTypeBookable: (code, agent_may_book) =>
    req(`/api/appointment-types/${encodeURIComponent(code)}`, {
      method: "PUT",
      body: JSON.stringify({ agent_may_book }),
    }),
  listAgentConfigs: () => req("/api/agent-configs"),
  publishAgentConfig: (role, instructions) =>
    req(`/api/agent-configs/${encodeURIComponent(role)}`, {
      method: "PUT",
      body: JSON.stringify({ instructions }),
    }),
  getMetrics: () => req("/api/metrics"),
  getDashboard: (dateFrom, dateTo) => {
    const qs = new URLSearchParams();
    if (dateFrom) qs.set("date_from", dateFrom);
    if (dateTo) qs.set("date_to", dateTo);
    const s = qs.toString();
    return req(`/api/dashboard${s ? `?${s}` : ""}`);
  },
  getCalendar: (date) => req(`/api/calendar${date ? `?date=${encodeURIComponent(date)}` : ""}`),
  getCalendarSummary: (dateFrom, dateTo) =>
    req(`/api/calendar/summary?date_from=${encodeURIComponent(dateFrom)}&date_to=${encodeURIComponent(dateTo)}`),
  resolveConversation: (id) => req(`/api/conversations/${encodeURIComponent(id)}/resolve`, { method: "PUT" }),
  listPendingAttendance: () => req("/api/appointments/pending-attendance"),
  markAttendance: (id, attended) =>
    req(`/api/appointments/${id}/attendance`, { method: "PUT", body: JSON.stringify({ attended }) }),
  getAgentCatalog: () => req("/api/agent-catalog"),
  listCustomSkills: () => req("/api/custom-skills"),
  createCustomSkill: (skill) => req("/api/custom-skills", { method: "POST", body: JSON.stringify(skill) }),
  deleteCustomSkill: (id) => req(`/api/custom-skills/${id}`, { method: "DELETE" }),
  listCustomAgents: () => req("/api/custom-agents"),
  createCustomAgent: (agent) => req("/api/custom-agents", { method: "POST", body: JSON.stringify(agent) }),
  deleteCustomAgent: (id) => req(`/api/custom-agents/${encodeURIComponent(id)}`, { method: "DELETE" }),
  linkSkill: (agentId, skillId) =>
    req("/api/agent-skill-links", { method: "POST", body: JSON.stringify({ agent_id: agentId, skill_id: skillId }) }),
  unlinkSkill: (agentId, skillId) =>
    req(`/api/agent-skill-links/${encodeURIComponent(agentId)}/${skillId}`, { method: "DELETE" }),
  linkHandoff: (fromAgentId, toAgentId, condition) =>
    req("/api/agent-handoff-links", {
      method: "POST",
      body: JSON.stringify({ from_agent_id: fromAgentId, to_agent_id: toAgentId, condition }),
    }),
  unlinkHandoff: (fromAgentId, toAgentId) =>
    req(`/api/agent-handoff-links/${encodeURIComponent(fromAgentId)}/${encodeURIComponent(toAgentId)}`, {
      method: "DELETE",
    }),
  listProviders: () => req("/api/providers"),
  createProvider: (provider) => req("/api/providers", { method: "POST", body: JSON.stringify(provider) }),
  updateProvider: (id, fields) =>
    req(`/api/providers/${id}`, { method: "PUT", body: JSON.stringify(fields) }),
  deleteProvider: (id) => req(`/api/providers/${id}`, { method: "DELETE" }),
  setProviderEmail: (id, email) =>
    req(`/api/providers/${id}/email`, { method: "PUT", body: JSON.stringify({ email }) }),
  connectProviderCalendarUrl: (id) => `/api/providers/${id}/google/connect`,
  disconnectProviderCalendar: (id) => req(`/api/providers/${id}/calendar`, { method: "DELETE" }),
  listProviderAppointments: (id) => req(`/api/providers/${id}/appointments`),
  listPendingRequests: (id) => req(`/api/providers/${id}/pending-requests`),
  dismissPendingRequest: (providerId, requestId) =>
    req(`/api/providers/${providerId}/pending-requests/${requestId}`, { method: "DELETE" }),
  listProviderBlocks: (id) => req(`/api/providers/${id}/blocks`),
  createProviderBlock: (id, block) =>
    req(`/api/providers/${id}/blocks`, { method: "POST", body: JSON.stringify(block) }),
  deleteProviderBlock: (id, blockId) => req(`/api/providers/${id}/blocks/${blockId}`, { method: "DELETE" }),
};
