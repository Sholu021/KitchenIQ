import { apiClient } from "@/lib/api-client";

export async function getExecutiveSummary() {
  const response = await apiClient.get("/dashboard/executive-summary");
  return response.data;
}

export async function getDashboardSummary() {
  const response = await apiClient.get("/dashboard");
  return response.data;
}

export async function getDashboardOverview() {
  const response = await apiClient.get("/dashboard/overview");
  return response.data;
}

export async function getProfitSummary() {
  const response = await apiClient.get("/dashboard/profit-summary");
  return response.data;
}

export const getSalesTrend = async (days: number = 30) => {
  const response = await apiClient.get("/dashboard/sales-trend", {
    params: { days },
  });
  return response.data;
};

export async function getLowStockItems() {
  const response = await apiClient.get("/dashboard/low-stock");
  return response.data;
}

export const getExpiringItems = async () => {
  const response = await apiClient.get("/dashboard/expiring-items");
  return response.data;
};

export const getExpiredItems = async () => {
  const response = await apiClient.get("/dashboard/expired-items");
  return response.data;
};

export async function getTopSellingRecipes() {
  const response = await apiClient.get("/dashboard/top-selling-recipes");
  return response.data;
}

export async function getRecentActivity() {
  const response = await apiClient.get("/dashboard/recent-activity");
  return response.data;
}

export async function getAIInsights() {
  const response = await apiClient.get("/dashboard/ai-insights");
  return response.data;
}