import { apiClient } from "@/lib/api-client";

export type OnboardingStepKey =
  | "ingredients"
  | "opening_stock"
  | "recipes"
  | "first_sale"
  | "ai_insights";

export interface OnboardingStepStatus {
  completed: boolean;
  required: boolean;
  tracking_supported?: boolean;
}

export interface OnboardingStatus {
  completed: boolean;
  steps: Record<OnboardingStepKey, OnboardingStepStatus>;
  progress_percentage: number;
  required_steps_completed: number;
  required_steps_total: number;
  next_step: "ingredients" | "opening_stock" | null;
}

export async function getOnboardingStatus(): Promise<OnboardingStatus> {
  const response = await apiClient.get<OnboardingStatus>("/onboarding/status");
  return response.data;
}
