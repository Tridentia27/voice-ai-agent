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
  getAgentCatalog: () => req("/api/agent-catalog"),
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
  listProviderBlocks: (id) => req(`/api/providers/${id}/blocks`),
  createProviderBlock: (id, block) =>
    req(`/api/providers/${id}/blocks`, { method: "POST", body: JSON.stringify(block) }),
  deleteProviderBlock: (id, blockId) => req(`/api/providers/${id}/blocks/${blockId}`, { method: "DELETE" }),
};
