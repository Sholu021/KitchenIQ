import axios from "axios";

// Use the frontend origin as the browser-facing API origin. Next.js rewrites
// /api/v1/* to the Render backend, keeping auth cookies same-origin.
const API_URL = "/api/v1";

export const apiClient = axios.create({
  baseURL: API_URL,
  withCredentials: true,
  headers: {
    "Content-Type": "application/json",
  },
});

export function clearAuth() {
  if (typeof window === "undefined") return;
  localStorage.removeItem("access_token");
  localStorage.removeItem("refresh_token");
  localStorage.removeItem("user_role");
  localStorage.removeItem("organization_id");
  localStorage.removeItem("user_name");
}

function getCsrfToken() {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(/(?:^|; )kitcheniq_csrf=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : null;
}

apiClient.interceptors.request.use((config) => {
  const csrfToken = getCsrfToken();
  if (csrfToken) {
    config.headers["X-CSRF-Token"] = csrfToken;
  }
  return config;
});

let refreshPromise: Promise<unknown> | null = null;

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    if (
      error.response?.status === 401 &&
      !originalRequest?._retry &&
      !String(originalRequest?.url || "").includes("/auth/refresh") &&
      !String(originalRequest?.url || "").includes("/auth/login") &&
      !String(originalRequest?.url || "").includes("/auth/me")
    ) {
      originalRequest._retry = true;

      try {
        const refresh = () =>
          axios.post(`${API_URL}/auth/refresh`, {}, {
            withCredentials: true,
            headers: getCsrfToken() ? { "X-CSRF-Token": getCsrfToken() } : {},
          });

        // Share the entire bounded retry sequence across requests in this tab.
        refreshPromise ??= (async () => {
          try {
            await refresh();
          } catch (refreshError) {
            // Another tab may have rotated the shared cookie. Give its response
            // time to update the browser cookie, then retry refresh exactly once.
            if (!axios.isAxiosError(refreshError) || refreshError.response?.status !== 409) {
              throw refreshError;
            }
            await new Promise((resolve) => setTimeout(resolve, 250));
            await refresh();
          }
        })().finally(() => {
          refreshPromise = null;
        });

        await refreshPromise;
        return apiClient(originalRequest);
      } catch (refreshError) {
        // A second 409 is still a conflict, not proof that the session is invalid.
        if (!axios.isAxiosError(refreshError) || refreshError.response?.status !== 409) {
          clearAuth();
        }
        return Promise.reject(refreshError);
      }
    }

    return Promise.reject(error);
  }
);
