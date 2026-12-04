/**
 * A plan limit at or above this is unlimited: the backend's sentinel
 * (`UNLIMITED` in backend/app/core/constants.py).
 */
export const UNLIMITED_LIMIT = 999_999;

/** True when the plan has no limit for this count. */
export function isUnlimited(limit: number): boolean {
  return limit >= UNLIMITED_LIMIT;
}
